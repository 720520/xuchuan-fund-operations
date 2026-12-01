"""Archive-oriented redemption schedules; no application deadlines or task generation."""
from datetime import date, timedelta

from fastapi import Depends, HTTPException, Query
from sqlalchemy import select

from . import schemas as S
from .db import now
from .models import OperationWorkItem, Product, ProductOperationException, ProductOperationRuleVersion, ShareClass
from .operation_rules import _rule_result, local_today, opening_occurrences
from .security import audit, require
from .trading_calendar import VERSION


def latest_rule(session, product_id):
    return session.scalar(select(ProductOperationRuleVersion).where(
        ProductOperationRuleVersion.product_id == product_id
    ).order_by(ProductOperationRuleVersion.version_no.desc()))


def opening_schedule(session, product_id, start, end, share_id=None):
    versions = list(session.scalars(select(ProductOperationRuleVersion).where(
        ProductOperationRuleVersion.product_id == product_id,
        ProductOperationRuleVersion.effective_from <= end.isoformat(),
    ).order_by(ProductOperationRuleVersion.version_no)))
    result, notices = {}, []
    for rule in versions:
        lower = max(start, date.fromisoformat(rule.effective_from))
        upper = min(end, date.fromisoformat(rule.effective_to)) if rule.effective_to else end
        if lower > upper:
            continue
        if rule.share_class_ids and share_id not in rule.share_class_ids:
            notices.append("部分开放规则仅适用于指定份额类别，请选择相应份额后查看。")
            continue
        if rule.closed_ended:
            notices.append("产品处于封闭式设置，未自动提供固定开放日。")
            continue
        if rule.closed_period_end:
            lower = max(lower, date.fromisoformat(rule.closed_period_end) + timedelta(days=1))
        if rule.term_end:
            upper = min(upper, date.fromisoformat(rule.term_end))
        if lower > upper:
            continue
        occurrences, errors = opening_occurrences(rule.redemption_rule, lower, upper)
        notices.extend(message for _, message in errors)
        for item in occurrences:
            # A postponed nominal date cannot precede the rule's effective period.
            originals = [d for d in item['nominal_dates'] if d.isoformat() >= rule.effective_from]
            if originals:
                result[item['date']] = {**item, 'nominal_dates': originals, 'rule_version_id': rule.id, 'temporary': False}
    exceptions = list(session.scalars(select(ProductOperationException).where(
        ProductOperationException.product_id == product_id,
        ProductOperationException.status == 'active',
        ProductOperationException.business_type.in_(['redemption', 'both']),
        ProductOperationException.event_date >= start.isoformat(),
        ProductOperationException.event_date <= end.isoformat(),
    ).order_by(ProductOperationException.created_at, ProductOperationException.id)))
    # An explicit closure wins when overlapping notices disagree.
    for exception in exceptions:
        day = date.fromisoformat(exception.event_date)
        if exception.action == 'open':
            applicable = next((r for r in reversed(versions) if r.effective_from <= exception.event_date
                and (not r.effective_to or r.effective_to >= exception.event_date)), None)
            if applicable and applicable.share_class_ids and share_id not in applicable.share_class_ids:
                continue
            result[day] = {'date': day, 'nominal_dates': [day], 'rule_version_id': applicable.id if applicable else None, 'temporary': True}
    for exception in exceptions:
        if exception.action == 'close':
            result.pop(date.fromisoformat(exception.event_date), None)
    current = latest_rule(session, product_id)
    if not result and not notices:
        notices.append("此日期范围没有可关联的开放日；可调整申请日期，或暂不关联后保存记录。")
    return {'items': [result[key] for key in sorted(result)], 'notices': list(dict.fromkeys(notices)),
            'settings_version_id': current.id if current else None, 'calendar_version': VERSION}


def validate_matter_opening(session, payload):
    if not payload.validate_opening_date or not payload.open_date:
        return
    if payload.business_type != 'redemption':
        raise HTTPException(422, '开放日选择仅用于赎回业务')
    # Serialize selection validation against rule edits; existing saved records stay frozen.
    session.scalar(select(Product).where(Product.id == payload.product_id).with_for_update())
    current = latest_rule(session, payload.product_id)
    if payload.opening_settings_version_id != (current.id if current else None):
        raise HTTPException(409, '开放规则已变化，请刷新开放日列表后重新选择')
    schedule = opening_schedule(session, payload.product_id, payload.open_date, payload.open_date, payload.share_id)
    if not schedule['items']:
        raise HTTPException(409, '该日期已不是可关联开放日，请刷新列表后重新选择')


def register_opening_routes(app, db, user):
    @app.get('/api/products/{product_id}/opening-dates')
    def get_opening_dates(product_id: str, start: date, days: int = Query(180, ge=1, le=366),
                          share_id: str | None = None, actor=Depends(user), session=Depends(db, scope='function')):
        product = session.get(Product, product_id)
        if not product:
            raise HTTPException(404, '产品不存在')
        require(session, actor, product.manager_id, 'read', product.id)
        if share_id and not session.scalar(select(ShareClass.id).where(ShareClass.id == share_id, ShareClass.product_id == product_id)):
            raise HTTPException(422, '份额类别不属于当前产品')
        return opening_schedule(session, product_id, start, start + timedelta(days=days-1), share_id)

    @app.post('/api/products/{product_id}/opening-preview')
    def preview_opening(product_id: str, data: S.ProductOpeningSave, actor=Depends(user), session=Depends(db, scope='function')):
        product = session.get(Product, product_id)
        if not product:
            raise HTTPException(404, '产品不存在')
        require(session, actor, product.manager_id, 'admin')
        start = max(local_today(), data.effective_from)
        end = start + timedelta(days=180)
        current = latest_rule(session, product_id)
        notices = []
        if current:
            if current.closed_ended:
                return {'items': [], 'notices': ['当前为封闭式产品，固定开放规则不可用。']}
            if current.closed_period_end:
                start = max(start, date.fromisoformat(current.closed_period_end) + timedelta(days=1))
            if current.term_end:
                end = min(end, date.fromisoformat(current.term_end))
            if current.share_class_ids:
                notices.append('此规则沿用现有的指定份额类别范围。')
        items, errors = opening_occurrences(data.redemption_rule.model_dump(), start, end) if start <= end else ([], [])
        for item in items:
            item['nominal_dates'] = [d for d in item['nominal_dates'] if d >= data.effective_from]
        items = [item for item in items if item['nominal_dates']]
        return {'items': items[:8], 'notices': notices + list(dict.fromkeys(message for _, message in errors))}

    @app.put('/api/products/{product_id}/opening-settings')
    def save_opening(product_id: str, data: S.ProductOpeningSave, actor=Depends(user), session=Depends(db, scope='function')):
        product = session.scalar(select(Product).where(Product.id == product_id).with_for_update())
        if not product:
            raise HTTPException(404, '产品不存在')
        require(session, actor, product.manager_id, 'admin')
        previous = latest_rule(session, product.id)
        if data.base_version_id != (previous.id if previous else None):
            raise HTTPException(409, '开放规则已被修改，请刷新后重试')
        if previous and data.effective_from.isoformat() < previous.effective_from:
            raise HTTPException(422, '生效日期不能早于上一版本；历史业务的开放日关联保持原样')
        config = data.redemption_rule.model_dump(mode='json')
        config['archive_only'] = True
        if previous and previous.closed_ended and config['mode'] not in {'none', 'manual'}:
            raise HTTPException(422, '当前为封闭式产品，请先核对产品运营设置')
        excluded = {'id', 'manager_id', 'product_id', 'version_no', 'status', 'effective_from', 'effective_to',
                    'redemption_rule', 'confirmed_by', 'confirmed_at', 'created_at'}
        inherited = {column.name: getattr(previous, column.name) for column in previous.__table__.columns
                     if column.name not in excluded} if previous else {'subscription_rule': {'mode': 'none'}}
        if data.source_note.strip():
            # Keep the previous evidence reference; this is a description of the new rule.
            inherited['source_note'] = data.source_note.strip()
        timestamp = now()
        if previous:
            previous.status = 'superseded'
            previous.effective_to = (data.effective_from - timedelta(days=1)).isoformat()
        rule = ProductOperationRuleVersion(manager_id=product.manager_id, product_id=product.id,
            version_no=previous.version_no+1 if previous else 1, status='active',
            effective_from=data.effective_from.isoformat(), effective_to=None, redemption_rule=config,
            confirmed_by=actor.id, confirmed_at=timestamp, created_at=timestamp, **inherited)
        session.add(rule)
        session.flush()
        # Archive-only rules retire outstanding legacy redemption deadline tasks.
        for item in session.scalars(select(OperationWorkItem).where(
            OperationWorkItem.product_id == product.id,
            OperationWorkItem.business_date >= data.effective_from.isoformat(),
            OperationWorkItem.kind.in_(['redemption_open', 'redemption_confirm_due', 'redemption_payment_due']),
            OperationWorkItem.status.in_(['open', 'waiting']),
        )):
            item.status, item.updated_at, item.revision = 'cancelled', timestamp, item.revision + 1
            item.details = {**item.details, 'superseded_by_version': rule.version_no}

        audit(session, actor, product.manager_id, 'product_operation.opening_settings_saved', rule.id,
              {'product_id': product.id, 'previous_version_id': data.base_version_id, 'settings': data.model_dump(mode='json')})
        return _rule_result(session, rule)
