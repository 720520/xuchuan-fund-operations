"""Same-day product share counts with field-level original-file evidence."""
from decimal import Decimal

from sqlalchemy import select, tuple_

from .models import Document, NavSource, ValuationSelection, ValuationSnapshot
from .valuations import processing_allowed


TOTAL_NAMES = {'总', '总份额', '合计', '总计', 'total'}


def total_share_bases(db, records):
    """Read-only display enrichment; never changes effective NAV or mixes dates."""
    if not records:
        return {}
    sources = {}
    for source in db.scalars(select(NavSource).where(
            NavSource.record_id.in_([r.id for r in records])).order_by(NavSource.id)):
        sources.setdefault(source.record_id, []).append(source)
    snapshots = {}
    scopes = [(r.manager_id, r.product_id, r.valuation_date) for r in records
              if r.total_shares is None]
    if scopes:
        for snapshot in db.scalars(select(ValuationSnapshot).join(
                ValuationSelection, ValuationSelection.snapshot_id == ValuationSnapshot.id).where(
                    tuple_(ValuationSnapshot.manager_id, ValuationSnapshot.product_id,
                           ValuationSnapshot.valuation_date).in_(scopes),
                    ValuationSelection.manager_id == ValuationSnapshot.manager_id,
                    ValuationSelection.product_id == ValuationSnapshot.product_id,
                    ValuationSelection.valuation_date == ValuationSnapshot.valuation_date,
                    ValuationSelection.status == 'ready', ValuationSnapshot.valid.is_(True))):
            snapshots[(snapshot.manager_id, snapshot.product_id, snapshot.valuation_date)] = snapshot
    document_ids = {r.document_id for r in records if r.document_id}
    document_ids.update(s.document_id for items in sources.values() for s in items)
    document_ids.update(s.document_id for s in snapshots.values())
    documents = {d.id: d for d in db.scalars(select(Document).where(Document.id.in_(document_ids)))}
    result = {}
    for record in records:
        value, document, location = record.total_shares, None, record.row_key or ''
        source_type = record.source
        if value is not None:
            # A consolidated record's primary document may not supply this field.
            for source in sources.get(record.id, []):
                reported = (source.values or {}).get('total_shares')
                if (source.manager_id == record.manager_id and source.share_id == record.share_id
                        and source.valuation_date == record.valuation_date and reported is not None
                        and Decimal(str(reported)) == value):
                    document = documents.get(source.document_id)
                    if document:
                        location = source.row_key or ''
                        break
            if document is None and record.source != 'consolidated':
                document = documents.get(record.document_id)
        else:
            snapshot = snapshots.get((record.manager_id, record.product_id, record.valuation_date))
            if not snapshot or record.validation:
                continue
            # Changing the selected estimate must not silently change the basis of an old NAV.
            if record.source == 'valuation_table' and record.row_key != f'valuation:unit:{snapshot.id}':
                continue
            summary = snapshot.payload['summary']
            if summary.get('total_shares') is None or any(
                    getattr(record, field) is not None and
                    (summary.get(field) is None or Decimal(str(summary[field])) != getattr(record, field))
                    for field in ('unit_nav', 'accumulated_nav', 'net_assets')):
                continue
            document = documents.get(snapshot.document_id)
            if not document or not processing_allowed(db, document):
                continue
            value = summary['total_shares']
            source_type = 'valuation_table'
            row = snapshot.payload.get('summary_rows', {}).get('total_shares')
            location = f"{snapshot.payload.get('sheet', '')} · 第{row}行" if row else snapshot.payload.get('sheet', '')
        if document and document.manager_id != record.manager_id:
            continue
        label = ('资产估值表' if source_type == 'valuation_table' else
                 '净值邮件' if document and document.source in {'email', 'mail_attachment'} else
                 '净值文件' if document else '人工录入' if source_type == 'manual' else '净值记录')
        result[record.id] = {
            'value': str(value), 'valuation_date': record.valuation_date,
            'source': source_type, 'label': label,
            'document_id': document.id if document else None,
            'filename': document.filename if document else None, 'location': location,
        }
    return result
