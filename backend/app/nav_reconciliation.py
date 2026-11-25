"""Compatible NAV observations fill gaps; immutable originals remain the evidence."""
from decimal import Decimal, localcontext

from sqlalchemy import select

from .db import now
from .exceptions import resolve_issue
from .models import (Document, Mailbox, MailItem, MailReceipt, NavRecord, NavSource,
                     EffectiveNav, ParseJob)
from .security import audit

RULE_VERSION = 'compatible-nav-v2'

FIELDS = ('unit_nav', 'accumulated_nav', 'net_assets', 'total_shares')
METRICS = ('cash', 'position_ratio', 'return_rate', 'drawdown')
LABELS = dict(zip(FIELDS + METRICS, ('单位净值', '累计净值', '资产净值', '总份额',
                                      '现金', '仓位比例', '收益率', '回撤')))


def normalized(value):
    if value is None:
        return None
    with localcontext() as context:
        context.prec = 50
        return format(Decimal(str(value)).normalize(), 'f')


def observation(record):
    return {**{key: normalized(getattr(record, key)) for key in FIELDS},
            **{key: normalized((record.reported_metrics or {}).get(key)) for key in METRICS}}


def input_values(values):
    return {key: normalized(values.get(key)) for key in FIELDS + METRICS}


def differences(records):
    values = [observation(record) for record in records]
    return [key for key in FIELDS + METRICS
            if len({v[key] for v in values if v[key] is not None}) > 1]


def attach_source(db, record, document_id, row_key, values=None, parser_version=None):
    if not document_id or not row_key:
        return False
    existing = db.scalar(select(NavSource.id).where(NavSource.record_id == record.id,
        NavSource.document_id == document_id, NavSource.row_key == row_key))
    if existing:
        return False
    raw = input_values(values) if values is not None else observation(record)
    # Sources may fill a subset, but must never assert a different value.
    target = observation(record)
    if any(value is not None and target[key] != value for key, value in raw.items()):
        raise ValueError('净值字段依据与目标记录不一致')
    db.add(NavSource(manager_id=record.manager_id, share_id=record.share_id,
        valuation_date=record.valuation_date, record_id=record.id,
        document_id=document_id, row_key=row_key, values=raw, parser_version=parser_version))
    db.flush()
    return True


def copy_sources(db, records, target):
    for record in records:
        if record.source != 'consolidated':
            attach_source(db, record, record.document_id, record.row_key)
        for source in list(db.scalars(select(NavSource).where(NavSource.record_id == record.id))):
            attach_source(db, target, source.document_id, source.row_key,
                          source.values, source.parser_version)


def valuation_review(db, records):
    """Only a current, adopted and compatible estimate may join normal NAV evidence."""
    from .models import ValuationSelection, ValuationSnapshot
    from .valuation_nav import total_share
    from .valuations import processing_allowed

    # An already consolidated observation may still carry valuation evidence.
    # Check that evidence again when a later source fills another missing field.
    evidence = list(records)
    for record in records:
        sources = db.scalars(select(NavSource).where(NavSource.record_id == record.id,
            NavSource.row_key.like('valuation:unit:%')))
        for source in sources:
            prior = db.scalar(select(NavRecord).where(NavRecord.source == 'valuation_table',
                NavRecord.manager_id == record.manager_id, NavRecord.share_id == record.share_id,
                NavRecord.valuation_date == record.valuation_date,
                NavRecord.document_id == source.document_id, NavRecord.row_key == source.row_key))
            if prior and prior not in evidence:
                evidence.append(prior)
    for record in evidence:
        if record.source != 'valuation_table':
            continue
        selection = db.get(ValuationSelection, (record.product_id, record.valuation_date), populate_existing=True)
        snapshot = db.get(ValuationSnapshot, selection.snapshot_id) if selection and selection.snapshot_id else None
        share = total_share(db, record.product_id)
        if (not selection or selection.status != 'ready' or not snapshot or not snapshot.valid
                or snapshot.manager_id != record.manager_id or snapshot.product_id != record.product_id
                or snapshot.valuation_date != record.valuation_date
                or record.row_key != f'valuation:unit:{snapshot.id}'
                or record.document_id != snapshot.document_id or not share or share.id != record.share_id):
            return {'status': 'conflict', 'fields': [], 'reason': 'valuation_version_changed'}
        document = db.get(Document, snapshot.document_id)
        if not document or not processing_allowed(db, document):
            return {'status': 'conflict', 'fields': [], 'reason': 'valuation_source_stopped'}
        summary = snapshot.payload['summary']
        fields = sorted({key for candidate in records for key in FIELDS
                         if getattr(candidate, key) is not None and summary.get(key) is not None
                         and normalized(getattr(candidate, key)) != normalized(summary[key])})
        if fields:
            return {'status': 'conflict', 'fields': fields, 'reason': 'valuation_summary_difference'}
    return None


def consolidate(db, records, effective=None, issue=None, actor=None):
    """Caller holds the share lock. Never choose between conflicting numbers."""
    records = list({r.id: r for r in records}.values())
    if not records:
        return {'status': 'empty'}
    scopes = {(r.manager_id, r.product_id, r.share_id, r.valuation_date) for r in records}
    if len(scopes) != 1:
        raise ValueError('只能补全同一管理人、产品、份额类别和估值日的净值')
    different = differences(records)
    if different:
        return {'status': 'conflict', 'fields': different}
    if any(r.validation for r in records):
        return {'status': 'validation_pending'}
    has_valuation = any(r.source == 'valuation_table' for r in records)
    if len(records) > 1 or issue:
        review = valuation_review(db, records)
        if review:
            return review
    union = {key: next((observation(r)[key] for r in records
                       if observation(r)[key] is not None), None) for key in FIELDS + METRICS}
    old = db.get(NavRecord, effective.record_id) if effective else None
    preferred = ([r for r in records if r.source not in {'valuation_table', 'consolidated'}]
                 if has_valuation else [])
    target = next((r for r in preferred + ([old] if old else []) + records
                   if observation(r) == union), None)
    if target is None:
        base = records[0]
        target = NavRecord(manager_id=base.manager_id, product_id=base.product_id,
            share_id=base.share_id, valuation_date=base.valuation_date,
            **{key: union[key] for key in FIELDS}, source='consolidated',
            received_at=now(), actor_id=actor.id if actor else None,
            reported_metrics={k: union[k] for k in METRICS if union[k] is not None}, validation=[])
        db.add(target)
        db.flush()
    copy_sources(db, records, target)
    changed = not effective or effective.record_id != target.id
    filled = [key for key in FIELDS + METRICS
              if old and observation(old)[key] is None and union[key] is not None]
    if not effective:
        db.add(EffectiveNav(manager_id=target.manager_id, share_id=target.share_id,
            valuation_date=target.valuation_date, record_id=target.id))
    elif changed:
        effective.record_id = target.id
        effective.revision += 1
    result = {'status': 'completed', 'via': 'compatible_nav_sources', 'rule_version': RULE_VERSION,
              'before_record_id': old.id if old else None, 'record_id': target.id,
              'record_ids': [r.id for r in records], 'filled_fields': filled}
    if issue and issue.status != 'resolved':
        resolve_issue(db, issue, result, actor=actor, expected_revision=issue.revision,
                      audit_action='exception.nav_sources_completed')
    if changed:
        audit(db, actor, target.manager_id, 'nav.sources_consolidated', target.id, result)
    return result


def source_details(db, record):
    """Expand byte-identical copies to preserve every mailbox receipt, without re-parsing."""
    sources = list(db.scalars(select(NavSource).where(NavSource.record_id == record.id)))
    if not sources and record.document_id:
        sources = [NavSource(document_id=record.document_id, row_key=record.row_key or '',
                             values=observation(record))]
    output = {}
    for source in sources:
        original = db.get(Document, source.document_id)
        if not original:
            continue
        copies = list(db.scalars(select(Document).where(Document.manager_id == record.manager_id,
                                                        Document.sha256 == original.sha256)))
        for document in copies:
            key = (document.id, source.row_key)
            if key in output:
                continue
            chain, visited, current = [], set(), document
            while current and current.id not in visited:
                visited.add(current.id)
                chain.append(current)
                current = db.get(Document, current.parent_id) if current.parent_id else None
            mail = db.scalar(select(MailItem).where(MailItem.manager_id == record.manager_id,
                                        MailItem.document_id.in_([d.id for d in chain])))
            origins = {}
            for node in chain:
                for receipt in db.scalars(select(MailReceipt).where(MailReceipt.document_id == node.id)):
                    box = db.get(Mailbox, receipt.mailbox_id)
                    if box and box.manager_id == record.manager_id:
                        origins[(box.id, receipt.folder)] = {'mailbox': box.label,
                            'address': box.username, 'folder': receipt.folder}
                metadata = node.metadata_json or {}
                box = db.get(Mailbox, metadata['mailbox_id']) if metadata.get('mailbox_id') else None
                if box and box.manager_id == record.manager_id:
                    folder = metadata.get('folder', '')
                    origins.setdefault((box.id, folder), {'mailbox': box.label,
                        'address': box.username, 'folder': folder})
            output[key] = {'document_id': document.id, 'filename': document.filename,
                'sha256': document.sha256, 'row_key': source.row_key,
                'parser_version': source.parser_version, 'received_at': document.received_at,
                'mail_item_id': mail.id if mail else None, 'sender': mail.sender if mail else None,
                'origins': list(origins.values()),
                'fields': [{'field': field, 'label': LABELS[field], 'value': value}
                           for field, value in source.values.items() if value is not None]}
    return {'record_id': record.id, 'sources': list(output.values())}
