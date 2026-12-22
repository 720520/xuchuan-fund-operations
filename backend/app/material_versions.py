"""Reusable material identities, immutable originals and audited version state."""

from datetime import date

from fastapi import Depends, File, Form, HTTPException, UploadFile
from sqlalchemy import delete, func, select, update

from . import schemas as S
from .db import now
from .models import (
    Document,
    DocumentMaterial,
    DocumentMaterialInvestor,
    DocumentMaterialProduct,
    InvestorBankAccount,
    LogicalMaterial,
    MaterialScope,
    MaterialVersion,
    MaterialVersionState,
    ParseJob,
)
from .security import audit, require, rights
from .services import archive


STATUSES = {"pending_verification", "valid", "expired", "disabled"}


def effective_status(state):
    if (
        state.verification_status == "valid"
        and state.valid_until
        and state.valid_until < date.today().isoformat()
    ):
        return "expired"
    return state.verification_status


def _scope_rows(session, logical_id):
    return list(
        session.scalars(
            select(MaterialScope)
            .where(MaterialScope.logical_material_id == logical_id)
            .order_by(MaterialScope.scope_type, MaterialScope.scope_id)
        )
    )


def ensure_foundation(session, document, actor=None):
    """Create a compatibility identity for an original that predates phase one."""
    existing = session.scalar(
        select(MaterialVersion).where(MaterialVersion.document_id == document.id)
    )
    if existing:
        return existing
    material = session.get(DocumentMaterial, document.id)
    timestamp = now()
    logical = LogicalMaterial(
        manager_id=document.manager_id,
        canonical_name=(material.title if material and material.title else document.filename),
        material_type=material.material_type if material else None,
        sensitivity=material.sensitivity if material else "standard",
        created_by=actor.id if actor else document.uploader_id,
        created_at=document.received_at or timestamp,
        updated_at=timestamp,
        revision=1,
    )
    session.add(logical)
    session.flush()
    version = MaterialVersion(
        manager_id=document.manager_id,
        logical_material_id=logical.id,
        document_id=document.id,
        version_no=1,
        source_type=document.source or "legacy",
        created_by=actor.id if actor else document.uploader_id,
        created_at=document.received_at or timestamp,
    )
    session.add(version)
    session.flush()
    session.add(
        MaterialVersionState(
            version_id=version.id,
            manager_id=document.manager_id,
            logical_material_id=logical.id,
            verification_status="pending_verification",
            updated_at=timestamp,
            revision=1,
        )
    )
    product_ids = set(
        session.scalars(
            select(DocumentMaterialProduct.product_id).where(
                DocumentMaterialProduct.document_id == document.id
            )
        )
    )
    if document.product_id:
        product_ids.add(document.product_id)
    investor_ids = set(
        session.scalars(
            select(DocumentMaterialInvestor.investor_id).where(
                DocumentMaterialInvestor.document_id == document.id
            )
        )
    )
    scopes = [("product", value) for value in sorted(product_ids)]
    scopes += [("investor", value) for value in sorted(investor_ids)]
    if not scopes:
        scopes = [("manager", document.manager_id)]
    for scope_type, scope_id in scopes:
        session.add(
            MaterialScope(
                manager_id=document.manager_id,
                logical_material_id=logical.id,
                scope_type=scope_type,
                scope_id=scope_id,
                created_by=actor.id if actor else None,
                created_at=timestamp,
            )
        )
    return version


def foundations_for_documents(session, document_ids):
    """Return metadata for one authorized page, including versions outside that page."""
    records = session.execute(
        select(MaterialVersion, LogicalMaterial, MaterialVersionState)
        .join(LogicalMaterial, LogicalMaterial.id == MaterialVersion.logical_material_id)
        .join(MaterialVersionState, MaterialVersionState.version_id == MaterialVersion.id)
        .where(MaterialVersion.document_id.in_(document_ids))
    ).all()
    if not records:
        return {}
    logical_ids = {logical.id for _, logical, _ in records}
    counts = dict(session.execute(
        select(MaterialVersion.logical_material_id, func.count())
        .where(MaterialVersion.logical_material_id.in_(logical_ids))
        .group_by(MaterialVersion.logical_material_id)
    ).all())
    scopes = {}
    for scope in session.scalars(
        select(MaterialScope).where(MaterialScope.logical_material_id.in_(logical_ids))
        .order_by(MaterialScope.scope_type, MaterialScope.scope_id)
    ):
        scopes.setdefault(scope.logical_material_id, []).append(scope)
    return {
        version.document_id: _foundation(version, logical, state, counts[logical.id], scopes.get(logical.id, []))
        for version, logical, state in records
    }


def foundation_for_document(session, document):
    return foundations_for_documents(session, [document.id]).get(document.id, {})


def _foundation(version, logical, state, version_count, scopes):
    return {
        "logical_material_id": logical.id,
        "canonical_name": logical.canonical_name,
        "logical_revision": logical.revision,
        "material_version_id": version.id,
        "version_no": version.version_no,
        "version_revision": state.revision,
        "valid_from": state.valid_from,
        "valid_until": state.valid_until,
        "verification_status": effective_status(state),
        "stored_verification_status": state.verification_status,
        "verified_by": state.verified_by,
        "verified_at": state.verified_at,
        "source_type": version.source_type,
        "supersedes_version_id": version.supersedes_version_id,
        "version_count": version_count,
        "manager_scope": any(scope.scope_type == "manager" for scope in scopes),
        "logical_product_ids": [scope.scope_id for scope in scopes if scope.scope_type == "product"],
        "logical_investor_ids": [scope.scope_id for scope in scopes if scope.scope_type == "investor"],
        "account_ids": [scope.scope_id for scope in scopes if scope.scope_type == "account"],
        "business_ids": [scope.scope_id for scope in scopes if scope.scope_type == "business"],
    }


def material_detail(session, logical):
    scopes = _scope_rows(session, logical.id)
    versions = list(
        session.scalars(
            select(MaterialVersion)
            .where(MaterialVersion.logical_material_id == logical.id)
            .order_by(MaterialVersion.version_no.desc())
        )
    )
    result_versions = []
    for version in versions:
        state = session.get(MaterialVersionState, version.id)
        document = session.get(Document, version.document_id)
        result_versions.append(
            {
                "id": version.id,
                "version_no": version.version_no,
                "document_id": version.document_id,
                "filename": document.filename,
                "sha256": document.sha256,
                "size": document.size,
                "received_at": document.received_at,
                "source_type": version.source_type,
                "supersedes_version_id": version.supersedes_version_id,
                "created_by": version.created_by,
                "created_at": version.created_at,
                "valid_from": state.valid_from,
                "valid_until": state.valid_until,
                "verification_status": effective_status(state),
                "stored_verification_status": state.verification_status,
                "verified_by": state.verified_by,
                "verified_at": state.verified_at,
                "revision": state.revision,
            }
        )
    return {
        "id": logical.id,
        "manager_id": logical.manager_id,
        "canonical_name": logical.canonical_name,
        "material_type": logical.material_type,
        "sensitivity": logical.sensitivity,
        "revision": logical.revision,
        "created_by": logical.created_by,
        "created_at": logical.created_at,
        "updated_at": logical.updated_at,
        "scopes": [
            {"id": scope.id, "scope_type": scope.scope_type, "scope_id": scope.scope_id}
            for scope in scopes
        ],
        "versions": result_versions,
    }


def validate_account_scopes(session, manager_id, account_ids):
    accounts = list(
        session.scalars(
            select(InvestorBankAccount).where(
                InvestorBankAccount.manager_id == manager_id,
                InvestorBankAccount.id.in_(account_ids),
            )
        )
    ) if account_ids else []
    if len(accounts) != len(account_ids):
        raise HTTPException(422, "关联账户不存在或不属于当前牌照")


def replace_scopes(
    session,
    logical,
    actor,
    *,
    manager_scope,
    product_ids,
    investor_ids,
    account_ids,
    business_ids,
):
    scopes = []
    if manager_scope:
        scopes.append(("manager", logical.manager_id))
    scopes += [("product", value) for value in product_ids]
    scopes += [("investor", value) for value in investor_ids]
    scopes += [("account", value) for value in account_ids]
    scopes += [("business", value) for value in business_ids]
    if not scopes:
        scopes.append(("manager", logical.manager_id))
    session.execute(
        delete(MaterialScope).where(MaterialScope.logical_material_id == logical.id)
    )
    timestamp = now()
    for scope_type, scope_id in scopes:
        session.add(
            MaterialScope(
                manager_id=logical.manager_id,
                logical_material_id=logical.id,
                scope_type=scope_type,
                scope_id=scope_id,
                created_by=actor.id,
                created_at=timestamp,
            )
        )


def synchronize_legacy_material_links(
    session, logical, *, product_ids, investor_ids, sensitivity
):
    """Keep legacy document queries and direct-ID sensitivity checks safe."""
    document_ids = list(
        session.scalars(
            select(MaterialVersion.document_id).where(
                MaterialVersion.logical_material_id == logical.id
            )
        )
    )
    if not document_ids:
        return
    session.execute(
        update(DocumentMaterial)
        .where(DocumentMaterial.document_id.in_(document_ids))
        .values(sensitivity=sensitivity, material_type=logical.material_type, updated_at=now())
    )
    session.execute(
        delete(DocumentMaterialProduct).where(
            DocumentMaterialProduct.document_id.in_(document_ids)
        )
    )
    session.execute(
        delete(DocumentMaterialInvestor).where(
            DocumentMaterialInvestor.document_id.in_(document_ids)
        )
    )
    timestamp = now()
    for document_id in document_ids:
        for product_id in product_ids:
            session.add(
                DocumentMaterialProduct(
                    manager_id=logical.manager_id,
                    document_id=document_id,
                    product_id=product_id,
                    created_at=timestamp,
                )
            )
        for investor_id in investor_ids:
            session.add(
                DocumentMaterialInvestor(
                    manager_id=logical.manager_id,
                    document_id=document_id,
                    investor_id=investor_id,
                    created_at=timestamp,
                )
            )


def apply_version_state(state, *, valid_from, valid_until, status, actor):
    state.valid_from = valid_from.isoformat() if hasattr(valid_from, "isoformat") else valid_from
    state.valid_until = valid_until.isoformat() if hasattr(valid_until, "isoformat") else valid_until
    state.verification_status = status
    if status in {"valid", "expired", "disabled"}:
        state.verified_by = actor.id
        state.verified_at = now()
    else:
        state.verified_by = None
        state.verified_at = None
    state.updated_at = now()


def register_material_version_routes(app, db, user, settings, get_document):
    @app.get("/api/logical-materials/{logical_id}")
    def get_logical_material(
        logical_id: str,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        logical = session.get(LogicalMaterial, logical_id)
        if not logical:
            raise HTTPException(404, "逻辑资料不存在")
        latest = session.scalar(
            select(MaterialVersion)
            .where(MaterialVersion.logical_material_id == logical.id)
            .order_by(MaterialVersion.version_no.desc())
            .limit(1)
        )
        if not latest:
            raise HTTPException(404, "资料版本不存在")
        get_document(session, actor, latest.document_id)
        if logical.sensitivity == "investor_sensitive" and not rights(session, actor, logical.manager_id)["investor_read"]:
            raise HTTPException(403, "投资者敏感资料需要单独权限")
        return material_detail(session, logical)

    @app.put("/api/material-versions/{version_id}/state")
    def update_version_state(
        version_id: str,
        data: S.MaterialVersionStateUpdate,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        version = session.get(MaterialVersion, version_id)
        if not version:
            raise HTTPException(404, "资料版本不存在")
        get_document(session, actor, version.document_id)
        require(session, actor, version.manager_id, "write")
        logical = session.get(LogicalMaterial, version.logical_material_id)
        if logical.sensitivity == "investor_sensitive":
            require(session, actor, version.manager_id, "investor_write")
        state = session.scalar(
            select(MaterialVersionState)
            .where(MaterialVersionState.version_id == version.id)
            .with_for_update()
        )
        if state.revision != data.revision:
            raise HTTPException(409, "资料版本状态已变化，请刷新后重试")
        before = {
            "valid_from": state.valid_from,
            "valid_until": state.valid_until,
            "verification_status": state.verification_status,
            "revision": state.revision,
        }
        apply_version_state(
            state,
            valid_from=data.valid_from,
            valid_until=data.valid_until,
            status=data.verification_status,
            actor=actor,
        )
        state.revision += 1
        audit(
            session,
            actor,
            version.manager_id,
            "material.version_state_updated",
            version.id,
            {
                "logical_material_id": logical.id,
                "before": before,
                "after": {
                    "valid_from": state.valid_from,
                    "valid_until": state.valid_until,
                    "verification_status": state.verification_status,
                    "revision": state.revision,
                },
                "reason": data.reason,
            },
        )
        return material_detail(session, logical)

    @app.post("/api/logical-materials/{logical_id}/versions", status_code=201)
    async def create_material_version(
        logical_id: str,
        file: UploadFile = File(...),
        logical_revision: int = Form(...),
        valid_from: date | None = Form(None),
        valid_until: date | None = Form(None),
        verification_status: str = Form("pending_verification"),
        source_type: str = Form("manual_upload"),
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        if verification_status not in STATUSES:
            raise HTTPException(422, "资料版本状态不正确")
        if valid_from and valid_until and valid_until < valid_from:
            raise HTTPException(422, "资料有效期结束日不能早于开始日")
        logical = session.scalar(
            select(LogicalMaterial)
            .where(LogicalMaterial.id == logical_id)
            .with_for_update()
        )
        if not logical:
            raise HTTPException(404, "逻辑资料不存在")
        require(session, actor, logical.manager_id, "write")
        if logical.sensitivity == "investor_sensitive":
            require(session, actor, logical.manager_id, "investor_write")
        if logical.revision != logical_revision:
            raise HTTPException(409, "逻辑资料已变化，请刷新后重试")
        previous = session.scalar(
            select(MaterialVersion)
            .where(MaterialVersion.logical_material_id == logical.id)
            .order_by(MaterialVersion.version_no.desc())
            .limit(1)
            .with_for_update()
        )
        get_document(session, actor, previous.document_id)
        content = await file.read(settings.max_upload + 1)
        await file.close()
        document = archive(
            session,
            settings,
            logical.manager_id,
            file.filename or "attachment.bin",
            content,
            "material_version",
            actor,
        )
        previous_document_material = session.get(DocumentMaterial, previous.document_id)
        timestamp = now()
        document_material = DocumentMaterial(
            document_id=document.id,
            manager_id=logical.manager_id,
            category=previous_document_material.category if previous_document_material else "other",
            material_type=logical.material_type,
            title=logical.canonical_name,
            business_date=previous_document_material.business_date if previous_document_material else None,
            period_start=previous_document_material.period_start if previous_document_material else None,
            period_end=previous_document_material.period_end if previous_document_material else None,
            notes="逻辑资料换版归档",
            sensitivity=logical.sensitivity,
            status="organized",
            organization_source="manual",
            confirmed_by=actor.id,
            confirmed_at=timestamp,
            created_at=timestamp,
            updated_at=timestamp,
            revision=1,
        )
        session.add(document_material)
        session.flush()
        scopes = _scope_rows(session, logical.id)
        for scope in scopes:
            if scope.scope_type == "product":
                session.add(DocumentMaterialProduct(
                    manager_id=logical.manager_id,
                    document_id=document.id,
                    product_id=scope.scope_id,
                    created_at=timestamp,
                ))
            elif scope.scope_type == "investor":
                session.add(DocumentMaterialInvestor(
                    manager_id=logical.manager_id,
                    document_id=document.id,
                    investor_id=scope.scope_id,
                    created_at=timestamp,
                ))
        job = ParseJob(manager_id=logical.manager_id, document_id=document.id)
        if document_material.category != "nav_valuation":
            job.status = "skipped"
            job.result = {"skip_reason": "逻辑资料新版本已归档，不属于净值解析队列"}
        session.add(job)
        session.flush()
        version = MaterialVersion(
            manager_id=logical.manager_id,
            logical_material_id=logical.id,
            document_id=document.id,
            version_no=previous.version_no + 1,
            source_type=source_type[:30] or "manual_upload",
            supersedes_version_id=previous.id,
            created_by=actor.id,
            created_at=timestamp,
        )
        session.add(version)
        session.flush()
        state = MaterialVersionState(
            version_id=version.id,
            manager_id=logical.manager_id,
            logical_material_id=logical.id,
            verification_status=verification_status,
            updated_at=timestamp,
            revision=1,
        )
        apply_version_state(
            state,
            valid_from=valid_from,
            valid_until=valid_until,
            status=verification_status,
            actor=actor,
        )
        session.add(state)
        logical.revision += 1
        logical.updated_at = timestamp
        audit(
            session,
            actor,
            logical.manager_id,
            "material.version_created",
            version.id,
            {
                "logical_material_id": logical.id,
                "document_id": document.id,
                "version_no": version.version_no,
                "supersedes_version_id": previous.id,
                "sha256": document.sha256,
                "verification_status": verification_status,
            },
        )
        session.flush()
        return material_detail(session, logical)
