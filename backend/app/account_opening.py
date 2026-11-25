"""Phase-five custodian checklists, matching and immutable opening packages."""

import csv
import hashlib
import io
import os
import re
import tempfile
import zipfile
from datetime import date, timedelta
from pathlib import Path, PurePosixPath
from urllib.parse import quote

from fastapi import Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy import func, select

from . import schemas as S
from .db import now, uid
from .material_bulk import _csv_safe
from .material_versions import effective_status
from .models import (
    AccountOpeningBatch,
    AccountOpeningBatchItem,
    AccountOpeningPackage,
    AccountOpeningTemplate,
    AccountOpeningTemplateItem,
    CustodianFeedback,
    CustodianInstitution,
    Document,
    DocumentMaterial,
    Investor,
    InvestorBankAccount,
    LogicalMaterial,
    MaterialScope,
    MaterialVersion,
    MaterialVersionState,
    Product,
)
from .security import audit, require, rights
from .storage import open_verified, read_verified


PLACEHOLDERS = {"product_code", "product_name", "material_name", "version_no", "item_key"}


def _as_date(value):
    return value.isoformat() if hasattr(value, "isoformat") else value


def _institution_result(value):
    return {column.name: getattr(value, column.name) for column in value.__table__.columns}


def _validate_path_template(value, *, directory=False):
    if not value and directory:
        return
    if value.startswith(("/", "\\")) or ".." in PurePosixPath(value.replace("\\", "/")).parts:
        raise HTTPException(422, "目录或文件名不能使用绝对路径或上级目录")
    fields = set(re.findall(r"\{([^{}]+)\}", value))
    if fields - PLACEHOLDERS or re.search(r"[\x00-\x1f]", value):
        raise HTTPException(422, "命名模板含不支持的占位符或控制字符")
    try:
        value.format(**{key: "示例" for key in PLACEHOLDERS})
    except (KeyError, ValueError):
        raise HTTPException(422, "命名模板格式无效") from None


def _validate_template_items(items):
    for item in items:
        _validate_path_template(item.output_filename)
        _validate_path_template(item.directory_path, directory=True)


def _template_result(session, template):
    items = list(session.scalars(select(AccountOpeningTemplateItem).where(
        AccountOpeningTemplateItem.template_id == template.id
    ).order_by(AccountOpeningTemplateItem.sort_order, AccountOpeningTemplateItem.item_key)))
    return {
        **_institution_result(template),
        "items": [_institution_result(item) for item in items],
    }


def _batch_access(session, actor, batch, action="read"):
    require(session, actor, batch.manager_id, action, batch.product_id)
    permissions = rights(session, actor, batch.manager_id)
    if (batch.investor_id or batch.account_id) and not permissions[
        "investor_write" if action == "write" else "investor_read"
    ]:
        raise HTTPException(403, "开户批次含投资者或账户信息，需要相应权限")
    return permissions


def _scope_id(batch, scope_type):
    return {
        "manager": batch.manager_id,
        "product": batch.product_id,
        "investor": batch.investor_id,
        "account": batch.account_id,
    }[scope_type]


def _quality(document, state, item):
    status = effective_status(state)
    extension = Path(document.filename).suffix.lower()
    allowed = item.allowed_extensions or []
    if status in {"expired", "disabled"}:
        return "expired"
    if allowed and extension not in allowed:
        return "missing"
    if state.valid_until:
        minimum = date.today() + timedelta(days=item.minimum_valid_days)
        if state.valid_until < minimum.isoformat():
            return "expired"
    if status == "pending_verification":
        return "needs_confirmation"
    return "ready" if status == "valid" else "missing"


def _candidates(session, batch, item):
    scope_id = _scope_id(batch, item.scope_type)
    if not scope_id:
        return []
    statement = (
        select(MaterialVersion, LogicalMaterial, Document, MaterialVersionState)
        .join(LogicalMaterial, LogicalMaterial.id == MaterialVersion.logical_material_id)
        .join(Document, Document.id == MaterialVersion.document_id)
        .join(MaterialVersionState, MaterialVersionState.version_id == MaterialVersion.id)
        .join(MaterialScope, MaterialScope.logical_material_id == LogicalMaterial.id)
        .outerjoin(DocumentMaterial, DocumentMaterial.document_id == Document.id)
        .where(
            MaterialVersion.manager_id == batch.manager_id,
            MaterialScope.scope_type == item.scope_type,
            MaterialScope.scope_id == scope_id,
        )
    )
    if item.material_type:
        statement = statement.where(LogicalMaterial.material_type == item.material_type)
    if item.material_category:
        statement = statement.where(DocumentMaterial.category == item.material_category)
    rows = list(session.execute(statement.order_by(
        MaterialVersion.version_no.desc(), MaterialVersion.created_at.desc()
    )))
    rank = {"ready": 0, "needs_confirmation": 1, "expired": 2, "missing": 3}
    return sorted(
        [(rank[_quality(document, state, item)], version.version_no, version, logical, document, state)
         for version, logical, document, state in rows],
        key=lambda value: (value[0], -value[1]),
    )


def _snapshot(item):
    return {
        "item_key": item.item_key,
        "label": item.label,
        "required": item.required,
        "material_category": item.material_category,
        "material_type": item.material_type,
        "scope_type": item.scope_type,
        "minimum_valid_days": item.minimum_valid_days,
        "allowed_extensions": item.allowed_extensions,
        "copies": item.copies,
        "output_filename": item.output_filename,
        "directory_path": item.directory_path,
        "sort_order": item.sort_order,
        "notes": item.notes,
    }


def _item_like(snapshot):
    return type("FrozenItem", (), snapshot)


def _item_result(session, value):
    version = session.get(MaterialVersion, value.selected_version_id or value.suggested_version_id) if (
        value.selected_version_id or value.suggested_version_id
    ) else None
    document = session.get(Document, version.document_id) if version else None
    state = session.get(MaterialVersionState, version.id) if version else None
    logical = session.get(LogicalMaterial, version.logical_material_id) if version else None
    return {
        **_institution_result(value),
        "label": value.item_snapshot["label"],
        "required": value.item_snapshot["required"],
        "scope_type": value.item_snapshot["scope_type"],
        "material_type": value.item_snapshot.get("material_type"),
        "version": ({
            "id": version.id,
            "version_no": version.version_no,
            "document_id": document.id,
            "filename": document.filename,
            "canonical_name": logical.canonical_name,
            "verification_status": effective_status(state),
            "valid_until": state.valid_until,
            "sha256": document.sha256,
        } if version else None),
    }


def _batch_result(session, batch):
    items = list(session.scalars(select(AccountOpeningBatchItem).where(
        AccountOpeningBatchItem.batch_id == batch.id
    ).order_by(AccountOpeningBatchItem.id)))
    items.sort(key=lambda item: (item.item_snapshot.get("sort_order", 0), item.item_snapshot.get("item_key", "")))
    packages = list(session.scalars(select(AccountOpeningPackage).where(
        AccountOpeningPackage.batch_id == batch.id
    ).order_by(AccountOpeningPackage.round_no)))
    feedback = list(session.scalars(select(CustodianFeedback).where(
        CustodianFeedback.batch_id == batch.id
    ).order_by(CustodianFeedback.round_no, CustodianFeedback.created_at)))
    product = session.get(Product, batch.product_id)
    custodian = session.get(CustodianInstitution, batch.custodian_id)
    return {
        **_institution_result(batch),
        "product": {"id": product.id, "code": product.code, "name": product.name},
        "custodian": {"id": custodian.id, "code": custodian.code, "name": custodian.name},
        "items": [_item_result(session, item) for item in items],
        "groups": {
            status: [item.id for item in items if item.quality_status == status]
            for status in ("ready", "needs_confirmation", "missing", "expired")
        },
        "packages": [{
            **_institution_result(package),
            "storage_key": None,
            "download_url": f"/account-opening/packages/{package.id}/download",
        } for package in packages],
        "feedback": [_institution_result(value) for value in feedback],
    }


def _specific_version_quality(session, batch, batch_item, version_id, get_document, actor):
    version = session.get(MaterialVersion, version_id)
    if not version or version.manager_id != batch.manager_id:
        raise HTTPException(404, "资料版本不存在")
    get_document(session, actor, version.document_id)
    item = _item_like(batch_item.item_snapshot)
    logical_scope = session.scalar(select(MaterialScope.id).where(
        MaterialScope.logical_material_id == version.logical_material_id,
        MaterialScope.scope_type == item.scope_type,
        MaterialScope.scope_id == _scope_id(batch, item.scope_type),
    ))
    logical = session.get(LogicalMaterial, version.logical_material_id)
    material = session.get(DocumentMaterial, version.document_id)
    if (not logical_scope
            or item.material_type and logical.material_type != item.material_type
            or item.material_category and (not material or material.category != item.material_category)):
        raise HTTPException(422, "资料版本不符合该清单项的类型或适用范围")
    document = session.get(Document, version.document_id)
    state = session.get(MaterialVersionState, version.id)
    return version, _quality(document, state, item)


def _safe_component(value, maximum=180):
    cleaned = re.sub(r"[\\/\x00-\x1f:*?\"<>|]", "_", value).strip(" .")
    return cleaned[:maximum] or "未命名"


def _render_path(snapshot, product, logical, version, document, copy_no):
    values = {
        "product_code": _safe_component(product.code),
        "product_name": _safe_component(product.name),
        "material_name": _safe_component(logical.canonical_name),
        "version_no": str(version.version_no),
        "item_key": _safe_component(snapshot["item_key"]),
    }
    directories = [
        _safe_component(part, 100)
        for part in PurePosixPath(snapshot["directory_path"].format(**values).replace("\\", "/")).parts
        if part not in {"", "."}
    ]
    filename = _safe_component(snapshot["output_filename"].format(**values))
    original_extension = Path(document.filename).suffix.lower()
    if not Path(filename).suffix and original_extension:
        filename += original_extension
    if copy_no > 1:
        stem, suffix = os.path.splitext(filename)
        filename = f"{stem}-副本{copy_no}{suffix}"
    return "/".join([*directories, filename])


def _allocate_path(path, used):
    candidate = path
    directory, filename = os.path.split(path)
    stem, suffix = os.path.splitext(filename)
    index = 2
    while candidate.casefold() in used or candidate.casefold() == "文件清单.csv".casefold():
        candidate = "/".join(filter(None, (directory, f"{stem} ({index}){suffix}")))
        index += 1
    used.add(candidate.casefold())
    return candidate


def register_account_opening_routes(app, db, user, settings, get_document):
    @app.get("/api/managers/{manager_id}/custodians")
    def list_custodians(manager_id: str, actor=Depends(user), session=Depends(db, scope="function")):
        require(session, actor, manager_id, "archive")
        return [_institution_result(value) for value in session.scalars(
            select(CustodianInstitution).where(CustodianInstitution.manager_id == manager_id)
            .order_by(CustodianInstitution.active.desc(), CustodianInstitution.name)
        )]

    @app.post("/api/managers/{manager_id}/custodians", status_code=201)
    def create_custodian(manager_id: str, data: S.CustodianSave, actor=Depends(user), session=Depends(db, scope="function")):
        require(session, actor, manager_id, "write")
        if data.revision:
            raise HTTPException(422, "新建机构的版本号必须为 0")
        timestamp = now()
        value = CustodianInstitution(
            manager_id=manager_id, **data.model_dump(exclude={"revision"}),
            created_by=actor.id, updated_by=actor.id, created_at=timestamp, updated_at=timestamp,
        )
        session.add(value)
        session.flush()
        audit(session, actor, manager_id, "custodian.created", value.id, {"code": value.code})
        return _institution_result(value)

    @app.put("/api/managers/{manager_id}/custodians/{custodian_id}")
    def update_custodian(manager_id: str, custodian_id: str, data: S.CustodianSave, actor=Depends(user), session=Depends(db, scope="function")):
        require(session, actor, manager_id, "write")
        value = session.scalar(select(CustodianInstitution).where(
            CustodianInstitution.id == custodian_id, CustodianInstitution.manager_id == manager_id
        ).with_for_update())
        if not value:
            raise HTTPException(404, "托管机构不存在")
        if value.revision != data.revision:
            raise HTTPException(409, "托管机构已被他人更新，请刷新后重试")
        for key, item in data.model_dump(exclude={"revision"}).items():
            setattr(value, key, item)
        value.updated_by, value.updated_at, value.revision = actor.id, now(), value.revision + 1
        audit(session, actor, manager_id, "custodian.updated", value.id, {"revision": value.revision})
        return _institution_result(value)

    @app.get("/api/managers/{manager_id}/account-opening/templates")
    def list_templates(manager_id: str, custodian_id: str | None = None, actor=Depends(user), session=Depends(db, scope="function")):
        require(session, actor, manager_id, "archive")
        statement = select(AccountOpeningTemplate).where(AccountOpeningTemplate.manager_id == manager_id)
        if custodian_id:
            statement = statement.where(AccountOpeningTemplate.custodian_id == custodian_id)
        return [_template_result(session, value) for value in session.scalars(
            statement.order_by(AccountOpeningTemplate.created_at.desc())
        )]

    @app.post("/api/managers/{manager_id}/account-opening/templates", status_code=201)
    def create_template(manager_id: str, data: S.AccountOpeningTemplateCreate, actor=Depends(user), session=Depends(db, scope="function")):
        require(session, actor, manager_id, "write")
        _validate_template_items(data.items)
        custodian = session.scalar(select(CustodianInstitution).where(
            CustodianInstitution.id == data.custodian_id,
            CustodianInstitution.manager_id == manager_id,
        ).with_for_update())
        if not custodian or not custodian.active:
            raise HTTPException(422, "托管机构不存在或已停用")
        previous = session.scalar(select(AccountOpeningTemplate).where(
            AccountOpeningTemplate.custodian_id == custodian.id,
            AccountOpeningTemplate.account_type == data.account_type,
            AccountOpeningTemplate.status == "active",
        ).order_by(AccountOpeningTemplate.version_no.desc()).with_for_update())
        version_no = (previous.version_no if previous else 0) + 1
        if previous:
            previous.status = "retired"
        template = AccountOpeningTemplate(
            manager_id=manager_id, custodian_id=custodian.id,
            account_type=data.account_type, name=data.name, version_no=version_no,
            status="active", effective_from=_as_date(data.effective_from),
            created_by=actor.id,
        )
        session.add(template)
        session.flush()
        for item in data.items:
            session.add(AccountOpeningTemplateItem(
                manager_id=manager_id, template_id=template.id, **item.model_dump()
            ))
        session.flush()
        audit(session, actor, manager_id, "account_opening.template_version_created", template.id, {
            "custodian_id": custodian.id, "account_type": template.account_type,
            "version_no": version_no, "item_count": len(data.items),
        })
        return _template_result(session, template)

    @app.get("/api/managers/{manager_id}/account-opening/batches")
    def list_batches(manager_id: str, actor=Depends(user), session=Depends(db, scope="function")):
        require(session, actor, manager_id, "archive")
        result = []
        for batch in session.scalars(select(AccountOpeningBatch).where(
            AccountOpeningBatch.manager_id == manager_id
        ).order_by(AccountOpeningBatch.created_at.desc())):
            try:
                _batch_access(session, actor, batch)
            except HTTPException:
                continue
            result.append(_batch_result(session, batch))
        return result

    @app.post("/api/managers/{manager_id}/account-opening/batches", status_code=201)
    def create_batch(manager_id: str, data: S.AccountOpeningBatchCreate, actor=Depends(user), session=Depends(db, scope="function")):
        require(session, actor, manager_id, "write", data.product_id)
        if data.investor_id or data.account_id:
            require(session, actor, manager_id, "investor_write")
        product = session.scalar(select(Product).where(Product.id == data.product_id, Product.manager_id == manager_id))
        custodian = session.scalar(select(CustodianInstitution).where(
            CustodianInstitution.id == data.custodian_id, CustodianInstitution.manager_id == manager_id,
            CustodianInstitution.active.is_(True),
        ))
        if not product or not custodian:
            raise HTTPException(422, "产品或托管机构不存在")
        investor = session.get(Investor, data.investor_id) if data.investor_id else None
        account = session.get(InvestorBankAccount, data.account_id) if data.account_id else None
        if (data.investor_id and (not investor or investor.manager_id != manager_id)
                or data.account_id and (not account or account.manager_id != manager_id)):
            raise HTTPException(422, "投资者或账户不存在")
        if account and (not investor or account.investor_id != investor.id):
            raise HTTPException(422, "账户必须属于所选投资者")
        template = session.scalar(select(AccountOpeningTemplate).where(
            AccountOpeningTemplate.manager_id == manager_id,
            AccountOpeningTemplate.custodian_id == custodian.id,
            AccountOpeningTemplate.account_type == data.account_type,
            AccountOpeningTemplate.status == "active",
            AccountOpeningTemplate.effective_from <= date.today().isoformat(),
        ).order_by(AccountOpeningTemplate.version_no.desc()))
        if not template:
            raise HTTPException(422, "该托管机构和账户类型没有已生效模板")
        template_items = list(session.scalars(select(AccountOpeningTemplateItem).where(
            AccountOpeningTemplateItem.template_id == template.id
        ).order_by(AccountOpeningTemplateItem.sort_order, AccountOpeningTemplateItem.item_key)))
        timestamp = now()
        batch = AccountOpeningBatch(
            manager_id=manager_id, product_id=product.id, custodian_id=custodian.id,
            template_id=template.id, investor_id=data.investor_id, account_id=data.account_id,
            account_type=data.account_type, status="draft", created_by=actor.id,
            updated_by=actor.id, created_at=timestamp, updated_at=timestamp, revision=1,
        )
        session.add(batch)
        session.flush()
        for item in template_items:
            candidates = _candidates(session, batch, item)
            version = candidates[0][2] if candidates else None
            quality = {0: "ready", 1: "needs_confirmation", 2: "expired", 3: "missing"}[
                candidates[0][0]
            ] if candidates else "missing"
            session.add(AccountOpeningBatchItem(
                manager_id=manager_id, batch_id=batch.id, template_item_id=item.id,
                item_snapshot=_snapshot(item), suggested_version_id=version.id if version else None,
                quality_status=quality,
                decision_status="expired" if quality == "expired" else "missing" if quality == "missing" else "suggested",
            ))
        session.flush()
        audit(session, actor, manager_id, "account_opening.batch_created", batch.id, {
            "template_id": template.id, "template_version": template.version_no,
            "product_id": product.id, "investor_id": data.investor_id, "account_id": data.account_id,
        })
        return _batch_result(session, batch)

    @app.get("/api/account-opening/batches/{batch_id}")
    def get_batch(batch_id: str, actor=Depends(user), session=Depends(db, scope="function")):
        batch = session.get(AccountOpeningBatch, batch_id)
        if not batch:
            raise HTTPException(404, "开户批次不存在")
        _batch_access(session, actor, batch)
        return _batch_result(session, batch)

    @app.post("/api/account-opening/batches/{batch_id}/accept")
    def accept_items(batch_id: str, data: S.AccountOpeningAccept, actor=Depends(user), session=Depends(db, scope="function")):
        batch = session.scalar(select(AccountOpeningBatch).where(AccountOpeningBatch.id == batch_id).with_for_update())
        if not batch:
            raise HTTPException(404, "开户批次不存在")
        _batch_access(session, actor, batch, "write")
        if batch.status not in {"draft", "supplement_required"} or batch.revision != data.revision:
            raise HTTPException(409, "批次状态或版本已变化，请刷新后重试")
        items = list(session.scalars(select(AccountOpeningBatchItem).where(
            AccountOpeningBatchItem.batch_id == batch.id,
            AccountOpeningBatchItem.id.in_(data.item_ids),
        )))
        if len(items) != len(set(data.item_ids)):
            raise HTTPException(422, "存在不属于该批次的清单项")
        timestamp = now()
        for item in items:
            if not item.suggested_version_id:
                raise HTTPException(422, f"{item.item_snapshot['label']} 没有可接受的资料")
            _, quality = _specific_version_quality(session, batch, item, item.suggested_version_id, get_document, actor)
            if quality not in {"ready", "needs_confirmation"}:
                raise HTTPException(422, f"{item.item_snapshot['label']} 已过期或不符合要求")
            if quality == "needs_confirmation" and (not data.accept_pending_verification or not data.reason):
                raise HTTPException(422, "接受待确认资料必须填写原因并明确确认")
            item.selected_version_id = item.suggested_version_id
            item.quality_status = quality
            item.decision_status = "accepted"
            item.decision_note = data.reason
            item.accepted_by, item.accepted_at = actor.id, timestamp
        batch.revision += 1
        batch.updated_by, batch.updated_at = actor.id, timestamp
        audit(session, actor, batch.manager_id, "account_opening.items_accepted", batch.id, {
            "item_ids": data.item_ids, "accepted_pending": data.accept_pending_verification,
            "reason": data.reason, "revision": batch.revision,
        })
        return _batch_result(session, batch)

    @app.post("/api/account-opening/batches/{batch_id}/items/{item_id}/replace")
    def replace_item(batch_id: str, item_id: str, data: S.AccountOpeningReplace, actor=Depends(user), session=Depends(db, scope="function")):
        batch = session.scalar(select(AccountOpeningBatch).where(AccountOpeningBatch.id == batch_id).with_for_update())
        if not batch:
            raise HTTPException(404, "开户批次不存在")
        _batch_access(session, actor, batch, "write")
        if batch.status not in {"draft", "supplement_required"} or batch.revision != data.revision:
            raise HTTPException(409, "批次状态或版本已变化，请刷新后重试")
        item = session.get(AccountOpeningBatchItem, item_id)
        if not item or item.batch_id != batch.id:
            raise HTTPException(404, "清单项不存在")
        version, quality = _specific_version_quality(session, batch, item, data.version_id, get_document, actor)
        if quality not in {"ready", "needs_confirmation"}:
            raise HTTPException(422, "替换版本已过期或不符合清单要求")
        if quality == "needs_confirmation" and not data.accept_pending_verification:
            raise HTTPException(422, "待确认资料需要明确确认后方可使用")
        item.selected_version_id, item.quality_status = version.id, quality
        item.decision_status, item.decision_note = "replaced", data.reason
        item.accepted_by, item.accepted_at = actor.id, now()
        batch.revision += 1
        batch.updated_by, batch.updated_at = actor.id, now()
        audit(session, actor, batch.manager_id, "account_opening.item_replaced", batch.id, {
            "item_id": item.id, "version_id": version.id, "reason": data.reason,
            "revision": batch.revision,
        })
        return _batch_result(session, batch)

    @app.post("/api/account-opening/batches/{batch_id}/packages", status_code=201)
    def create_package(batch_id: str, data: S.AccountOpeningPackageCreate, actor=Depends(user), session=Depends(db, scope="function")):
        batch = session.scalar(select(AccountOpeningBatch).where(AccountOpeningBatch.id == batch_id).with_for_update())
        if not batch:
            raise HTTPException(404, "开户批次不存在")
        _batch_access(session, actor, batch, "write")
        require(session, actor, batch.manager_id, "download")
        if batch.revision != data.revision:
            raise HTTPException(409, "批次已变化，请刷新后重试")
        if data.package_kind == "initial" and batch.status != "draft":
            raise HTTPException(409, "当前状态不能再次生成首次提交包")
        if data.package_kind == "supplement" and batch.status != "supplement_required":
            raise HTTPException(409, "当前没有待补件反馈")
        all_items = list(session.scalars(select(AccountOpeningBatchItem).where(
            AccountOpeningBatchItem.batch_id == batch.id
        )))
        if data.package_kind == "supplement":
            feedback = session.scalar(select(CustodianFeedback).where(
                CustodianFeedback.batch_id == batch.id,
                CustodianFeedback.feedback_type == "supplement_required",
            ).order_by(CustodianFeedback.round_no.desc(), CustodianFeedback.created_at.desc()))
            requested = set(feedback.requested_item_ids if feedback else [])
            items = [item for item in all_items if item.id in requested]
        else:
            items = all_items
        blocking = [item.item_snapshot["label"] for item in items if (
            item.item_snapshot["required"] and (not item.selected_version_id or item.decision_status not in {"accepted", "replaced"})
        )]
        if blocking:
            raise HTTPException(422, f"以下必需项尚未接受：{'、'.join(blocking)}")
        selected = [item for item in items if item.selected_version_id]
        if not selected:
            raise HTTPException(422, "资料包没有可导出的资料")
        product = session.get(Product, batch.product_id)
        used = set()
        file_rows = []
        payloads = []
        for item in selected:
            version, quality = _specific_version_quality(
                session, batch, item, item.selected_version_id, get_document, actor
            )
            if quality in {"expired", "missing"}:
                raise HTTPException(422, f"{item.item_snapshot['label']} 已过期或不再符合要求")
            document = session.get(Document, version.document_id)
            logical = session.get(LogicalMaterial, version.logical_material_id)
            state = session.get(MaterialVersionState, version.id)
            payload = read_verified(settings, document, subject="开户资料原件", action="生成开户资料包")
            for copy_no in range(1, item.item_snapshot["copies"] + 1):
                output_path = _allocate_path(
                    _render_path(item.item_snapshot, product, logical, version, document, copy_no), used
                )
                row = {
                    "item_id": item.id, "item_key": item.item_snapshot["item_key"],
                    "label": item.item_snapshot["label"], "scope_type": item.item_snapshot["scope_type"],
                    "logical_material_id": logical.id, "version_id": version.id,
                    "version_no": version.version_no, "document_id": document.id,
                    "original_filename": document.filename, "output_path": output_path,
                    "copy_no": copy_no, "sha256": document.sha256, "size": document.size,
                    "verification_status": effective_status(state), "valid_until": state.valid_until or "",
                }
                payloads.append((output_path, payload))
                file_rows.append(row)
        package_id = uid()
        round_no = (session.scalar(select(func.max(AccountOpeningPackage.round_no)).where(
            AccountOpeningPackage.batch_id == batch.id
        )) or 0) + 1
        directory = settings.storage / batch.manager_id / "account-opening-packages"
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / f"{package_id}.zip"
        descriptor, temporary = tempfile.mkstemp(prefix="building-", suffix=".zip", dir=directory)
        os.close(descriptor)
        try:
            with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED) as output:
                for output_path, payload in payloads:
                    output.writestr(output_path, payload)
                stream = io.StringIO()
                writer = csv.DictWriter(stream, fieldnames=list(file_rows[0]))
                writer.writeheader()
                writer.writerows([{key: _csv_safe(value) for key, value in row.items()} for row in file_rows])
                output.writestr("文件清单.csv", "\ufeff" + stream.getvalue())
            os.replace(temporary, target)
            target.chmod(0o440)
        except Exception:
            Path(temporary).unlink(missing_ok=True)
            raise
        digest = hashlib.sha256(target.read_bytes()).hexdigest()
        record = AccountOpeningPackage(
            id=package_id, manager_id=batch.manager_id, batch_id=batch.id,
            round_no=round_no, package_kind=data.package_kind,
            storage_key=str(target.relative_to(settings.storage)), sha256=digest,
            size=target.stat().st_size,
            manifest_json={
                "batch_id": batch.id, "template_id": batch.template_id,
                "product_id": batch.product_id, "custodian_id": batch.custodian_id,
                "account_type": batch.account_type, "kind": data.package_kind,
                "round_no": round_no, "items": file_rows,
            },
            created_by=actor.id,
        )
        session.add(record)
        batch.status = "submitted" if data.package_kind == "initial" else "supplement_submitted"
        batch.revision += 1
        batch.updated_by, batch.updated_at = actor.id, now()
        session.flush()
        audit(session, actor, batch.manager_id, "account_opening.package_created", record.id, {
            "batch_id": batch.id, "kind": data.package_kind, "round_no": round_no,
            "sha256": digest, "version_ids": sorted({row["version_id"] for row in file_rows}),
        })
        return {
            **_institution_result(record), "storage_key": None,
            "download_url": f"/account-opening/packages/{record.id}/download",
            "batch_revision": batch.revision,
        }

    @app.get("/api/account-opening/packages/{package_id}/download")
    def download_package(package_id: str, actor=Depends(user), session=Depends(db, scope="function")):
        record = session.get(AccountOpeningPackage, package_id)
        if not record:
            raise HTTPException(404, "开户资料包不存在")
        batch = session.get(AccountOpeningBatch, record.batch_id)
        _batch_access(session, actor, batch)
        require(session, actor, batch.manager_id, "download")
        path = open_verified(settings, record, subject="开户资料包", action="下载")
        audit(session, actor, batch.manager_id, "account_opening.package_downloaded", record.id, {
            "batch_id": batch.id, "round_no": record.round_no,
        })
        filename = f"{_safe_component(batch.account_type)}-第{record.round_no}批.zip"
        return FileResponse(path, media_type="application/zip", headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"
        })

    @app.post("/api/account-opening/batches/{batch_id}/feedback", status_code=201)
    def create_feedback(batch_id: str, data: S.CustodianFeedbackCreate, actor=Depends(user), session=Depends(db, scope="function")):
        batch = session.scalar(select(AccountOpeningBatch).where(AccountOpeningBatch.id == batch_id).with_for_update())
        if not batch:
            raise HTTPException(404, "开户批次不存在")
        _batch_access(session, actor, batch, "write")
        if batch.revision != data.revision or batch.status not in {"submitted", "supplement_submitted"}:
            raise HTTPException(409, "批次状态或版本已变化，请刷新后重试")
        valid_item_ids = set(session.scalars(select(AccountOpeningBatchItem.id).where(
            AccountOpeningBatchItem.batch_id == batch.id
        )))
        if not set(data.requested_item_ids).issubset(valid_item_ids):
            raise HTTPException(422, "补件清单包含不属于当前批次的项目")
        if data.source_document_id:
            document = get_document(session, actor, data.source_document_id)
            if document.manager_id != batch.manager_id:
                raise HTTPException(422, "反馈原件不属于当前牌照")
        round_no = (session.scalar(select(func.max(CustodianFeedback.round_no)).where(
            CustodianFeedback.batch_id == batch.id
        )) or 0) + 1
        feedback = CustodianFeedback(
            manager_id=batch.manager_id, batch_id=batch.id, round_no=round_no,
            feedback_type=data.feedback_type, content=data.content,
            requested_item_ids=data.requested_item_ids,
            source_document_id=data.source_document_id, created_by=actor.id,
        )
        session.add(feedback)
        status = {
            "accepted": "completed", "supplement_required": "supplement_required",
            "rejected": "rejected", "note": batch.status,
        }[data.feedback_type]
        batch.status = status
        batch.revision += 1
        batch.updated_by, batch.updated_at = actor.id, now()
        session.flush()
        audit(session, actor, batch.manager_id, "account_opening.feedback_recorded", feedback.id, {
            "batch_id": batch.id, "feedback_type": data.feedback_type,
            "requested_item_ids": data.requested_item_ids, "revision": batch.revision,
        })
        return _batch_result(session, batch)
