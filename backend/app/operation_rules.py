"""Versioned product operation cards, fixed date rules and daily workbench."""

from calendar import monthrange
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from fastapi import Depends, HTTPException, Query
from sqlalchemy import func, or_, select

from . import schemas as S
from .db import now
from .models import (
    AccountOpeningBatch,
    AccountOpeningBatchItem,
    Document,
    MailAction,
    MailItem,
    OperationWorkItem,
    Product,
    ProductGrant,
    ProductOperationException,
    ProductOperationRuleVersion,
    ShareClass,
)
from .security import audit, require, rights
from .trading_calendar import CalendarUnavailable, VERSION, is_trading_day, is_workday


SHANGHAI = ZoneInfo("Asia/Shanghai")
GENERATED_KINDS = {
    "subscription_open", "subscription_confirm_due", "redemption_open",
    "redemption_confirm_due", "redemption_payment_due", "disclosure_due",
    "term_due", "rule_confirmation",
}


def local_today():
    return datetime.now(SHANGHAI).date()


def _month_sequence(start, end):
    year, month = start.year, start.month
    while (year, month) <= (end.year, end.month):
        yield year, month
        month += 1
        if month == 13:
            year, month = year + 1, 1


def _resolve_holiday(candidate, config):
    is_open_day = is_workday if config.get("calendar_basis") == "workday" else is_trading_day
    try:
        if is_open_day(candidate):
            return candidate, None
        if config.get("holiday_policy") == "skip":
            return None, None
        resolved = candidate
        while True:
            resolved += timedelta(days=1)
            if config.get("same_week_only") and resolved.isocalendar()[:2] != candidate.isocalendar()[:2]:
                return None, None
            if is_open_day(resolved):
                return resolved, None
    except CalendarUnavailable as error:
        return None, str(error)


def opening_occurrences(config, start, end):
    """Resolve full periods before filtering; preserve nominal dates for display."""
    mode = config.get("mode", "none")
    if mode in {"none", "manual"}:
        return [], []
    # Include the previous month so holiday carry-over is independent of query start.
    first = start.replace(day=1) - timedelta(days=1)
    begin = first.replace(day=1)
    candidates, uncertainties = [], []
    if mode == "weekly":
        current = begin
        while current <= end:
            if current.weekday() in config.get("weekdays", []):
                candidates.append(current)
            current += timedelta(days=1)
    else:
        for year, month in _month_sequence(begin, end):
            last = monthrange(year, month)[1]
            if mode in {"quarterly", "quarterly_first_n_trading_days"} and (month - 1) % 3 + 1 != config.get("quarter_month"):
                continue
            if mode in {"monthly", "quarterly"}:
                day = last if config.get("month_end") else config["day"]
                if day > last and config.get("short_month_policy", "month_end") == "skip":
                    continue
                candidates.append(date(year, month, min(day, last)))
            elif mode == "monthly_nth_weekday":
                day = 1 + (config["weekdays"][0] - date(year, month, 1).weekday()) % 7 + 7 * (config["nth"] - 1)
                if day <= last:
                    candidates.append(date(year, month, day))
            elif mode == "quarterly_first_n_trading_days":
                found = 0
                for day in range(1, last + 1):
                    candidate = date(year, month, day)
                    try:
                        if is_trading_day(candidate):
                            candidates.append(candidate)
                            found += 1
                            if found >= config["business_days"]:
                                break
                    except CalendarUnavailable as error:
                        if candidate >= start:
                            uncertainties.append((candidate, str(error)))
                        break
    occurrences = {}
    for candidate in candidates:
        if candidate > end:
            continue
        resolved, error = _resolve_holiday(candidate, config)
        if error and candidate >= start:
            uncertainties.append((candidate, error))
        elif resolved and start <= resolved <= end:
            occurrences.setdefault(resolved, []).append(candidate)
    return [{"date": resolved, "nominal_dates": sorted(set(originals))}
            for resolved, originals in sorted(occurrences.items())], uncertainties


def calculate_opening_dates(config, start, end):
    occurrences, uncertainties = opening_occurrences(config, start, end)
    return [item["date"] for item in occurrences], uncertainties


def _offset_day(origin, offset, basis):
    if basis == "calendar_day":
        return origin + timedelta(days=offset), None
    result = origin
    try:
        for _ in range(offset):
            result += timedelta(days=1)
            while not is_trading_day(result):
                result += timedelta(days=1)
        return result, None
    except CalendarUnavailable as error:
        return None, str(error)


def _due_at(day, cutoff="18:00"):
    return datetime.combine(
        day, time.fromisoformat(cutoff), tzinfo=SHANGHAI
    ).isoformat(timespec="minutes")


def _rule_result(session, value, *, include_source=False):
    source = session.get(Document, value.source_document_id) if include_source and value.source_document_id else None
    result = {
        **{column.name: getattr(value, column.name) for column in value.__table__.columns},
        "source_filename": source.filename if source else None,
    }
    if not include_source:
        result["source_document_id"] = None
    return result


def _exception_result(value, *, include_source=False):
    result = {column.name: getattr(value, column.name) for column in value.__table__.columns}
    if not include_source:
        result["source_document_id"] = None
    return result


def visible_work_items(manager_id, actor, permissions):
    conditions = [OperationWorkItem.manager_id == manager_id]
    if not permissions["all_products"]:
        conditions.append(OperationWorkItem.product_id.in_(
            select(ProductGrant.product_id).where(ProductGrant.user_id == actor.id)
        ))
    return conditions


def _work_item_query():
    return (select(OperationWorkItem, Product.name, Product.code, ProductOperationRuleVersion.version_no)
            .outerjoin(Product, Product.id == OperationWorkItem.product_id)
            .outerjoin(ProductOperationRuleVersion,
                       ProductOperationRuleVersion.id == OperationWorkItem.rule_version_id))


def _work_item_result(value, product_name, product_code, version_no):
    return {
        **{column.name: getattr(value, column.name) for column in value.__table__.columns},
        "product_name": product_name, "product_code": product_code,
        "rule_version_no": version_no,
    }


def _add_work_item(session, rule, *, kind, day, title, cutoff="18:00", exception=None, uncertain=False, reason="", details=None):
    if kind in {"disclosure_due", "term_due"}:
        completed = session.scalar(select(OperationWorkItem).where(
            OperationWorkItem.product_id == rule.product_id, OperationWorkItem.kind == kind,
            OperationWorkItem.business_date == day.isoformat(), OperationWorkItem.status.in_(["open", "waiting", "completed"]),
        ).limit(1))
        if completed:
            return completed, False
    key_source = f"exception:{exception.id}" if exception else f"rule:{rule.id}"
    dedup_key = f"{key_source}:{kind}:{day.isoformat()}"
    existing = session.scalar(select(OperationWorkItem).where(
        OperationWorkItem.manager_id == rule.manager_id,
        OperationWorkItem.dedup_key == dedup_key,
    ))
    if existing:
        return existing, False
    item = OperationWorkItem(
        manager_id=rule.manager_id, product_id=rule.product_id,
        rule_version_id=rule.id, exception_id=exception.id if exception else None,
        kind=kind, business_date=day.isoformat(), due_at=_due_at(day, cutoff),
        title=title, uncertain=uncertain, uncertainty_reason=reason,
        target_type="product", target_id=rule.product_id,
        details={"calendar_version": VERSION, **(details or {})},
        dedup_key=dedup_key,
    )
    session.add(item)
    return item, True


def _closed_exception_dates(session, rule, business_type, start, end):
    return set(session.scalars(select(ProductOperationException.event_date).where(
        ProductOperationException.product_id == rule.product_id,
        ProductOperationException.status == "active",
        ProductOperationException.action == "close",
        ProductOperationException.business_type.in_([business_type, "both"]),
        ProductOperationException.event_date >= start.isoformat(),
        ProductOperationException.event_date <= end.isoformat(),
    )))


def generate_rule_items(session, rule, start=None, end=None, *, include_opening=True):
    today = local_today()
    start = start or today - timedelta(days=31)
    end = end or today + timedelta(days=120)
    start = max(start, date.fromisoformat(rule.effective_from))
    if rule.effective_to:
        end = min(end, date.fromisoformat(rule.effective_to))
    # Same-day edits are allowed by the simple reminder UI. The newer version
    # owns that day, even when an older snapshot also starts on the same date.
    active = session.scalar(select(ProductOperationRuleVersion).where(
        ProductOperationRuleVersion.product_id == rule.product_id,
        ProductOperationRuleVersion.status == "active",
    ).order_by(ProductOperationRuleVersion.version_no.desc()))
    if active and active.version_no > rule.version_no:
        end = min(end, date.fromisoformat(active.effective_from) - timedelta(days=1))
    if end < start:
        return 0
    created = 0
    if include_opening and not rule.closed_ended:
        for business_type, config, confirm_offset, confirm_basis in (
            ("subscription", rule.subscription_rule, rule.subscription_confirm_offset, rule.subscription_confirm_basis),
            ("redemption", rule.redemption_rule, rule.redemption_confirm_offset, rule.redemption_confirm_basis),
        ):
            if config.get("archive_only"):
                continue
            dates, uncertainties = calculate_opening_dates(config, start, end)
            closed_dates = _closed_exception_dates(session, rule, business_type, start, end)
            for day in dates:
                if rule.closed_period_end and day <= date.fromisoformat(rule.closed_period_end):
                    continue
                if day.isoformat() in closed_dates:
                    continue
                prefix = "申购" if business_type == "subscription" else "赎回"
                _, added = _add_work_item(
                    session, rule, kind=f"{business_type}_open", day=day,
                    cutoff=config.get("cutoff", "15:00"), title=f"{prefix}开放日",
                    details={"business_type": business_type, "node": "open"},
                )
                created += int(added)
                confirm_day, error = _offset_day(day, confirm_offset, confirm_basis)
                if error:
                    _, added = _add_work_item(
                        session, rule, kind="rule_confirmation", day=day,
                        title=f"{prefix}确认期限待运营确认", uncertain=True, reason=error,
                        details={"business_type": business_type, "node": "confirmation"},
                    )
                else:
                    _, added = _add_work_item(
                        session, rule, kind=f"{business_type}_confirm_due", day=confirm_day,
                        title=f"{prefix}确认截止",
                        details={"business_type": business_type, "node": "confirmation", "open_date": day.isoformat()},
                    )
                created += int(added)
                if business_type == "redemption":
                    payment_day, error = _offset_day(day, rule.redemption_payment_offset, rule.redemption_payment_basis)
                    if error:
                        _, added = _add_work_item(
                            session, rule, kind="rule_confirmation", day=day,
                            title="赎回付款期限待运营确认", uncertain=True, reason=error,
                            details={"business_type": "redemption", "node": "payment"},
                        )
                    else:
                        _, added = _add_work_item(
                            session, rule, kind="redemption_payment_due", day=payment_day,
                            title="赎回付款截止",
                            details={"business_type": "redemption", "node": "payment", "open_date": day.isoformat()},
                        )
                    created += int(added)
            seen_uncertain = set()
            for candidate, reason in uncertainties:
                marker = (candidate.year, business_type)
                if marker in seen_uncertain:
                    continue
                seen_uncertain.add(marker)
                _, added = _add_work_item(
                    session, rule, kind="rule_confirmation", day=candidate,
                    title=f"{('申购' if business_type == 'subscription' else '赎回')}规则待运营确认",
                    uncertain=True, reason=reason,
                    details={"business_type": business_type, "node": "open"},
                )
                created += int(added)
    if rule.disclosure_day and rule.disclosure_months:
        for year, month in _month_sequence(start, end):
            if month not in rule.disclosure_months:
                continue
            day = date(year, month, min(rule.disclosure_day, monthrange(year, month)[1]))
            if start <= day <= end:
                _, added = _add_work_item(
                    session, rule, kind="disclosure_due", day=day, title="定期披露截止",
                    details={"frequency": rule.disclosure_frequency},
                )
                created += int(added)
    if rule.term_end:
        term_day = date.fromisoformat(rule.term_end)
        if start <= term_day <= end:
            _, added = _add_work_item(
                session, rule, kind="term_due", day=term_day, title="产品期限到期",
                details={"term_end": rule.term_end},
            )
            created += int(added)
    return created


def _active_rule_for_date(session, product_id, event_date):
    value = event_date.isoformat()
    return session.scalar(select(ProductOperationRuleVersion).where(
        ProductOperationRuleVersion.product_id == product_id,
        ProductOperationRuleVersion.effective_from <= value,
        (ProductOperationRuleVersion.effective_to.is_(None) | (ProductOperationRuleVersion.effective_to >= value)),
    ).order_by(ProductOperationRuleVersion.version_no.desc()))


def matter_rule_expectations(session, product_id, business_type, event_date):
    """Freeze the applicable rule and its calculable key dates onto a matter."""
    empty = {
        "operation_rule_version_id": None,
        "expected_confirmation_date": None,
        "expected_payment_date": None,
        "operation_rule_note": "未找到该日期生效的产品运营规则",
    }
    if not event_date:
        return {**empty, "operation_rule_note": "未填写开放日或申请日，无法计算预期日期"}
    rule = _active_rule_for_date(session, product_id, event_date)
    if not rule:
        return empty
    if business_type == "redemption" and rule.redemption_rule.get("archive_only"):
        return {**empty, "operation_rule_version_id": rule.id, "operation_rule_note": "开放日仅用于业务记录关联；确认及付款日期按材料填写"}
    normalized_type = "subscription" if business_type in {"subscription", "purchase"} else "redemption"
    confirm_offset = (
        rule.subscription_confirm_offset if normalized_type == "subscription"
        else rule.redemption_confirm_offset
    )
    confirm_basis = (
        rule.subscription_confirm_basis if normalized_type == "subscription"
        else rule.redemption_confirm_basis
    )
    confirm_day, confirm_error = _offset_day(event_date, confirm_offset, confirm_basis)
    payment_day, payment_error = (None, None)
    if normalized_type == "redemption":
        payment_day, payment_error = _offset_day(
            event_date, rule.redemption_payment_offset, rule.redemption_payment_basis
        )
    errors = [error for error in (confirm_error, payment_error) if error]
    return {
        "operation_rule_version_id": rule.id,
        "expected_confirmation_date": confirm_day.isoformat() if confirm_day else None,
        "expected_payment_date": payment_day.isoformat() if payment_day else None,
        "operation_rule_note": "；".join(dict.fromkeys(errors)),
    }


def _generate_exception_items(session, exception):
    event_date = date.fromisoformat(exception.event_date)
    rule = _active_rule_for_date(session, exception.product_id, event_date)
    if not rule:
        return 0
    if exception.action == "close":
        kinds = []
        if exception.business_type in {"subscription", "both"}:
            kinds += ["subscription_open", "subscription_confirm_due"]
        if exception.business_type in {"redemption", "both"}:
            kinds += ["redemption_open", "redemption_confirm_due", "redemption_payment_due"]
        candidates = list(session.scalars(select(OperationWorkItem).where(
            OperationWorkItem.product_id == exception.product_id,
            OperationWorkItem.rule_version_id == rule.id,
            OperationWorkItem.kind.in_(kinds),
            OperationWorkItem.status.in_(["open", "waiting"]),
        )))
        items = [item for item in candidates if (
            item.business_date == exception.event_date
            or item.details.get("open_date") == exception.event_date
        )]
        for item in items:
            item.status, item.updated_at, item.revision = "cancelled", now(), item.revision + 1
            item.details = {**item.details, "cancelled_by_exception_id": exception.id}
        return len(items)
    created = 0
    types = ["subscription", "redemption"] if exception.business_type == "both" else [exception.business_type]
    for business_type in types:
        prefix = "申购" if business_type == "subscription" else "赎回"
        _, added = _add_work_item(
            session, rule, kind=f"{business_type}_open", day=event_date,
            cutoff=exception.cutoff or "15:00", title=f"临时{prefix}开放",
            exception=exception, details={"business_type": business_type, "temporary": True},
        )
        created += int(added)
        confirm_offset = (
            rule.subscription_confirm_offset if business_type == "subscription"
            else rule.redemption_confirm_offset
        )
        confirm_basis = (
            rule.subscription_confirm_basis if business_type == "subscription"
            else rule.redemption_confirm_basis
        )
        confirm_day, error = _offset_day(event_date, confirm_offset, confirm_basis)
        if error:
            _, added = _add_work_item(
                session, rule, kind="rule_confirmation", day=event_date,
                title=f"临时{prefix}确认期限待运营确认", exception=exception,
                uncertain=True, reason=error,
                details={"business_type": business_type, "temporary": True, "node": "confirmation"},
            )
        else:
            _, added = _add_work_item(
                session, rule, kind=f"{business_type}_confirm_due", day=confirm_day,
                title=f"临时{prefix}确认截止", exception=exception,
                details={"business_type": business_type, "temporary": True,
                         "node": "confirmation", "open_date": exception.event_date},
            )
        created += int(added)
        if business_type == "redemption":
            payment_day, error = _offset_day(
                event_date, rule.redemption_payment_offset, rule.redemption_payment_basis
            )
            if error:
                _, added = _add_work_item(
                    session, rule, kind="rule_confirmation", day=event_date,
                    title="临时赎回付款期限待运营确认", exception=exception,
                    uncertain=True, reason=error,
                    details={"business_type": business_type, "temporary": True, "node": "payment"},
                )
            else:
                _, added = _add_work_item(
                    session, rule, kind="redemption_payment_due", day=payment_day,
                    title="临时赎回付款截止", exception=exception,
                    details={"business_type": business_type, "temporary": True,
                             "node": "payment", "open_date": exception.event_date},
                )
            created += int(added)
    return created


def register_operation_rule_routes(app, db, user, get_document):
    from .opening_settings import register_opening_routes
    register_opening_routes(app, db, user)
    @app.get("/api/products/{product_id}/operation-rules")
    def list_operation_rules(product_id: str, actor=Depends(user), session=Depends(db, scope="function")):
        product = session.get(Product, product_id)
        if not product:
            raise HTTPException(404, "产品不存在")
        require(session, actor, product.manager_id, "read", product.id)
        versions = list(session.scalars(select(ProductOperationRuleVersion).where(
            ProductOperationRuleVersion.product_id == product.id
        ).order_by(ProductOperationRuleVersion.version_no.desc())))
        exceptions = list(session.scalars(select(ProductOperationException).where(
            ProductOperationException.product_id == product.id
        ).order_by(ProductOperationException.event_date.desc(), ProductOperationException.created_at.desc())))
        def source_visible(document_id):
            if not document_id:
                return False
            try:
                get_document(session, actor, document_id)
                return True
            except HTTPException:
                return False

        return {
            "versions": [_rule_result(
                session, value, include_source=source_visible(value.source_document_id)
            ) for value in versions],
            "exceptions": [_exception_result(
                value, include_source=source_visible(value.source_document_id)
            ) for value in exceptions],
        }

    @app.post("/api/products/{product_id}/operation-rules", status_code=201)
    def create_operation_rule(product_id: str, data: S.ProductOperationRuleCreate, actor=Depends(user), session=Depends(db, scope="function")):
        product = session.scalar(select(Product).where(Product.id == product_id).with_for_update())
        if not product:
            raise HTTPException(404, "产品不存在")
        require(session, actor, product.manager_id, "admin")
        share_ids = set(data.share_class_ids)
        if share_ids:
            found_share_ids = set(session.scalars(select(ShareClass.id).where(
                ShareClass.product_id == product.id, ShareClass.id.in_(share_ids)
            )))
            if share_ids != found_share_ids:
                raise HTTPException(422, "份额类别不存在或不属于当前产品")
        if data.source_document_id:
            document = get_document(session, actor, data.source_document_id)
            if document.manager_id != product.manager_id:
                raise HTTPException(422, "规则来源原件不属于当前牌照")
        previous = session.scalar(select(ProductOperationRuleVersion).where(
            ProductOperationRuleVersion.product_id == product.id,
            ProductOperationRuleVersion.status == "active",
        ).order_by(ProductOperationRuleVersion.version_no.desc()).with_for_update())
        effective_from = data.effective_from.isoformat()
        if previous and effective_from <= previous.effective_from:
            raise HTTPException(422, "新规则生效日必须晚于当前版本生效日")
        version_no = (session.scalar(select(func.max(ProductOperationRuleVersion.version_no)).where(
            ProductOperationRuleVersion.product_id == product.id
        )) or 0) + 1
        timestamp = now()
        if previous:
            previous.status = "superseded"
            previous.effective_to = (data.effective_from - timedelta(days=1)).isoformat()
            for item in session.scalars(select(OperationWorkItem).where(
                OperationWorkItem.rule_version_id == previous.id,
                OperationWorkItem.business_date >= effective_from,
                OperationWorkItem.status.in_(["open", "waiting"]),
            )):
                item.status, item.updated_at, item.revision = "cancelled", timestamp, item.revision + 1
                item.details = {**item.details, "superseded_by_version": version_no}
        dumped = data.model_dump(mode="json")
        rule = ProductOperationRuleVersion(
            manager_id=product.manager_id, product_id=product.id, version_no=version_no,
            status="active", effective_to=None,
            **dumped, confirmed_by=actor.id, confirmed_at=timestamp, created_at=timestamp,
        )
        session.add(rule)
        session.flush()
        generated = generate_rule_items(session, rule)
        audit(session, actor, product.manager_id, "product_operation.rule_version_created", rule.id, {
            "product_id": product.id, "version_no": version_no,
            "effective_from": effective_from, "generated_items": generated,
            "source_document_id": data.source_document_id,
        })
        return {**_rule_result(session, rule, include_source=True), "generated_items": generated}

    @app.put("/api/products/{product_id}/reminder-settings")
    def save_reminders(product_id: str, data: S.ProductReminderSave, actor=Depends(user), session=Depends(db, scope="function")):
        product = session.scalar(select(Product).where(Product.id == product_id).with_for_update())
        if not product:
            raise HTTPException(404, "产品不存在")
        require(session, actor, product.manager_id, "admin")
        previous = session.scalar(select(ProductOperationRuleVersion).where(
            ProductOperationRuleVersion.product_id == product.id,
            ProductOperationRuleVersion.status == "active",
        ).order_by(ProductOperationRuleVersion.version_no.desc()))
        if data.base_version_id != (previous.id if previous else None):
            raise HTTPException(409, "提醒设置已被修改，请刷新后重试")
        day, timestamp = local_today(), now()
        if previous:
            day = max(day, date.fromisoformat(previous.effective_from))
        version_no = (session.scalar(select(func.max(ProductOperationRuleVersion.version_no)).where(
            ProductOperationRuleVersion.product_id == product.id)) or 0) + 1
        # Preserve existing institution/source details without making users enter
        # them again. NAV receipt scheduling remains in Product.expected/frequency.
        inherited = {key: getattr(previous, key) for key in (
            "share_class_ids", "custodian_name", "registrar_name", "administrator_name",
            "nav_frequency", "source_document_id", "source_page", "source_note",
            "subscription_rule", "redemption_rule", "closed_ended", "closed_period_end",
            "subscription_confirm_offset", "subscription_confirm_basis",
            "redemption_confirm_offset", "redemption_confirm_basis",
            "redemption_payment_offset", "redemption_payment_basis",
        )} if previous else {}
        waiting = {}
        if previous:
            previous.status = "superseded"
            previous.effective_to = (day - timedelta(days=1)).isoformat()
        # Retire all future pending versions, including remnants from legacy rules.
        for item in session.scalars(select(OperationWorkItem).where(
            OperationWorkItem.product_id == product.id,
            OperationWorkItem.business_date >= day.isoformat(),
            OperationWorkItem.kind.in_(GENERATED_KINDS),
            OperationWorkItem.status.in_(["open", "waiting"]),
        )):
            if item.status == "waiting":
                waiting[(item.kind, item.business_date)] = item.waiting_on
            item.status, item.updated_at, item.revision = "cancelled", timestamp, item.revision + 1
            item.details = {**item.details, "superseded_by_version": version_no}
        rule = ProductOperationRuleVersion(manager_id=product.manager_id, product_id=product.id,
            version_no=version_no, effective_from=day.isoformat(), status="active",
            disclosure_frequency="event_driven", disclosure_months=sorted(data.disclosure_months),
            disclosure_day=data.disclosure_day, term_end=data.term_end.isoformat() if data.term_end else None,
            confirmed_by=actor.id, confirmed_at=timestamp, **inherited)
        session.add(rule); session.flush()
        generated = generate_rule_items(session, rule, start=day, include_opening=False)
        session.flush()
        for item in session.scalars(select(OperationWorkItem).where(OperationWorkItem.rule_version_id == rule.id)):
            party = waiting.get((item.kind, item.business_date))
            if party:
                item.status, item.waiting_on = "waiting", party
        audit(session, actor, product.manager_id, "product_operation.reminders_saved", rule.id,
              {"product_id": product.id, "previous_version_id": data.base_version_id,
               "settings": data.model_dump(mode="json"), "generated_items": generated})
        return {**_rule_result(session, rule), "generated_items": generated}

    @app.post("/api/products/{product_id}/operation-exceptions", status_code=201)
    def create_operation_exception(product_id: str, data: S.ProductOperationExceptionCreate, actor=Depends(user), session=Depends(db, scope="function")):
        product = session.get(Product, product_id)
        if not product:
            raise HTTPException(404, "产品不存在")
        require(session, actor, product.manager_id, "admin")
        if data.source_document_id:
            document = get_document(session, actor, data.source_document_id)
            if document.manager_id != product.manager_id:
                raise HTTPException(422, "例外来源原件不属于当前牌照")
        timestamp = now()
        value = ProductOperationException(
            manager_id=product.manager_id, product_id=product.id,
            **data.model_dump(mode="json"), status="active", created_by=actor.id,
            created_at=timestamp, updated_at=timestamp, revision=1,
        )
        session.add(value)
        session.flush()
        affected = _generate_exception_items(session, value)
        audit(session, actor, product.manager_id, "product_operation.exception_created", value.id, {
            "product_id": product.id, "event_date": value.event_date,
            "business_type": value.business_type, "action": value.action,
            "affected_items": affected,
        })
        return {**_exception_result(value, include_source=True), "affected_items": affected}

    @app.post("/api/product-operation-exceptions/{exception_id}/cancel")
    def cancel_operation_exception(exception_id: str, data: S.ProductOperationExceptionCancel, actor=Depends(user), session=Depends(db, scope="function")):
        value = session.scalar(select(ProductOperationException).where(
            ProductOperationException.id == exception_id
        ).with_for_update())
        if not value:
            raise HTTPException(404, "临时例外不存在")
        require(session, actor, value.manager_id, "admin")
        if value.revision != data.revision or value.status != "active":
            raise HTTPException(409, "例外已变化，请刷新后重试")
        value.status, value.updated_at, value.revision = "cancelled", now(), value.revision + 1
        affected = 0
        if value.action == "open":
            for item in session.scalars(select(OperationWorkItem).where(
                OperationWorkItem.exception_id == value.id,
                OperationWorkItem.status.in_(["open", "waiting"]),
            )):
                item.status, item.updated_at, item.revision = "cancelled", now(), item.revision + 1
                affected += 1
        else:
            for item in session.scalars(select(OperationWorkItem).where(
                OperationWorkItem.product_id == value.product_id,
                OperationWorkItem.business_date == value.event_date,
                OperationWorkItem.status == "cancelled",
            )):
                if item.details.get("cancelled_by_exception_id") == value.id:
                    item.status, item.updated_at, item.revision = "open", now(), item.revision + 1
                    affected += 1
        audit(session, actor, value.manager_id, "product_operation.exception_cancelled", value.id, {
            "reason": data.reason, "affected_items": affected,
        })
        return {**_exception_result(value, include_source=True), "affected_items": affected}

    @app.post("/api/products/{product_id}/operation-rules/refresh")
    def refresh_operation_items(product_id: str, actor=Depends(user), session=Depends(db, scope="function")):
        product = session.get(Product, product_id)
        if not product:
            raise HTTPException(404, "产品不存在")
        require(session, actor, product.manager_id, "write")
        rules = list(session.scalars(select(ProductOperationRuleVersion).where(
            ProductOperationRuleVersion.product_id == product.id
        )))
        generated = sum(generate_rule_items(session, rule, include_opening=False) for rule in rules)
        audit(session, actor, product.manager_id, "product_operation.items_refreshed", product.id, {
            "generated_items": generated, "calendar_version": VERSION,
        })
        return {"generated_items": generated}

    @app.get("/api/managers/{manager_id}/operation-work-items")
    def list_operation_items(
        manager_id: str,
        month: str | None = None,
        business_date: date | None = None,
        include_completed: bool = False,
        limit: int = Query(default=200, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        permissions = rights(session, actor, manager_id)
        if not permissions["read"]:
            raise HTTPException(403, "没有该牌照的查看权限")
        statement = _work_item_query().where(*visible_work_items(manager_id, actor, permissions))
        if business_date:
            statement = statement.where(OperationWorkItem.business_date == business_date.isoformat())
        if month:
            try:
                start = date.fromisoformat(month + "-01")
            except ValueError:
                raise HTTPException(422, "月份格式应为 YYYY-MM") from None
            end = date(start.year + (start.month == 12), 1 if start.month == 12 else start.month + 1, 1)
            statement = statement.where(
                OperationWorkItem.business_date >= start.isoformat(),
                OperationWorkItem.business_date < end.isoformat(),
            )
        if not include_completed:
            statement = statement.where(OperationWorkItem.status.in_(["open", "waiting"]))
        records = session.execute(
            statement.order_by(OperationWorkItem.due_at, OperationWorkItem.id)
            .offset(offset).limit(limit)
        )
        return [_work_item_result(*record) for record in records]

    @app.put("/api/operation-work-items/{item_id}")
    def update_operation_item(item_id: str, data: S.OperationWorkItemUpdate, actor=Depends(user), session=Depends(db, scope="function")):
        item = session.scalar(select(OperationWorkItem).where(
            OperationWorkItem.id == item_id
        ).with_for_update())
        if not item:
            raise HTTPException(404, "日常事项不存在")
        require(session, actor, item.manager_id, "write")
        if item.product_id:
            require(session, actor, item.manager_id, "read", item.product_id)
        if item.revision != data.revision or item.status == "cancelled":
            raise HTTPException(409, "日常事项已变化，请刷新后重试")
        previous = item.status
        item.status, item.waiting_on = data.status, data.waiting_on
        item.completed_by = actor.id if data.status == "completed" else None
        item.completed_at = now() if data.status == "completed" else None
        item.updated_at, item.revision = now(), item.revision + 1
        audit(session, actor, item.manager_id, "operation_work_item.status_updated", item.id, {
            "from": previous, "to": data.status, "waiting_on": data.waiting_on,
            "reason": data.reason, "revision": item.revision,
        })
        session.flush()
        return _work_item_result(*session.execute(
            _work_item_query().where(OperationWorkItem.id == item.id)
        ).one())

    @app.get("/api/managers/{manager_id}/operations-workbench")
    def operations_workbench(
        manager_id: str,
        limit_per_group: int = Query(default=20, ge=1, le=100),
        group: str | None = Query(None, pattern="^(today|next_7_days|waiting_external|missing_materials|overdue|pending_mail)$"),
        offset: int = Query(default=0, ge=0),
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        permissions = rights(session, actor, manager_id)
        if not permissions["read"]:
            raise HTTPException(403, "没有该牌照的查看权限")
        today = local_today()
        end = today + timedelta(days=7)
        groups = {key: [] for key in (
            "today", "next_7_days", "waiting_external", "missing_materials",
            "overdue", "pending_mail", "batchable",
        )}
        counts = {key: 0 for key in groups}
        work_base = visible_work_items(manager_id, actor, permissions)
        work_conditions = {
            "waiting_external": [OperationWorkItem.status == "waiting"],
            "overdue": [
                OperationWorkItem.status == "open",
                OperationWorkItem.business_date < today.isoformat(),
            ],
            "today": [
                OperationWorkItem.status == "open",
                OperationWorkItem.business_date == today.isoformat(),
            ],
            "next_7_days": [
                OperationWorkItem.status == "open",
                OperationWorkItem.business_date > today.isoformat(),
                OperationWorkItem.business_date <= end.isoformat(),
            ],
        }
        for key, conditions in work_conditions.items():
            if group and key != group:
                continue
            filters = [*work_base, *conditions]
            counts[key] = session.scalar(
                select(func.count()).select_from(OperationWorkItem).where(*filters)
            ) or 0
            if counts[key] <= offset:
                continue
            records = session.execute(
                _work_item_query().where(*filters)
                .order_by(OperationWorkItem.business_date, OperationWorkItem.due_at, OperationWorkItem.id)
                .offset(offset).limit(limit_per_group)
            )
            groups[key] = [
                {"source": "work_item", **_work_item_result(*record)} for record in records
            ]

        if permissions["archive"] and group in (None, "pending_mail"):
            mail_filters = [
                MailItem.manager_id == manager_id,
                MailItem.status != "completed",
                MailAction.status == "open",
            ]
            mail_count = select(func.count()).select_from(MailAction).join(
                MailItem, MailItem.id == MailAction.mail_item_id
            ).where(*mail_filters)
            mail_query = select(MailAction, MailItem.title).join(
                MailItem, MailItem.id == MailAction.mail_item_id
            ).where(*mail_filters)
            if not permissions["investor_read"]:
                visible_mail = or_(
                    MailItem.category.is_(None),
                    MailItem.category.notin_(["investor_redemption", "virtual_nav"]),
                )
                mail_count = mail_count.where(visible_mail)
                mail_query = mail_query.where(visible_mail)
            counts["pending_mail"] = session.scalar(mail_count) or 0
            pending_actions = session.execute(
                mail_query.order_by(MailAction.created_at, MailAction.id)
                .offset(offset).limit(limit_per_group)
            )
            for action, title in pending_actions:
                groups["pending_mail"].append({
                    "id": action.id, "source": "mail", "target_type": "mail",
                    "target_id": action.mail_item_id, "title": action.suggested_action or title,
                    "subtitle": title, "status": action.status,
                })
            visible_pending_count = counts["pending_mail"]
            if visible_pending_count >= 2:
                groups["batchable"].append({
                    "id": "mail-followups", "source": "batch", "target_type": "mail",
                    "target_id": None, "title": f"{visible_pending_count} 封邮件可批量归档",
                    "subtitle": "进入邮件中心处理跟进事项",
                })

                counts["batchable"] = 1

        if permissions["archive"] and permissions["investor_read"] and group in (None, "missing_materials"):
            batch = AccountOpeningBatch
            child = AccountOpeningBatchItem
            missing = (select(child.batch_id, func.count().label("missing_count"))
                       .where(child.manager_id == manager_id, child.quality_status.in_(["missing", "expired"]))
                       .group_by(child.batch_id).subquery())
            batches = (select(batch.id, batch.status, Product.name, missing.c.missing_count)
                       .join(missing, missing.c.batch_id == batch.id)
                       .join(Product, Product.id == batch.product_id)
                       .where(batch.manager_id == manager_id,
                              batch.status.in_(["draft", "supplement_required"])))
            if not permissions["all_products"]:
                batches = batches.where(batch.product_id.in_(
                    select(ProductGrant.product_id).where(ProductGrant.user_id == actor.id)))
            counts["missing_materials"] = session.scalar(
                select(func.count()).select_from(batches.subquery())
            ) or 0
            if counts["missing_materials"] > offset:
                for batch_id, status, name, missing_count in session.execute(
                    batches.order_by(batch.updated_at, batch.id).offset(offset).limit(limit_per_group)
                ):
                    groups["missing_materials"].append({
                        "id": batch_id, "source": "opening_batch", "target_type": "opening_batch",
                        "target_id": batch_id, "title": f"{name}缺少 {missing_count} 项资料",
                        "subtitle": "包含缺失或过期资料", "status": status,
                    })
        truncated = {key: counts[key] > offset + len(groups[key]) for key in groups}
        return {
            "as_of": today.isoformat(),
            "limit_per_group": limit_per_group,
            "counts": counts,
            "truncated": truncated,
            "groups": groups,
        }


def refresh_reminder_items(factory):
    """Extend the reminder horizon without requiring a refresh button."""
    with factory.begin() as session:
        rules = list(session.scalars(select(ProductOperationRuleVersion).where(
            ProductOperationRuleVersion.status == "active").with_for_update()))
        return sum(generate_rule_items(session, rule, start=local_today(), include_opening=False) for rule in rules)
