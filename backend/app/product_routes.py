from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from fastapi import Depends, File, Form, HTTPException, UploadFile
from sqlalchemy import select, update

from . import schemas as S
from .db import now
from .models import (
    Manager,
    Product,
    ProductFiling,
    ReceiptExpectation,
    ReceiptPolicy,
    ShareClass,
    ValidationRule,
)
from .overview import get_nav_progress
from .products import product_rows
from .security import audit, require, rights
from .services import change_product_lifecycle
from .trading_calendar import (
    CLOSURES,
    CalendarUnavailable,
    SOURCES,
    VERSION,
    is_trading_day,
    previous_trading_day,
)


def build_product(session, manager_id, data):
    from .models import ProductCodeAlias
    from .valuations import lock_manager
    lock_manager(session, manager_id)
    if session.get(ProductCodeAlias, (manager_id, data.code)):
        raise HTTPException(409, '此代码已确认为已有产品的份额代码，请关联已有产品')
    if data.shares and all(name.endswith('类') for name in data.shares) and session.scalar(
            select(Product.id).where(Product.manager_id == manager_id, Product.name == data.name,
                                     Product.lifecycle_status != 'archived')):
        raise HTTPException(409, '同名产品已建档，请将分类份额关联已有产品，不要另建产品')
    product = Product(manager_id=manager_id, **data.model_dump(exclude={"shares"}))
    session.add(product)
    session.flush()
    for name in data.shares:
        session.add(
            ShareClass(manager_id=manager_id, product_id=product.id, name=name)
        )
    return product


def register_product_routes(
    app,
    db,
    user,
    settings,
    serialize,
    product_query,
    manager_permission,
    get_product,
    local_now,
    get_document,
):
    row = serialize

    @app.get("/api/managers/{manager_id}/products")
    def products(
        manager_id: str,
        include_hidden: bool = False,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        query = product_query(session, actor, manager_id)
        if not include_hidden:
            query = query.where(
                Product.lifecycle_status.notin_(["liquidated", "archived"])
            )
        return product_rows(session, query.order_by(Product.created_at.desc()))

    @app.post("/api/managers/{manager_id}/products", status_code=201)
    def create_product(
        manager_id: str,
        data: S.ProductCreate,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        require(session, actor, manager_id, "write")
        p = build_product(session, manager_id, data)
        from .product_candidates import requeue_product_sources
        requeue_product_sources(session, actor, p, get_document)
        audit(session, actor, manager_id, "product.created", p.id, data.model_dump())
        return row(p)

    @app.get("/api/managers/{manager_id}/product-filings")
    def product_filings(
        manager_id: str, actor=Depends(user), session=Depends(db, scope="function")
    ):
        require(session, actor, manager_id, "member")
        return [
            row(filing)
            for filing in session.scalars(
                select(ProductFiling)
                .where(ProductFiling.manager_id == manager_id)
                .order_by(ProductFiling.created_at.desc())
            )
        ]

    @app.post("/api/managers/{manager_id}/product-filings", status_code=201)
    def create_product_filing(
        manager_id: str,
        data: S.ProductCreate,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        require(session, actor, manager_id, "write")
        filing = ProductFiling(
            manager_id=manager_id,
            created_by=actor.id,
            **data.model_dump(),
        )
        session.add(filing)
        session.flush()
        audit(
            session,
            actor,
            manager_id,
            "product_filing.created",
            filing.id,
            data.model_dump(),
        )
        return row(filing)

    @app.post("/api/product-filings/{filing_id}/complete")
    def complete_product_filing(
        filing_id: str, actor=Depends(user), session=Depends(db, scope="function")
    ):
        filing = session.scalar(
            select(ProductFiling).where(ProductFiling.id == filing_id).with_for_update()
        )
        if not filing:
            raise HTTPException(404, "备案记录不存在")
        require(session, actor, filing.manager_id, "write")
        if filing.status != "in_progress":
            raise HTTPException(409, "备案记录已经结束")
        data = S.ProductCreate(
            code=filing.code,
            name=filing.name,
            currency=filing.currency,
            strategy=filing.strategy,
            shares=filing.shares,
        )
        product = build_product(session, filing.manager_id, data)
        from .product_candidates import requeue_product_sources
        requeue_product_sources(session, actor, product, get_document)
        filing.status = "completed"
        filing.product_id = product.id
        filing.completed_at = now()
        audit(
            session,
            actor,
            filing.manager_id,
            "product_filing.completed",
            filing.id,
            {"product_id": product.id},
        )
        return {"ok": True, "product_id": product.id}

    @app.get("/api/managers/{manager_id}/product-settings")
    def product_settings(
        manager_id: str, actor=Depends(user), session=Depends(db, scope="function")
    ):
        require(session, actor, manager_id, "admin")
        return product_rows(
            session,
            select(Product).where(Product.manager_id == manager_id),
            include_latest=False,
        )

    @app.get("/api/managers/{manager_id}/rules")
    def rules(
        manager_id: str, actor=Depends(user), session=Depends(db, scope="function")
    ):
        manager_permission(session, actor, manager_id)
        rule = session.get(ValidationRule, manager_id)
        return row(rule) if rule else {"manager_id": manager_id, "max_nav_change": None}

    @app.put("/api/managers/{manager_id}/rules")
    def update_rules(
        manager_id: str,
        data: S.RuleInput,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        require(session, actor, manager_id, "admin")
        value = None
        if data.max_nav_change is not None:
            try:
                value = Decimal(data.max_nav_change)
                if (
                    not value.is_finite()
                    or value <= 0
                    or value > 10
                    or value != value.quantize(Decimal("0.000001"))
                ):
                    raise ValueError()
            except (ValueError, InvalidOperation):
                raise HTTPException(
                    422, "阈值须为 (0, 10] 内最多六位小数的比率，如 0.05 表示 5%"
                )
        session.scalar(
            select(Manager).where(Manager.id == manager_id).with_for_update()
        )
        rule = session.get(ValidationRule, manager_id)
        before = row(rule)
        if not rule:
            rule = ValidationRule(manager_id=manager_id)
            session.add(rule)
        rule.max_nav_change, rule.updated_at = value, now()
        audit(
            session,
            actor,
            manager_id,
            "rules.updated",
            manager_id,
            {
                "before": before,
                "max_nav_change": str(value) if value is not None else None,
            },
        )
        return {"ok": True}

    @app.get("/api/managers/{manager_id}/receipt-policy")
    def receipt_policy(manager_id: str, actor=Depends(user), session=Depends(db, scope="function")):
        manager_permission(session, actor, manager_id)
        policy = session.get(ReceiptPolicy, manager_id)
        today = local_now().date()
        error, suggested = None, None
        try:
            suggested = previous_trading_day(today).isoformat()
            is_trading_day(today)
        except CalendarUnavailable as exc:
            error = str(exc)
        value = row(policy) if policy else {
            "enabled": False, "start_date": today.isoformat(), "followup_time": "09:00",
            "last_checked_at": None, "error": None,
        }
        last_year = max(CLOSURES)
        warning = None
        if not error and today + timedelta(days=45) > date(last_year, 12, 31):
            warning = (f"交易日历仅覆盖至 {last_year} 年末，请尽快更新。"
                       "未覆盖日期的净值应收和跨年跟进需人工核对。")
        return {**value, "calendar": VERSION, "calendar_sources": SOURCES,
                "calendar_warning": warning, "calendar_error": error, "suggested_valuation_date": suggested}

    @app.put("/api/managers/{manager_id}/receipt-policy")
    def save_receipt_policy(manager_id: str, data: S.ReceiptPolicyInput,
                            actor=Depends(user), session=Depends(db, scope="function")):
        require(session, actor, manager_id, "admin")
        # Manager lock serializes first-time policy creation too.
        session.scalar(select(Manager).where(Manager.id == manager_id).with_for_update())
        policy = session.get(ReceiptPolicy, manager_id)
        today = local_now().date()
        if data.enabled:
            is_trading_day(data.start_date)
            previous_trading_day(data.start_date)
            is_trading_day(today)
        if not policy and data.start_date < today:
            raise HTTPException(422, "首次启用从今天或未来开始，不自动追补启用前的缺件")
        if policy and data.start_date.isoformat() != policy.start_date:
            raise HTTPException(422, "启用起始日已留痕，不可修改；停用或启用开关控制后续检查")
        before = row(policy)
        if not policy:
            policy = ReceiptPolicy(manager_id=manager_id, start_date=data.start_date.isoformat())
            session.add(policy)
        if data.enabled and before and not before["enabled"]:
            # A deliberate pause is not an outage: don't invent obligations during the pause.
            policy.last_scheduled_date = max(today.isoformat(), policy.start_date)
        policy.enabled, policy.followup_time = data.enabled, data.followup_time
        policy.error, policy.last_checked_at = None, None
        session.flush()
        audit(session, actor, manager_id, "receipt.policy_updated", manager_id,
              {"before": before, "after": row(policy), "calendar": VERSION})
        return row(policy)

    @app.get("/api/managers/{manager_id}/summary")
    def summary(
        manager_id: str,
        valuation_date: date,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        pids = list(
            session.scalars(
                product_query(session, actor, manager_id)
                .where(Product.lifecycle_status.notin_(["liquidated", "archived"]))
                .with_only_columns(Product.id)
            )
        )
        return get_nav_progress(
            session, manager_id, valuation_date, pids, rights(session, actor, manager_id)
        )

    @app.put("/api/products/{product_id}/schedule")
    def schedule(
        product_id: str,
        data: S.Schedule,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        p = session.get(Product, product_id)
        if not p:
            raise HTTPException(404, "产品不存在")
        require(session, actor, p.manager_id, "admin")
        if p.lifecycle_status in {"liquidated", "archived"}:
            raise HTTPException(422, "已清算或已归档产品不能修改应收配置")
        if data.frequency == "daily":
            data.cutoff = "15:00"
        before = {key: getattr(p, key) for key in data.model_fields_set}
        for key, value in data.model_dump().items():
            setattr(p, key, value)
        if not p.expected or p.frequency == "off":
            from .receipts import reconcile
            for expectation in session.scalars(select(ReceiptExpectation).where(
                ReceiptExpectation.product_id == p.id, ReceiptExpectation.cancelled.is_(False),
            )):
                reconcile(session, expectation, local_now())
        audit(
            session,
            actor,
            p.manager_id,
            "product.schedule_updated",
            p.id,
            {"before": before, "after": data.model_dump()},
        )
        return row(p)

    @app.put("/api/products/{product_id}/information")
    def update_information(
        product_id: str,
        data: S.ProductInformation,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        product = session.get(Product, product_id)
        if not product:
            raise HTTPException(404, "产品不存在")
        require(session, actor, product.manager_id, "admin")
        values = data.model_dump(mode="json", exclude={"revision", "reason"})
        before = {key: getattr(product, key) for key in values}
        changed = session.execute(
            update(Product).where(Product.id == product.id,
                                  Product.operations_revision == data.revision)
            .values(**values, operations_revision=data.revision + 1)
            .execution_options(synchronize_session=False)
        )
        if changed.rowcount != 1:
            raise HTTPException(409, "产品信息已被更新，请刷新后重新修改")
        session.refresh(product)
        audit(session, actor, product.manager_id, "product.information_updated",
              product.id, {"before": before, "after": values, "reason": data.reason})
        return row(product)

    @app.put("/api/products/{product_id}/operations")
    def update_operations(
        product_id: str,
        data: S.ProductOperations,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        product = session.get(Product, product_id)
        if not product:
            raise HTTPException(404, "产品不存在")
        require(session, actor, product.manager_id, "admin")
        values = data.model_dump(mode="json", exclude={"revision", "reason"})
        # Custody-only edits must not clear retired scheduling fields.
        schedule_fields = {"next_open_date", "opening_kind", "materials_due_at", "opening_note"}
        if not schedule_fields.intersection(data.model_fields_set):
            for field in schedule_fields:
                values.pop(field, None)
        if data.materials_due_at:
            values["materials_due_at"] = data.materials_due_at.isoformat(timespec="minutes")
        before = {key: getattr(product, key) for key in values}
        changed = session.execute(
            update(Product).where(Product.id == product.id,
                                  Product.operations_revision == data.revision)
            .values(**values, operations_revision=data.revision + 1)
            .execution_options(synchronize_session=False)
        )
        if changed.rowcount != 1:
            raise HTTPException(409, "产品信息已被更新，请刷新后重新修改")
        session.refresh(product)
        audit(session, actor, product.manager_id, "product.operations_updated",
              product.id, {"before": before, "after": values, "reason": data.reason})
        return row(product)

    @app.post("/api/products/{product_id}/lifecycle")
    async def update_lifecycle(
        product_id: str,
        status: str = Form(...),
        effective_date: date | None = Form(None),
        reason: str = Form(...),
        material: UploadFile | None = File(None),
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        product = session.scalar(
            select(Product).where(Product.id == product_id).with_for_update()
        )
        if not product:
            raise HTTPException(404, "产品不存在")
        require(session, actor, product.manager_id, "admin")
        content = None
        filename = None
        if material:
            content = await material.read(settings.max_upload + 1)
            filename = material.filename
            await material.close()
        material_doc = change_product_lifecycle(
            session,
            settings,
            product,
            actor,
            status,
            effective_date,
            reason,
            filename,
            content,
        )
        return {
            **row(product),
            "material_document_id": material_doc.id if material_doc else None,
        }

    @app.post("/api/products/{product_id}/shares", status_code=201)
    def create_share(
        product_id: str,
        data: S.ShareCreate,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        p = get_product(session, actor, product_id, "write")
        if p.lifecycle_status in {"liquidated", "archived"}:
            raise HTTPException(422, "已清算或已归档产品不能新增份额")
        s = ShareClass(manager_id=p.manager_id, product_id=p.id, name=data.name)
        session.add(s)
        session.flush()
        from .product_candidates import requeue_product_sources
        requeue_product_sources(session, actor, p, get_document)
        audit(
            session,
            actor,
            p.manager_id,
            "share.created",
            s.id,
            {"product_id": p.id, "name": s.name},
        )
        return row(s)
