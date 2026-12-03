"""Audited, transaction-owned repair for a share mistakenly registered as a fund.

Immutable originals and NAV observations stay intact. NAV attribution is appended;
mutable position ownership is corrected without changing amounts or source IDs.
"""
from sqlalchemy import select, func, update, delete
from .db import Base, now
from .models import (Product, ShareClass, ProductCodeAlias, ValuationSnapshot, NavRecord,
    NavSource, EffectiveNav, InvestorPositionSnapshot, InvestorProduct, PositionChange,
    ExceptionTask, MailItemProduct, DocumentMaterialProduct, ParseJob, Document)
from .security import audit, require
from .valuations import lock_manager


MUTABLE = {InvestorPositionSnapshot, PositionChange, ExceptionTask}
ASSOCIATIONS = {InvestorProduct:'investor_id', MailItemProduct:'mail_item_id', DocumentMaterialProduct:'document_id'}
ALLOWED = {'share_classes','nav_records','documents'} | {m.__tablename__ for m in MUTABLE | set(ASSOCIATIONS)}


def repair_share_product(db, source_id, target_id, reason, actor=None, *, apply=False):
    source, target = db.get(Product, source_id), db.get(Product, target_id)
    if not source or not target or source.id == target.id or source.manager_id != target.manager_id:
        raise ValueError('归并必须选择本牌照的两个不同产品')
    if actor:
        require(db, actor, source.manager_id, 'write')
        require(db, actor, source.manager_id, 'investor_write')
    lock_manager(db, source.manager_id)
    existing = db.get(ProductCodeAlias, (source.manager_id, source.code))
    if existing:
        if existing.product_id == target.id and existing.source_product_id == source.id and source.lifecycle_status == 'archived':
            return {'status':'already_repaired','source_id':source.id,'target_id':target.id}
        raise ValueError('份额代码已有其他映射')
    if not reason.strip() or source.name != target.name or source.currency != target.currency or target.lifecycle_status != 'active':
        raise ValueError('须提供归并原因，产品全称和币种须一致，主产品须有效')
    source_shares = list(db.scalars(select(ShareClass).where(ShareClass.product_id == source.id)))
    if len(source_shares) != 1 or source_shares[0].name in {'总','总份额'}:
        raise ValueError('仅支持误建为产品的单一分类份额；整基金须另行核对')
    old_share = source_shares[0]
    share = db.scalar(select(ShareClass).where(ShareClass.product_id == target.id, ShareClass.name == old_share.name))
    if not share:
        raise ValueError('主产品尚未建立对应份额类别')
    from .candidate_shares import candidate_share_names
    proof = [s.id for s in db.scalars(select(ValuationSnapshot).where(ValuationSnapshot.product_id == target.id, ValuationSnapshot.valid.is_(True)))
        if any(c['code'] == source.code and candidate_share_names([c['name']], target.name) == [share.name]
               for c in s.payload.get('classes', []))]
    if not proof:
        raise ValueError('缺少主产品有效估值表中的份额代码及类别证据，不自动归并')
    counts = {}
    for table in Base.metadata.sorted_tables:
        if 'product_id' not in table.c: continue
        count = db.scalar(select(func.count()).select_from(table).where(table.c.product_id == source.id))
        if count:
            counts[table.name] = count
            if table.name not in ALLOWED:
                raise ValueError(f'归并前须处理关联记录：{table.name} ({count})')
    positions = list(db.scalars(select(InvestorPositionSnapshot).where(InvestorPositionSnapshot.product_id == source.id)))
    for position in positions:
        if position.share_id != old_share.id:
            raise ValueError('历史持仓类别与待归并份额不一致')
        collision = db.scalar(select(InvestorPositionSnapshot.id).where(
            InvestorPositionSnapshot.product_id == target.id, InvestorPositionSnapshot.share_id == share.id,
            InvestorPositionSnapshot.investor_id == position.investor_id,
            InvestorPositionSnapshot.as_of_date == position.as_of_date,
            InvestorPositionSnapshot.source_document_id == position.source_document_id))
        if collision:
            raise ValueError('主产品已有同来源持仓记录，须先核对重复记录')
    navs = list(db.scalars(select(NavRecord).where(NavRecord.product_id == source.id).order_by(NavRecord.received_at, NavRecord.id)))
    if any(n.validation or n.source in {'consolidated','valuation_table'} or not n.document_id or not n.row_key for n in navs):
        raise ValueError('历史净值包含待核对或特殊来源，须单独处理归属')
    if db.scalar(select(ExceptionTask.id).where(ExceptionTask.product_id == source.id, ExceptionTask.kind != 'investor_share', ExceptionTask.status != 'resolved')):
        raise ValueError('重复产品尚有净值等未解决异常，请先核对')
    for model, key in ASSOCIATIONS.items():
        for old in db.scalars(select(model).where(model.product_id == source.id)):
            other = db.scalar(select(model).where(model.product_id == target.id, getattr(model,key) == getattr(old,key)))
            if model == InvestorProduct and other and old.status != other.status:
                raise ValueError('投资者产品关系状态冲突，须先核对')
    result = {'status':'planned','source_id':source.id,'target_id':target.id,'source_code':source.code,
              'source_share_id':old_share.id,'target_share_id':share.id,'share_name':share.name,
              'counts':counts,'evidence_snapshot_ids':proof,'reason':reason}
    if not apply: return result
    db.add(ProductCodeAlias(manager_id=source.manager_id, code=source.code, product_id=target.id,
        share_id=share.id, source_product_id=source.id, reason=reason))
    db.flush()
    from .nav import add_nav
    from .nav_reconciliation import observation, attach_source
    corrections = {}
    for old in navs:
        corrected = add_nav(db, target.manager_id, target, share,
            {**observation(old),'valuation_date':old.valuation_date}, actor,
            db.get(Document, old.document_id), old.row_key, parser_version='share-attribution:1')
        corrections[old.id] = corrected.id
        for evidence in db.scalars(select(NavSource).where(NavSource.record_id == old.id)):
            attach_source(db, corrected, evidence.document_id, evidence.row_key, evidence.values, evidence.parser_version)
    # Check new ownership for all originally selected dates before retiring pointers.
    for old in db.scalars(select(EffectiveNav).where(EffectiveNav.share_id == old_share.id)):
        if not db.get(EffectiveNav, (share.id, old.valuation_date)):
            raise ValueError('归并后净值尚未通过校验，事务应回滚')
    db.execute(delete(EffectiveNav).where(EffectiveNav.share_id == old_share.id))
    for model in MUTABLE:
        db.execute(update(model).where(model.product_id == source.id).values(product_id=target.id, share_id=share.id))
    for model, key in ASSOCIATIONS.items():
        for old in list(db.scalars(select(model).where(model.product_id == source.id))):
            other = db.scalar(select(model).where(model.product_id == target.id, getattr(model,key) == getattr(old,key)))
            if other: db.delete(old)
            else: old.product_id = target.id
    # Update the current parse result's pointers, preserving original parsed text.
    for job in db.scalars(select(ParseJob).where(ParseJob.manager_id == source.manager_id)):
        ids = (job.result or {}).get('record_ids', [])
        if any(i in corrections for i in ids):
            job.result = {**job.result, 'record_ids':[corrections.get(i,i) for i in ids]}
    source.lifecycle_status, source.expected = 'archived', False
    source.lifecycle_date = now()[:10]
    source.lifecycle_reason = f'份额误建归并至 {target.code} / {share.name}：{reason}'
    source.lifecycle_updated_at = now()
    source.lifecycle_updated_by = actor.id if actor else None
    result.update(status='repaired', nav_corrections=corrections)
    audit(db, actor, target.manager_id, 'product.share_registration_repaired', source.id, result)
    db.flush()
    return result
