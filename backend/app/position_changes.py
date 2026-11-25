"""Holding changes are evidence follow-ups, never inferred trades or balance deltas.

All mutations acquire manager -> change -> business matter -> exception locks.
Automatic receipt matching is conservative and never completes a follow-up.
"""
import csv
import io
import logging
import re
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Literal
from types import SimpleNamespace

from fastapi import Depends, File, Form, HTTPException, Query, UploadFile
from openpyxl import load_workbook
from pydantic import BaseModel, Field
from sqlalchemy import exists, func, or_, select

from .db import now
from .exceptions import open_issue, resolve_issue
from .models import (BusinessMatter, BusinessMatterDocument, BusinessMatterMail,
    BusinessMatterTimeline, Document, DocumentMaterial, ExceptionTask, Investor,
    InvestorPositionSnapshot, MailItem, Manager, PositionChange, PositionChangeDocument,
    PositionChangeMatter, PositionChangeWatch, PositionConfirmation, PositionImportJob, Product, ProductGrant, ShareClass)
from .position_imports import lock_position_manager
from .security import audit, require
from .storage import read_verified
from .confirmation_pdf import VERSION as CONFIRMATION_VERSION

log = logging.getLogger(__name__)
BUSINESS_TYPES = Literal['subscription', 'purchase', 'redemption', 'dividend_reinvestment', 'transfer', 'adjustment', 'multiple']
LABELS = {'subscription': '认购', 'purchase': '申购', 'redemption': '赎回',
          'dividend_reinvestment': '红利再投资', 'transfer': '份额转让/类别转换', 'adjustment': '数据更正', 'multiple': '多笔交易'}


def snapshots(db, change):
    before = db.get(InvestorPositionSnapshot, change.before_snapshot_id)
    if change.after_snapshot_id:
        return before, db.get(InvestorPositionSnapshot, change.after_snapshot_id)
    doc = db.get(Document, change.missing_document_id)
    mail = db.scalar(select(MailItem).where(MailItem.document_id == doc.parent_id))
    # Missing evidence is not a zero balance and must never become a stored snapshot.
    return before, SimpleNamespace(id=None, units=None, as_of_date=change.missing_as_of_date,
        source_document_id=doc.id, source_mail_item_id=mail.id if mail else None)



def notify(db, change):
    before, after = snapshots(db, change)
    delta = after.units - before.units if after.units is not None else None
    open_issue(db, change.manager_id, 'investor_share', f'position_change:{change.id}', {
        'position_change_id': change.id, 'investor_id': change.investor_id,
        'source_mail_item_id': after.source_mail_item_id, 'stage': change.status,
        'reason': 'position_missing' if change.missing_key else 'position_change', 'difference': str(delta) if delta is not None else None,
        'message': (f'{after.as_of_date} 持仓表未列示该投资者；上次 {before.as_of_date} 为 {before.units} 份，请核对是否清仓或资料遗漏' if change.missing_key else f'份额由 {before.units} 变为 {after.units}，' + ('确认单待核对' if change.status == 'needs_review' else '请补充确认单或关联已有申赎')),
    }, change.product_id, change.share_id, after.as_of_date)


def touch(db, change, actor, action, details):
    change.updated_at = now()
    change.revision += 1
    audit(db, actor, change.manager_id, f'position_change.{action}', change.id, details)
    if change.status != 'completed':
        notify(db, change)


def record_position_change(db, snapshot, document, *, ambiguous=False):
    watch = db.get(PositionChangeWatch, snapshot.manager_id)
    if not watch:
        watch = PositionChangeWatch(manager_id=snapshot.manager_id)
        db.add(watch)
        db.flush()
    if document.received_at < watch.started_at:
        return None
    prior = list(db.scalars(select(InvestorPositionSnapshot).where(
        InvestorPositionSnapshot.manager_id == snapshot.manager_id,
        InvestorPositionSnapshot.investor_id == snapshot.investor_id,
        InvestorPositionSnapshot.product_id == snapshot.product_id,
        InvestorPositionSnapshot.share_id == snapshot.share_id,
        InvestorPositionSnapshot.id != snapshot.id,
    ).order_by(InvestorPositionSnapshot.as_of_date.desc(), InvestorPositionSnapshot.created_at.desc(), InvestorPositionSnapshot.id.desc())))
    if not prior or snapshot.as_of_date <= prior[0].as_of_date or snapshot.units == prior[0].units:
        return None  # First evidence, same value/day, or out-of-order history.
    reason = 'duplicate_statement_rows' if ambiguous else None
    baseline_job = db.scalar(select(PositionImportJob).where(PositionImportJob.document_id == prior[0].source_document_id))
    if baseline_job and (sum(r.get('snapshot_id') == prior[0].id for r in baseline_job.rows) > 1
            or (not baseline_job.rows and baseline_job.summary.get('duplicate_rows', 0))):
        reason = 'ambiguous_baseline'
    if len({p.units for p in prior if p.as_of_date == prior[0].as_of_date}) > 1:
        reason = 'conflicting_baseline'
    change = PositionChange(manager_id=snapshot.manager_id, investor_id=snapshot.investor_id,
        product_id=snapshot.product_id, share_id=snapshot.share_id,
        before_snapshot_id=prior[0].id, after_snapshot_id=snapshot.id,
        review_reason=reason, status='needs_review' if reason else 'needs_document')
    db.add(change)
    db.flush()
    notify(db, change)
    audit(db, None, change.manager_id, 'position_change.detected', change.id,
          {'before_snapshot_id': prior[0].id, 'after_snapshot_id': snapshot.id, 'review_reason': reason})
    return change


HEADERS = {'产品代码': 'product_code', '产品名称': 'product_name', '投资者名称': 'investor_name',
    '投资人名称': 'investor_name', '份额类别': 'share_name', '确认日期': 'confirmation_date',
    '业务类型': 'business_type', '确认份额': 'units', '确认份额数': 'units', '业务编号': 'business_ref',
    '确认金额': 'amount', '赎回确认金额': 'amount', '申购确认金额': 'amount'}
REQUIRED = {'product_code', 'investor_name', 'share_name', 'confirmation_date', 'business_type', 'units'}
CONFIRMATION_ERROR_PREFIX = CONFIRMATION_VERSION + ':'


def parse_confirmation(filename, content):
    """Explicit, labeled fields only; no OCR, name guessing, or inferred dates."""
    suffix = Path(filename).suffix.lower()
    records = []
    if suffix == '.xlsx':
        book = load_workbook(io.BytesIO(content), read_only=True, data_only=True, keep_links=False)
        try:
            for sheet in book:
                headers = None
                for index, row in enumerate(sheet.iter_rows(values_only=True)):
                    if index > 10000:
                        raise ValueError('too_many_rows')
                    keys = [HEADERS.get(str(cell or '').strip()) for cell in row]
                    if not headers and REQUIRED.issubset(set(keys)):
                        headers = keys
                    elif headers and any(cell not in (None, '') for cell in row):
                        records.append({key: row[i] for i, key in enumerate(headers) if key and i < len(row)})
        finally:
            book.close()
    elif suffix in {'.csv', '.txt', '.pdf'}:
        if suffix == '.pdf':
            from pypdf import PdfReader
            from pypdf.errors import PdfReadError
            try:
                reader = PdfReader(io.BytesIO(content))
            except PdfReadError as exc:
                raise ValueError("invalid_confirmation_pdf") from exc
            if len(reader.pages) > 30:
                raise ValueError('too_many_pages')
            text = '\n'.join(page.extract_text() or '' for page in reader.pages)
        else:
            text = content.decode('utf-8-sig')
        if suffix == '.csv':
            records = [{HEADERS.get(k): v for k, v in row.items() if k in HEADERS} for row in csv.DictReader(io.StringIO(text))]
        else:
            fields = {}
            for line in text.splitlines():
                match = re.fullmatch(r'\s*([^:：]+)[:：]\s*(.+?)\s*', line)
                if match and match[1].strip() in HEADERS:
                    key = HEADERS[match[1].strip()]
                    if key in fields:
                        raise ValueError('multiple_confirmation_blocks')
                    fields[key] = match[2]
            records = [fields] if fields else []
            if suffix == '.pdf' and not REQUIRED.issubset(fields):
                from .confirmation_pdf import parse_pdf_confirmation
                records = parse_pdf_confirmation(content)
    if not records or len(records) > 10000:
        raise ValueError('unsupported_confirmation_fields')
    cleaned = []
    for raw in records:
        if not REQUIRED.issubset(raw):
            raise ValueError('incomplete_confirmation')
        record = {key: str(value if value is not None else '').strip() for key, value in raw.items()}
        kind = {'认购': 'subscription', '申购': 'purchase', '赎回': 'redemption'}.get(record['business_type'])
        if not kind or not all(record.get(key) for key in REQUIRED):
            raise ValueError('unsupported_confirmation_fields')
        raw_day = raw['confirmation_date']
        day = raw_day.date() if hasattr(raw_day, 'hour') else raw_day if isinstance(raw_day, date) else date.fromisoformat(str(raw_day))
        units = Decimal(record['units'].replace(',', ''))
        if not units.is_finite() or units <= 0 or units >= Decimal('1e18') or units != units.quantize(Decimal('.000001')):
            raise ValueError('invalid_confirmation_units')
        record.update(business_type=kind, confirmation_date=day.isoformat(), units=str(units))
        if record.get('amount'):
            amount = Decimal(record['amount'].replace(',', ''))
            if not amount.is_finite() or amount < 0 or amount >= Decimal('1e18') or amount != amount.quantize(Decimal('.000001')):
                raise ValueError('invalid_confirmation_amount')
            record['amount'] = str(amount)
        else:
            record.pop('amount', None)
        if 'share_balance' in record:
            balance = Decimal(record['share_balance'].replace(',', ''))
            if not balance.is_finite() or balance < 0 or balance >= Decimal('1e18') or balance != balance.quantize(Decimal('.000001')):
                raise ValueError('invalid_confirmation_balance')
            record['share_balance'] = str(balance)
        record['recognition_version'] = CONFIRMATION_VERSION
        cleaned.append(record)
    signatures = [(r['product_code'], r['investor_name'], r['share_name'], r['confirmation_date'], r['units']) for r in cleaned]
    if len(signatures) != len(set(signatures)):
        raise ValueError('duplicate_confirmation_rows')
    return cleaned


def add_document(db, change, doc, method, actor=None):
    existing = db.scalar(select(PositionChangeDocument).where(PositionChangeDocument.change_id == change.id, PositionChangeDocument.document_id == doc.id))
    if existing:
        if existing.method != "rejected" or method != "manual":
            return False
        existing.method = method
    else:
        db.add(PositionChangeDocument(manager_id=change.manager_id, change_id=change.id, document_id=doc.id, method=method))
    change.status = 'needs_review'
    touch(db, change, actor, 'document_linked', {'document_id': doc.id, 'method': method})
    return True


def record_matches(db, change, record):
    from .position_trade import confirmation_share_matches, identity_matches, total_redemption_matches
    if change.missing_key:
        # A disappearance alone proves nothing. A successful, explicitly scoped
        # confirmation with an exact full redemption and zero remaining balance
        # may be attached as evidence, but still requires human completion.
        return identity_matches(db, change, record) and total_redemption_matches(db, change, record)
    if change.review_reason:
        return False
    before, after = snapshots(db, change)
    product = db.get(Product, change.product_id)
    investor = db.get(Investor, change.investor_id)
    delta = after.units - before.units if after.units is not None else None
    from .services import _clean_cell
    name_matches = sum(_clean_cell(name) == _clean_cell(investor.display_name) for name in db.scalars(
        select(Investor.display_name).where(Investor.manager_id == change.manager_id)))
    return (name_matches == 1 and record['product_code'] == product.code
        and record['investor_name'] == investor.display_name
        and confirmation_share_matches(db, change, record)
        and before.as_of_date < record['confirmation_date'] <= after.as_of_date
        and Decimal(record['units']) == abs(delta)
        and ((delta < 0 and record['business_type'] == 'redemption') or
             (delta > 0 and record['business_type'] in {'subscription', 'purchase'})))


def has_snapshot_conflict(db, change):
    before, after = snapshots(db, change)
    issues = db.scalars(select(ExceptionTask).where(
        ExceptionTask.manager_id == change.manager_id,
        ExceptionTask.product_id == change.product_id,
        ExceptionTask.share_id == change.share_id,
        ExceptionTask.valuation_date.in_([before.as_of_date, after.as_of_date]),
        ExceptionTask.status != 'resolved'))
    return any(issue.payload.get('reason') == 'same_day_position_conflict'
               and issue.payload.get('investor_id') == change.investor_id for issue in issues)


def sync_matches(db, manager_id):
    changes = list(db.scalars(select(PositionChange).where(PositionChange.manager_id == manager_id, PositionChange.status != 'completed').order_by(PositionChange.created_at, PositionChange.id)))
    for change in changes:
        if not change.review_reason and has_snapshot_conflict(db, change):
            change.review_reason, change.status = 'conflicting_statement', 'needs_review'
            touch(db, change, None, 'conflict_detected', {'reason': change.review_reason})
    receipts = list(db.scalars(select(PositionConfirmation).where(PositionConfirmation.manager_id == manager_id, PositionConfirmation.error.is_(None))))
    for receipt in receipts:
        for record in receipt.records:
            matched = [change for change in changes if record_matches(db, change, record)]
            if len(matched) == 1:
                change = matched[0]
                # Another pending/completed review using this row must not be silently reused.
                owners = list(db.scalars(select(PositionChange).join(PositionChangeDocument, PositionChangeDocument.change_id == PositionChange.id).where(PositionChangeDocument.document_id == receipt.document_id)))
                if any(owner.id != change.id and record_matches(db, owner, record) for owner in owners):
                    continue
                add_document(db, change, db.get(Document, receipt.document_id), 'automatic')
    for change in changes:
        before, after = snapshots(db, change)
        delta = after.units - before.units if after.units is not None else None
        candidates = [] if delta is None else list(db.scalars(select(BusinessMatter).where(
            BusinessMatter.manager_id == manager_id, BusinessMatter.product_id == change.product_id,
            BusinessMatter.investor_id == change.investor_id, BusinessMatter.share_id == change.share_id,
            BusinessMatter.work_status == 'pending', BusinessMatter.confirmed_shares == abs(delta),
            BusinessMatter.confirmation_date > before.as_of_date, BusinessMatter.confirmation_date <= after.as_of_date,
            BusinessMatter.business_type.in_(['redemption'] if delta < 0 else ['purchase', 'subscription']))))
        if len(candidates) == 1 and not change.review_reason:
            matter = candidates[0]
            if not db.scalar(select(PositionChangeMatter.id).where(PositionChangeMatter.change_id == change.id, PositionChangeMatter.matter_id == matter.id)):
                db.add(PositionChangeMatter(manager_id=manager_id, change_id=change.id, matter_id=matter.id))
                touch(db, change, None, 'matter_linked', {'matter_id': matter.id, 'method': 'automatic'})
        for link in db.scalars(select(PositionChangeMatter).where(PositionChangeMatter.change_id == change.id, PositionChangeMatter.rejected.is_(False))):
            for doc in db.scalars(select(Document).join(BusinessMatterDocument, BusinessMatterDocument.document_id == Document.id).where(BusinessMatterDocument.business_matter_id == link.matter_id, BusinessMatterDocument.evidence_role == 'confirmation')):
                add_document(db, change, doc, 'business_matter')


def discover_missing_positions(db, manager_id):
    """Review omissions in the latest successfully imported scope; one alert per last-known snapshot.

    Reconsider current gaps after upgrade, but never replay old omission dates.
    A mixed/error/empty import cannot prove an absent investor. Multiple successful
    originals for the same scope/date are unioned, so split tables do not lose members.
    """
    from collections import defaultdict
    groups = defaultdict(list)
    for snapshot in db.scalars(select(InvestorPositionSnapshot).where(
            InvestorPositionSnapshot.manager_id == manager_id).order_by(
            InvestorPositionSnapshot.as_of_date.desc(), InvestorPositionSnapshot.created_at.desc(), InvestorPositionSnapshot.id.desc())):
        groups[(snapshot.product_id, snapshot.share_id)].append(snapshot)
    created = 0
    for (product_id, share_id), history in groups.items():
        day = history[0].as_of_date
        current = [s for s in history if s.as_of_date == day]
        doc_ids = {s.source_document_id for s in current}
        if None in doc_ids:
            continue
        jobs = list(db.scalars(select(PositionImportJob).where(PositionImportJob.document_id.in_(doc_ids))))
        if len(jobs) != len(doc_ids) or any(j.status != 'succeeded' or j.summary.get('issue_rows', 0) for j in jobs):
            continue
        # An incomplete same-date file in this scope must not trigger disappearance alerts.
        if db.scalar(select(ExceptionTask.id).where(ExceptionTask.manager_id == manager_id,
                ExceptionTask.product_id == product_id, ExceptionTask.share_id == share_id,
                ExceptionTask.valuation_date == day, ExceptionTask.status != 'resolved',
                ExceptionTask.dedup_key.like('investor_position_conflict:%')).limit(1)):
            continue
        current_ids = {s.investor_id for s in current}
        latest = {}
        for snapshot in history:
            latest.setdefault(snapshot.investor_id, snapshot)
        source_id = sorted(doc_ids)[0]
        for investor_id, before in latest.items():
            if investor_id in current_ids or before.units <= 0:
                continue
            if db.scalar(select(PositionChange.id).where(PositionChange.manager_id == manager_id,
                    PositionChange.investor_id == investor_id, PositionChange.product_id == product_id,
                    PositionChange.share_id == share_id, PositionChange.missing_key.is_not(None),
                    or_(PositionChange.missing_key == before.id, PositionChange.missing_as_of_date > before.as_of_date)).limit(1)):
                continue
            change = PositionChange(manager_id=manager_id, investor_id=investor_id,
                product_id=product_id, share_id=share_id, before_snapshot_id=before.id,
                missing_key=before.id, missing_document_id=source_id, missing_as_of_date=day,
                review_reason='missing_from_statement', status='needs_review')
            db.add(change)
            db.flush()
            notify(db, change)
            audit(db, None, manager_id, 'position_change.missing_detected', change.id,
                  {'before_snapshot_id': before.id, 'document_id': source_id, 'as_of_date': day})
            created += 1
    return created


def confirmation_cache_current(cached):
    if cached.error:
        return cached.error.startswith(CONFIRMATION_ERROR_PREFIX)
    return bool(cached.records) and all(r.get('recognition_version') == CONFIRMATION_VERSION for r in cached.records)


def cache_confirmation(db, settings, doc, *, retry_failed=False):
    cached = db.get(PositionConfirmation, doc.id)
    if cached and (confirmation_cache_current(cached) or (cached.error and not retry_failed)):
        return cached
    try:
        records, error = parse_confirmation(doc.filename, read_verified(settings, doc)), None
    except Exception as exc:
        records, error = [], CONFIRMATION_ERROR_PREFIX + type(exc).__name__ + ':需人工关联核对'
    if cached:
        audit(db, None, doc.manager_id, 'position_confirmation.recognition_updated', doc.id,
              {'version': CONFIRMATION_VERSION, 'previous_records': cached.records,
               'previous_error': cached.error, 'records': records, 'error': error})
        cached.records, cached.error = records, error
        for change in db.scalars(select(PositionChange).join(PositionChangeDocument,
                    PositionChangeDocument.change_id == PositionChange.id).where(
                    PositionChangeDocument.document_id == doc.id,
                    PositionChangeDocument.method != 'rejected', PositionChange.status != 'completed')):
            touch(db, change, None, 'recognition_updated', {'document_id': doc.id})
    else:
        cached = PositionConfirmation(document_id=doc.id, manager_id=doc.manager_id, records=records, error=error)
        db.add(cached)
    return cached


def run_position_change_checks(factory, settings):
    """Discover at most 50 unseen receipt originals, then reconsider open changes.

    A durable anti-join avoids repeated PDF parsing and allows receipts to arrive
    before or after the holding statement. Ordinary uploads stay save-only.
    """
    with factory() as db:
        manager_ids = list(db.scalars(select(PositionImportJob.manager_id).where(PositionImportJob.status == 'succeeded').distinct()))
    for manager_id in manager_ids:
        try:
            with factory.begin() as db:
                if lock_position_manager(db, manager_id, skip_locked=True):
                    discover_missing_positions(db, manager_id)
        except Exception as exc:
            log.error('Missing position check failed: manager=%s type=%s', manager_id, type(exc).__name__)
    from .archive_extraction import package_condition
    with factory() as db:
        ids = list(db.scalars(select(Document.id).join(PositionChangeWatch, PositionChangeWatch.manager_id == Document.manager_id)
            .join(MailItem, MailItem.document_id == Document.parent_id).where(
                ~package_condition(),
                Document.received_at >= PositionChangeWatch.started_at,
                or_(Document.filename.contains('确认'), MailItem.title.contains('确认')),
                ~exists(select(PositionConfirmation.document_id).where(PositionConfirmation.document_id == Document.id)),
            ).order_by(Document.received_at, Document.id).limit(50)))
        # Upgrade stale recognition once per version, including unattached
        # receipts whose old failure prevented matching. Completed-only evidence
        # is left as recorded; no review is automatically approved.
        linked = select(PositionChangeDocument.id).join(PositionChange,
            PositionChange.id == PositionChangeDocument.change_id).where(
            PositionChangeDocument.document_id == Document.id, PositionChangeDocument.method != 'rejected')
        retry_ids = [cached.document_id for cached in db.scalars(select(PositionConfirmation)
            .join(Document, Document.id == PositionConfirmation.document_id)
            .where(Document.filename.ilike('%.pdf'),
                or_(exists(linked.where(PositionChange.status != 'completed')),
                    ~exists(linked.where(PositionChange.status == 'completed'))))
            .order_by(PositionConfirmation.created_at, PositionConfirmation.document_id))
            if not confirmation_cache_current(cached)][:50]
        ids = retry_ids + ids
    for doc_id in ids:
        try:
            with factory.begin() as db:
                doc = db.get(Document, doc_id)
                # A selected receipt must not be skipped by both workers while
                # they hold the same manager lock in different scan phases.
                # Serialize this bounded batch; cache version checks make replay
                # idempotent after the first worker commits.
                if not lock_position_manager(db, doc.manager_id):
                    continue
                cache_confirmation(db, settings, doc, retry_failed=doc_id in retry_ids)
        except Exception as exc:
            log.error('Confirmation scan failed: document=%s type=%s', doc_id, type(exc).__name__)
    with factory() as db:
        managers = list(db.scalars(select(PositionChange.manager_id).where(PositionChange.status != 'completed').distinct()))
    for manager_id in managers:
        try:
            with factory.begin() as db:
                if lock_position_manager(db, manager_id, skip_locked=True):
                    sync_matches(db, manager_id)
        except Exception as exc:
            log.error('Position follow-up matching failed: manager=%s type=%s', manager_id, type(exc).__name__)


class Revision(BaseModel):
    revision: int = Field(ge=1)


class LinkDocument(Revision):
    document_id: str


class LinkMatter(Revision):
    matter_id: str
    matter_revision: int = Field(ge=1)


MISSING_REASONS = Literal['redeemed', 'omitted', 'account_change', 'other']


class TradeDraft(BaseModel):
    document_id: str | None = None
    confirmed_shares: Decimal | None = Field(default=None, gt=0, max_digits=24, decimal_places=6)
    confirmed_amount: Decimal | None = Field(default=None, ge=0, max_digits=24, decimal_places=6)
    business_ref: str = Field(default='', max_length=150)


class ConfirmedTrade(BaseModel):
    document_id: str
    confirmed_shares: Decimal = Field(gt=0, max_digits=24, decimal_places=6)
    confirmed_amount: Decimal = Field(ge=0, max_digits=24, decimal_places=6)
    business_ref: str = Field(default='', max_length=150)


class ReviewDraft(Revision):
    transaction: TradeDraft | None = None
    business_type: BUSINESS_TYPES | None = None
    confirmation_date: date | None = None
    missing_reason: MISSING_REASONS | None = None
    notes: str = Field(default='', max_length=2000)


class Complete(Revision):
    transaction: ConfirmedTrade | None = None
    business_type: BUSINESS_TYPES | None = None
    missing_reason: MISSING_REASONS | None = None
    confirmation_date: date | None = None
    notes: str = Field(default='', max_length=2000)
    create_matter: bool = False
    matter_revisions: dict[str, int] = Field(default_factory=dict)


def register_position_change_routes(app, db, user, settings, get_document):
    def visible(session, actor, manager_id):
        access = require(session, actor, manager_id, 'investor_read')
        statement = select(PositionChange).where(PositionChange.manager_id == manager_id)
        if not access['all_products']:
            statement = statement.where(PositionChange.product_id.in_(select(ProductGrant.product_id).where(ProductGrant.user_id == actor.id)))
        return statement

    def get_change(session, actor, change_id, *, revision=None):
        initial = session.get(PositionChange, change_id)
        if not initial:
            raise HTTPException(404, '份额变化记录不存在')
        require(session, actor, initial.manager_id, 'investor_write' if revision is not None else 'investor_read')
        require(session, actor, initial.manager_id, 'read', initial.product_id)
        if revision is not None:
            require(session, actor, initial.manager_id, 'write')
            lock_position_manager(session, initial.manager_id)
            initial = session.scalar(select(PositionChange).where(PositionChange.id == change_id).with_for_update().execution_options(populate_existing=True))
            if initial.revision != revision or initial.status == 'completed':
                raise HTTPException(409, '份额变化待办已更新，请刷新后核对')
        for snapshot in snapshots(session, initial):
            if snapshot.source_document_id:
                get_document(session, actor, snapshot.source_document_id)
        return initial

    def result(session, actor, change):
        from .position_trade import identity_matches
        from .confirmation_pdf import explicit_class
        before, after = snapshots(session, change)
        holding_share = session.get(ShareClass, change.share_id) if change.share_id else None
        evidence = []
        for link in session.scalars(select(PositionChangeDocument).where(PositionChangeDocument.change_id == change.id, PositionChangeDocument.method != "rejected").order_by(PositionChangeDocument.created_at, PositionChangeDocument.id)):
            doc = get_document(session, actor, link.document_id)
            mail = session.scalar(select(MailItem).where(MailItem.document_id == (doc.parent_id or doc.id)))
            cached = session.get(PositionConfirmation, doc.id)
            recognized = []
            for record in cached.records if cached else []:
                if identity_matches(session, change, record):
                    note = ('确认单类别为' + record['share_name'] + '；确认份额等于最后持仓且余额为零，可用于总持仓全部赎回核对'
                        if explicit_class(record.get('share_name')) and (not holding_share or holding_share.name in {'总', '总份额'}) else None)
                    recognized.append(record | {'share_match_note': note})
            evidence.append({'id': link.id, 'document_id': doc.id, 'filename': doc.filename, 'mail_item_id': mail.id if mail else None,
                'method': link.method, 'recognized': recognized})
        matters = []
        for link in session.scalars(select(PositionChangeMatter).where(PositionChangeMatter.change_id == change.id, PositionChangeMatter.rejected.is_(False))):
            matter = session.get(BusinessMatter, link.matter_id)
            matters.append({'id': matter.id, 'revision': matter.revision, 'business_type': matter.business_type, 'work_status': matter.work_status, 
                'confirmation_date': matter.confirmation_date, 'confirmed_shares': str(matter.confirmed_shares) if matter.confirmed_shares is not None else None,
                'confirmed_amount': str(matter.confirmed_amount) if matter.confirmed_amount is not None else None})
        product = session.get(Product, change.product_id)
        investor = session.get(Investor, change.investor_id)
        share = session.get(ShareClass, change.share_id) if change.share_id else None
        def snapshot_data(value):
            return {'id': value.id, 'date': value.as_of_date, 'units': str(value.units) if value.units is not None else None, 'document_id': value.source_document_id, 'mail_item_id': value.source_mail_item_id}
        return {key: getattr(change, key) for key in ('id', 'manager_id', 'product_id', 'investor_id', 'share_id', 'status', 'business_type', 'confirmation_date', 'notes', 'review_reason', 'missing_reason', 'revision', 'completed_at')} | {
            'product_name': product.name, 'investor_name': investor.display_name, 'share_name': share.name if share else '总份额',
            'before': snapshot_data(before), 'after': snapshot_data(after), 'delta': str(after.units - before.units) if after.units is not None else None,
            'change_kind': 'missing' if change.missing_key else 'balance',
            'documents': evidence, 'matters': matters, 'transaction_details': change.transaction_details or {}}

    @app.get('/api/managers/{manager_id}/position-changes')
    def list_changes(manager_id: str, product_id: str | None = None, status: str | None = Query(None, pattern='^(pending|needs_document|needs_review|completed)$'),
                     limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0), session=Depends(db, scope="function"), actor=Depends(user)):
        statement = visible(session, actor, manager_id)
        if product_id:
            statement = statement.where(PositionChange.product_id == product_id)
        if status == 'pending':
            statement = statement.where(PositionChange.status != 'completed')
        elif status:
            statement = statement.where(PositionChange.status == status)
        total = session.scalar(select(func.count()).select_from(statement.subquery()))
        items = list(session.scalars(statement.order_by(PositionChange.created_at.desc(), PositionChange.id.desc()).offset(offset).limit(limit)))
        return {'items': [result(session, actor, get_change(session, actor, item.id)) for item in items], 'total': total, 'limit': limit, 'offset': offset}

    @app.get('/api/position-changes/{change_id}')
    def detail(change_id: str, session=Depends(db, scope="function"), actor=Depends(user)):
        return result(session, actor, get_change(session, actor, change_id))

    def check_doc(session, actor, change, document_id):
        doc = get_document(session, actor, document_id)
        before, after = snapshots(session, change)
        material = session.get(DocumentMaterial, doc.id)
        if doc.manager_id != change.manager_id or doc.id in {before.source_document_id, after.source_document_id} or (material and material.material_type == 'position_statement'):
            raise HTTPException(422, '请选择本管理人的确认依据，持仓表不能作为交易确认单')
        return doc

    def validate_reason(change, data):
        if data.missing_reason and not change.missing_key:
            raise HTTPException(422, '仅未列示记录可填写未列示原因')
        if data.missing_reason == 'redeemed' and data.business_type not in (None, 'redemption'):
            raise HTTPException(422, '全部赎回原因应与赎回业务类型一致')

    def recognize_manual(session, doc):
        # Only an explicit confirmation link/upload opts into parsing. Ordinary uploads stay save-only.
        cache_confirmation(session, settings, doc, retry_failed=True)

    @app.post('/api/position-changes/{change_id}/draft')
    def save_draft(change_id: str, data: ReviewDraft, session=Depends(db, scope="function"), actor=Depends(user)):
        change = get_change(session, actor, change_id, revision=data.revision)
        validate_reason(change, data)
        change.business_type = data.business_type
        change.confirmation_date = data.confirmation_date.isoformat() if data.confirmation_date else None
        change.missing_reason, change.notes = data.missing_reason, data.notes.strip()
        if data.transaction is not None:
            if data.transaction.document_id:
                check_doc(session, actor, change, data.transaction.document_id)
            change.transaction_details = data.transaction.model_dump(mode='json')
        touch(session, change, actor, 'draft_saved', data.model_dump(mode='json', exclude={'revision'}))
        session.flush()
        return result(session, actor, change)

    @app.post('/api/position-changes/{change_id}/documents')
    def link_document(change_id: str, data: LinkDocument, session=Depends(db, scope="function"), actor=Depends(user)):
        change = get_change(session, actor, change_id, revision=data.revision)
        doc = check_doc(session, actor, change, data.document_id)
        recognize_manual(session, doc)
        add_document(session, change, doc, 'manual', actor)
        session.flush()
        return result(session, actor, change)

    @app.post('/api/position-changes/{change_id}/upload')
    async def upload(change_id: str, revision: int = Form(...), file: UploadFile = File(...), session=Depends(db, scope="function"), actor=Depends(user)):
        from .simple_archive import save_original
        content = await file.read(settings.max_upload + 1)
        await file.close()
        change = get_change(session, actor, change_id, revision=revision)
        doc, _ = save_original(session, settings, change.manager_id, file.filename or '确认单', content, actor, change.product_id, change.investor_id)
        check_doc(session, actor, change, doc.id)
        recognize_manual(session, doc)
        add_document(session, change, doc, 'manual', actor)
        session.flush()
        return result(session, actor, change)

    @app.post('/api/position-changes/{change_id}/documents/{document_id}/remove')
    def remove_document(change_id: str, document_id: str, data: Revision, session=Depends(db, scope="function"), actor=Depends(user)):
        change = get_change(session, actor, change_id, revision=data.revision)
        link = session.scalar(select(PositionChangeDocument).where(PositionChangeDocument.change_id == change.id, PositionChangeDocument.document_id == document_id))
        if not link:
            raise HTTPException(404, '关联不存在')
        get_document(session, actor, document_id)
        # Keep a rejected automatic suggestion from reappearing on the next poll.
        link.method = 'rejected'
        change.status = 'needs_review' if change.review_reason or session.scalar(select(PositionChangeDocument.id).where(PositionChangeDocument.change_id == change.id, PositionChangeDocument.id != link.id, PositionChangeDocument.method != 'rejected').limit(1)) else 'needs_document'
        touch(session, change, actor, 'document_removed', {'document_id': document_id})
        session.flush()
        return result(session, actor, change)

    @app.post('/api/position-changes/{change_id}/matters')
    def link_matter(change_id: str, data: LinkMatter, session=Depends(db, scope="function"), actor=Depends(user)):
        change = get_change(session, actor, change_id, revision=data.revision)
        matter = session.scalar(select(BusinessMatter).where(BusinessMatter.id == data.matter_id).with_for_update())
        if not matter or (matter.manager_id, matter.product_id, matter.investor_id, matter.share_id) != (change.manager_id, change.product_id, change.investor_id, change.share_id):
            raise HTTPException(422, '申赎事项与产品、投资者或份额类别不一致')
        if matter.revision != data.matter_revision:
            raise HTTPException(409, '申赎事项已更新，请重新选择')
        link = session.scalar(select(PositionChangeMatter).where(PositionChangeMatter.change_id == change.id, PositionChangeMatter.matter_id == matter.id))
        if not link or link.rejected:
            if link:
                link.rejected = False
            else:
                session.add(PositionChangeMatter(manager_id=change.manager_id, change_id=change.id, matter_id=matter.id))
            touch(session, change, actor, 'matter_linked', {'matter_id': matter.id})
        session.flush()
        sync_matches(session, change.manager_id)
        session.flush()
        return result(session, actor, change)

    @app.post('/api/position-changes/{change_id}/matters/{matter_id}/remove')
    def remove_matter(change_id: str, matter_id: str, data: Revision, session=Depends(db, scope="function"), actor=Depends(user)):
        change = get_change(session, actor, change_id, revision=data.revision)
        link = session.scalar(select(PositionChangeMatter).where(PositionChangeMatter.change_id == change.id, PositionChangeMatter.matter_id == matter_id))
        if not link:
            raise HTTPException(404, '关联不存在')
        link.rejected = True
        touch(session, change, actor, 'matter_removed', {'matter_id': matter_id})
        session.flush()
        return result(session, actor, change)

    @app.post('/api/position-changes/{change_id}/complete')
    def complete(change_id: str, data: Complete, session=Depends(db, scope="function"), actor=Depends(user)):
        change = get_change(session, actor, change_id, revision=data.revision)
        links = list(session.scalars(select(PositionChangeDocument).where(PositionChangeDocument.change_id == change.id, PositionChangeDocument.method != 'rejected')))
        if not links:
            raise HTTPException(422, '请先上传或关联确认依据')
        for link in links:
            check_doc(session, actor, change, link.document_id)
        validate_reason(change, data)
        non_transaction = bool(change.missing_key and data.missing_reason in {'omitted', 'account_change', 'other'} and data.business_type is None)
        if not non_transaction and not data.business_type:
            raise HTTPException(422, '请选择核实后的业务类型')
        before, after = snapshots(session, change)
        day = data.confirmation_date.isoformat() if data.confirmation_date else None
        if not non_transaction and data.business_type != 'multiple' and not day:
            raise HTTPException(422, '请填写确认单中的确认日期')
        if non_transaction and day:
            raise HTTPException(422, '未认定交易时无需填写交易确认日期')
        # An omission may follow a confirmation dated on the last-known
        # statement day. This is an explicit review date, not an inferred trade.
        lower_bound = before.as_of_date <= day if day and change.missing_key else bool(day and before.as_of_date < day)
        if day and not (lower_bound and day <= after.as_of_date):
            raise HTTPException(422, '确认日期应在本次份额变化区间内；历史资料请关联对应变化')
        delta = after.units - before.units if after.units is not None else None
        if delta is not None and ((data.business_type == 'redemption' and delta > 0) or (data.business_type in {'purchase', 'subscription', 'dividend_reinvestment'} and delta < 0)):
            raise HTTPException(422, '业务方向与份额变化不一致，请核对或选择多笔交易/数据更正')
        matter_ids = sorted(session.scalars(select(PositionChangeMatter.matter_id).where(PositionChangeMatter.change_id == change.id, PositionChangeMatter.rejected.is_(False))))
        matters = []
        for mid in matter_ids:
            matter = session.scalar(select(BusinessMatter).where(BusinessMatter.id == mid).with_for_update().execution_options(populate_existing=True))
            if data.matter_revisions.get(mid) != matter.revision:
                raise HTTPException(409, '关联申赎事项已更新，请刷新后核对')
            matters.append(matter)
        if (data.create_matter or data.business_type in {'subscription', 'purchase', 'redemption'}) and not data.transaction:
            raise HTTPException(422, '请填写确认单中的确认份额和确认金额，不能使用持仓差额推算')
        if data.transaction:
            from .position_trade import register_trade
            matter = register_trade(session, change, data, links, matters, day, actor)
            matters = [matter]
            # Only the selected transaction confirmation is added to the business record.
            links = [link for link in links if link.document_id == data.transaction.document_id]
        for matter in matters:
            for link in links:
                if not session.scalar(select(BusinessMatterDocument.id).where(BusinessMatterDocument.business_matter_id == matter.id, BusinessMatterDocument.document_id == link.document_id, BusinessMatterDocument.evidence_role == 'confirmation')):
                    session.add(BusinessMatterDocument(manager_id=change.manager_id, business_matter_id=matter.id, document_id=link.document_id, evidence_role='confirmation', created_by=actor.id))
                doc = session.get(Document, link.document_id)
                mail = session.scalar(select(MailItem).where(MailItem.document_id == (doc.parent_id or doc.id)))
                if mail and not session.scalar(select(BusinessMatterMail.id).where(BusinessMatterMail.business_matter_id == matter.id, BusinessMatterMail.mail_item_id == mail.id)):
                    session.add(BusinessMatterMail(manager_id=change.manager_id, business_matter_id=matter.id, mail_item_id=mail.id, created_by=actor.id))
            if data.transaction:
                from .position_trade import sync_mail_route
                from .mail_routing import ensure_attachment_routes
                if mail:
                    ensure_attachment_routes(session, mail)
                sync_mail_route(session, change, matter, data.transaction.document_id, actor)
            matter.revision += 1
            matter.updated_by, matter.updated_at = actor.id, now()
            session.add(BusinessMatterTimeline(manager_id=change.manager_id, business_matter_id=matter.id, actor_id=actor.id,
                event_type='position_change_reviewed', details={'position_change_id': change.id, 'business_type': data.business_type, 'confirmation_date': day}))
        change.status, change.business_type, change.confirmation_date = 'completed', data.business_type, day
        change.missing_reason = data.missing_reason
        change.notes, change.completed_by, change.completed_at = data.notes.strip(), actor.id, now()
        touch(session, change, actor, 'completed', {'missing_reason': data.missing_reason, 'business_type': data.business_type, 'confirmation_date': day, 'notes': data.notes, 'matter_ids': [m.id for m in matters], 'document_ids': [x.document_id for x in links]})
        issue = session.scalar(select(ExceptionTask).where(ExceptionTask.manager_id == change.manager_id, ExceptionTask.dedup_key == f'position_change:{change.id}'))
        if issue:
            resolve_issue(session, issue, {'position_change_id': change.id, 'business_type': data.business_type, 'confirmation_date': day}, actor=actor)
        session.flush()
        return result(session, actor, change)
