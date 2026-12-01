"""One reviewed confirmation -> one business record; never posts holding events."""
from decimal import Decimal
from fastapi import HTTPException
from sqlalchemy import select, or_
from .db import now
from .models import (BusinessMatter, BusinessMatterDocument, Document, Investor, Product, ShareClass,
    PositionConfirmation, PositionChangeMatter, MailAttachmentRoute, MailAttachmentDecision,
    InvestorPositionSnapshot)
from .security import audit
from .confirmation_pdf import explicit_class


def total_redemption_matches(db, change, record):
    """A class confirmation may explain an aggregate exit, never a partial delta.

    This is evidence matching only. It neither reclassifies the holding nor posts
    a trade. The original printed class stays attached to the reviewed record.
    """
    if not explicit_class(record.get('share_name')) or not record.get('share_class_source'):
        return False
    configured = {s.name for s in db.scalars(select(ShareClass).where(ShareClass.product_id == change.product_id))
                  if s.name not in {'总', '总份额'}}
    if configured and explicit_class(record['share_name']) not in {explicit_class(name) for name in configured}:
        return False
    investor = db.get(Investor, change.investor_id)
    if db.scalar(select(Investor.id).where(Investor.manager_id == change.manager_id,
            Investor.display_name == investor.display_name, Investor.id != investor.id).limit(1)):
        return False
    if record.get('business_type') != 'redemption' or record.get('share_balance') is None:
        return False
    if change.review_reason not in {None, 'missing_from_statement'}:
        return False
    before = db.get(InvestorPositionSnapshot, change.before_snapshot_id)
    after = db.get(InvestorPositionSnapshot, change.after_snapshot_id) if change.after_snapshot_id else None
    upper = after.as_of_date if after else change.missing_as_of_date
    day = record.get('confirmation_date', '')
    if not before or not upper or not before.as_of_date < day <= upper:
        return False
    try:
        if (Decimal(record['share_balance']) != 0 or Decimal(record['units']) != before.units
                or before.units <= 0 or (after and after.units != 0)):
            return False
    except (ArithmeticError, KeyError, ValueError):
        return False
    history = list(db.scalars(select(InvestorPositionSnapshot).where(
        InvestorPositionSnapshot.manager_id == change.manager_id,
        InvestorPositionSnapshot.product_id == change.product_id,
        InvestorPositionSnapshot.investor_id == change.investor_id,
        InvestorPositionSnapshot.as_of_date <= upper).order_by(InvestorPositionSnapshot.as_of_date.desc())))
    latest = {}
    for snapshot in history:
        # Conflicting aggregate baselines, intervening movements and any positive
        # class holding need a reviewer to establish the scope instead.
        if snapshot.share_id == change.share_id:
            if snapshot.as_of_date == before.as_of_date and snapshot.units != before.units:
                return False
            if before.as_of_date < snapshot.as_of_date <= upper:
                expected = before.units if snapshot.as_of_date < day else Decimal(0)
                if snapshot.units != expected:
                    return False
        else:
            latest.setdefault(snapshot.share_id, snapshot.as_of_date)
            if (snapshot.as_of_date >= before.as_of_date or snapshot.as_of_date == latest[snapshot.share_id]) and snapshot.units > 0:
                return False
    return True


def confirmation_share_matches(db, change, record):
    share = db.get(ShareClass, change.share_id) if change.share_id else None
    if record.get('share_scope') == 'fund':
        return (share is None or share.name in {'总', '总份额'}) and not db.scalar(
            select(ShareClass.id).where(ShareClass.product_id == change.product_id,
                ShareClass.id != change.share_id if change.share_id else True).limit(1))
    target = share.name if share else '总份额'
    if target in {'总', '总份额'} and explicit_class(record.get('share_name')):
        return total_redemption_matches(db, change, record)
    return (explicit_class(record.get('share_name')) or record.get('share_name')) == (explicit_class(target) or target)


def identity_matches(db, change, record):
    product = db.get(Product, change.product_id)
    investor = db.get(Investor, change.investor_id)
    return (record.get('product_code') == product.code
        and record.get('investor_name') == investor.display_name
        and confirmation_share_matches(db, change, record))


def register_trade(db, change, data, links, matters, day, actor, *, system_repair=False):
    facts = data.transaction
    if data.business_type not in {'subscription', 'purchase', 'redemption'}:
        raise HTTPException(422, '仅单笔认购、申购、赎回可同步登记；多笔交易请分别核对')
    if facts.document_id not in {link.document_id for link in links}:
        raise HTTPException(422, '请选择已关联的交易确认单作为登记依据')
    if len(matters) > 1:
        raise HTTPException(422, '已关联多笔业务，请分别核对确认单后登记')
    document = db.get(Document, facts.document_id)
    cached = db.get(PositionConfirmation, document.id)
    if cached and cached.records:
        records = [r for r in cached.records if identity_matches(db, change, r)]
        if len(records) != 1:
            raise HTTPException(422, '确认单中的产品、投资者或份额类别不匹配，或存在多笔交易，请核对原件')
        recognized = records[0]
        if (recognized['business_type'] != data.business_type or recognized['confirmation_date'] != day
                or Decimal(recognized['units']) != facts.confirmed_shares
                or (recognized.get('amount') is not None and Decimal(recognized['amount']) != facts.confirmed_amount)
                or (recognized.get('business_ref') and facts.business_ref != recognized['business_ref'])):
            raise HTTPException(422, '登记字段与确认单识别结果不一致，请核对份额、金额、日期及业务编号')
    # Manager lock is held by the calling review endpoint. Include completed records in dedup.
    scope = (BusinessMatter.manager_id == change.manager_id,
        BusinessMatter.product_id == change.product_id, BusinessMatter.investor_id == change.investor_id,
        BusinessMatter.share_id == change.share_id, BusinessMatter.business_type == data.business_type)
    same_documents = select(Document.id).where(Document.manager_id == change.manager_id, Document.sha256 == document.sha256)
    by_document = BusinessMatter.id.in_(select(BusinessMatterDocument.business_matter_id).where(
        BusinessMatterDocument.document_id.in_(same_documents), BusinessMatterDocument.evidence_role == 'confirmation'))
    selectors = [by_document]
    if facts.business_ref:
        selectors.append(BusinessMatter.external_business_ref == facts.business_ref)
    if cached and cached.records and explicit_class(recognized.get('share_name')):
        # A receipt already registered under its printed class must not be posted
        # again under the aggregate holding scope (or the reverse).
        other_scope = BusinessMatter.share_id.is_not(None) if change.share_id is None else or_(
            BusinessMatter.share_id.is_(None), BusinessMatter.share_id != change.share_id)
        if db.scalar(select(BusinessMatter.id).where(*scope[:3],
                BusinessMatter.business_type == data.business_type, other_scope, or_(*selectors)).limit(1)):
            raise HTTPException(409, '这份确认单已在其他份额类别登记，请核对已有申赎记录，避免重复登记')
    matches = list(db.scalars(select(BusinessMatter).where(*scope, or_(*selectors)).with_for_update()))
    if len(matches) > 1 or (matters and matches and matters[0].id != matches[0].id):
        raise HTTPException(409, '确认单已关联其他申赎记录，请先核对已有记录，避免重复登记')
    matter = matters[0] if matters else matches[0] if matches else None
    if not matter:
        # An otherwise identical trade is ambiguous without a stable reference: require explicit reuse.
        possible = db.scalar(select(BusinessMatter.id).where(*scope, or_(
            BusinessMatter.work_status == 'pending',
            (BusinessMatter.confirmation_date == day) & (BusinessMatter.confirmed_shares == facts.confirmed_shares))).limit(1))
        if possible:
            raise HTTPException(409, '已有可能对应的申赎，请在“关联已有申赎”中选择后保存')
        matter = BusinessMatter(manager_id=change.manager_id, product_id=change.product_id,
            investor_id=change.investor_id, share_id=change.share_id, business_type=data.business_type,
            status='confirmed', work_status='completed', created_by=actor.id, updated_by=actor.id,
            notes=data.notes)
        db.add(matter); db.flush()
    if matter.business_type != data.business_type or matter.status in {'failed', 'withdrawn'}:
        raise HTTPException(422, '已有申赎类型或状态与确认单不符，请先核对业务记录')
    updates = {'confirmation_date': day, 'confirmed_shares': facts.confirmed_shares,
               'confirmed_amount': facts.confirmed_amount}
    if facts.business_ref:
        updates['external_business_ref'] = facts.business_ref
    for field, value in updates.items():
        old = getattr(matter, field)
        if old is not None and old != '' and old != value:
            raise HTTPException(409, '已有申赎的确认字段不同，未覆盖原记录，请先核对')
        setattr(matter, field, value)
    if matter.status in {'draft', 'applied', 'accepted'}:
        matter.status = 'confirmed'
    relation = db.scalar(select(PositionChangeMatter).where(PositionChangeMatter.change_id == change.id,
                                                           PositionChangeMatter.matter_id == matter.id))
    if relation:
        relation.rejected = False
    else:
        db.add(PositionChangeMatter(manager_id=change.manager_id, change_id=change.id, matter_id=matter.id))
    change.transaction_details = facts.model_dump(mode='json')
    if cached and cached.records:
        # Keep source class separate from the holding/business scope in the audit.
        source = {key: recognized[key] for key in ('share_name', 'share_scope', 'raw_share_name',
            'fee_mode', 'fund_short_name', 'share_class_source', 'share_balance', 'recognition_version',
            'product_code', 'custodian_product_code', 'product_code_source') if key in recognized}
    else:
        source = None
    audit(db, None if system_repair else actor, change.manager_id, 'position_change.trade_registered', change.id,
          change.transaction_details | {'matter_id': matter.id, 'confirmation_date': day,
              'system_repair': system_repair, 'original_reviewer_id': actor.id if system_repair else None,
              'confirmation_share_evidence': source})
    return matter


def sync_mail_route(db, change, matter, document_id, actor, *, system_repair=False):
    # Only a selected confirmation is marked handled. Contracts/other evidence stay separate.
    routes = list(db.scalars(select(MailAttachmentRoute).where(
        MailAttachmentRoute.manager_id == change.manager_id,
        MailAttachmentRoute.document_id == document_id).with_for_update()))
    for route in routes:
        if route.confirmed_business_matter_id == matter.id and route.status == 'confirmed':
            continue
        if route.confirmed_business_matter_id and route.confirmed_business_matter_id != matter.id:
            raise HTTPException(409, '邮件附件已关联另一笔业务，请先核对，未覆盖原关联')
        route.confirmed_business_matter_id = matter.id
        route.category = 'subscription_redemption_confirmation'
        route.status, route.updated_at = 'confirmed', now()
        route.revision += 1
        db.add(MailAttachmentDecision(manager_id=change.manager_id, route_id=route.id,
            decision='confirmed', business_matter_id=matter.id, actor_id=actor.id,
            reason='依原核对结论补登记确认单' if system_repair else '份额核对时统一登记确认单', details={'position_change_id': change.id,
                'via': 'position_change', 'evidence_role': 'confirmation', 'system_repair': system_repair}, created_at=now()))


def backfill_reviewed_trade(db, settings, target):
    """Apply explicit, verified facts to a legacy completed review; never infer amounts."""
    from .models import (PositionChange, PositionChangeDocument, InvestorPositionSnapshot,
        User, BusinessMatterMail, BusinessMatterTimeline, MailItem)
    from .position_changes import ConfirmedTrade
    from .position_imports import lock_position_manager
    from .storage import open_verified
    from types import SimpleNamespace
    from datetime import date

    change = db.get(PositionChange, target['change_id'])
    if not change:
        raise ValueError('核对记录不存在')
    lock_position_manager(db, change.manager_id)
    change = db.scalar(select(PositionChange).where(PositionChange.id == change.id)
        .with_for_update().execution_options(populate_existing=True))
    for field in ('product_id', 'investor_id', 'share_id'):
        if getattr(change, field) != target[field]:
            raise ValueError('补登记清单与核对对象不符')
    if (change.status != 'completed' or change.business_type != 'redemption'
            or (change.missing_key and change.missing_reason != 'redeemed')):
        raise ValueError('只修复已人工确认赎回的旧核对')
    facts = ConfirmedTrade.model_validate(target['transaction'])
    day = date.fromisoformat(target['confirmation_date']).isoformat()
    document = db.get(Document, facts.document_id)
    if not document or document.manager_id != change.manager_id or document.sha256 != target['sha256']:
        raise ValueError('确认函校验不符')
    open_verified(settings, document)
    links = list(db.scalars(select(PositionChangeDocument).where(
        PositionChangeDocument.change_id == change.id, PositionChangeDocument.method != 'rejected')))
    if facts.document_id not in {link.document_id for link in links}:
        raise ValueError('确认函未关联到原核对记录')
    existing_ids = list(db.scalars(select(PositionChangeMatter.matter_id).where(
        PositionChangeMatter.change_id == change.id, PositionChangeMatter.rejected.is_(False))))
    if change.transaction_details:
        if change.transaction_details == facts.model_dump(mode='json') and change.confirmation_date == day and len(existing_ids) == 1:
            return {'status': 'already_registered', 'matter_id': existing_ids[0]}
        raise ValueError('已有登记内容，拒绝覆盖')
    if change.revision != target['revision'] or existing_ids:
        raise ValueError('核对记录已更新或已有业务关联，拒绝自动补登记')
    before = db.get(InvestorPositionSnapshot, change.before_snapshot_id)
    after = db.get(InvestorPositionSnapshot, change.after_snapshot_id) if change.after_snapshot_id else None
    lower = before.as_of_date <= day if change.missing_key else before.as_of_date < day
    upper_day = after.as_of_date if after else change.missing_as_of_date
    if not lower or not upper_day or day > upper_day or (after and after.units >= before.units):
        raise ValueError('确认日期不在核对区间内')
    reviewer = db.get(User, change.completed_by)
    if not reviewer:
        raise ValueError('原核对人不存在')
    original_day = change.confirmation_date
    data = SimpleNamespace(transaction=facts, business_type='redemption', notes=change.notes)
    matter = register_trade(db, change, data, links, [], day, reviewer, system_repair=True)
    if not db.scalar(select(BusinessMatterDocument.id).where(
        BusinessMatterDocument.business_matter_id == matter.id,
        BusinessMatterDocument.document_id == document.id,
        BusinessMatterDocument.evidence_role == 'confirmation')):
        db.add(BusinessMatterDocument(manager_id=change.manager_id, business_matter_id=matter.id,
            document_id=document.id, evidence_role='confirmation', created_by=reviewer.id))
    mail = db.scalar(select(MailItem).where(MailItem.document_id == (document.parent_id or document.id)))
    if mail and not db.scalar(select(BusinessMatterMail.id).where(
        BusinessMatterMail.business_matter_id == matter.id, BusinessMatterMail.mail_item_id == mail.id)):
        db.add(BusinessMatterMail(manager_id=change.manager_id, business_matter_id=matter.id,
            mail_item_id=mail.id, created_by=reviewer.id))
    sync_mail_route(db, change, matter, document.id, reviewer, system_repair=True)
    change.confirmation_date, change.updated_at = day, now()
    change.revision += 1
    details = {'original_confirmation_date': original_day, 'confirmation_date': day,
        'original_reviewer_id': reviewer.id, 'original_completed_at': change.completed_at,
        'document_id': document.id, 'document_sha256': document.sha256,
        'matter_id': matter.id, 'position_change_id': change.id,
        'reason': '根据已关联确认函补齐旧版已办结核对的业务登记'}
    audit(db, None, change.manager_id, 'position_change.legacy_trade_backfilled', change.id, details)
    db.add(BusinessMatterTimeline(manager_id=change.manager_id, business_matter_id=matter.id,
        event_type='legacy_review_backfilled', actor_id=None, details=details))
    db.flush()
    return {'status': 'registered', 'matter_id': matter.id}
