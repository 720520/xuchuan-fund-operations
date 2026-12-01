"""Phase-two material bulk upload, persistent basket and audited ZIP export."""

import csv
import hashlib
import io
import os
import re
import tempfile
import zipfile
from datetime import date
from pathlib import Path
from urllib.parse import quote

from fastapi import Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import select

from . import schemas as S
from .db import now, uid
from .material_versions import (
    STATUSES,
    apply_version_state,
    effective_status,
    ensure_foundation,
    foundation_for_document,
    replace_scopes,
    synchronize_legacy_material_links,
    validate_account_scopes,
)
from .models import (
    Document,
    DocumentMaterial,
    Investor,
    LogicalMaterial,
    MaterialBasket,
    MaterialBasketItem,
    MaterialExport,
    MaterialVersion,
    MaterialVersionState,
    ParseJob,
    Product,
)
from .security import audit, require, rights
from .services import archive
from .storage import open_verified, read_verified


CATEGORIES = {
    "nav_valuation", "contract", "investor_qualification",
    "subscription_redemption", "filing", "custody_account",
    "periodic_report", "risk_compliance", "operation_evidence", "other",
}


def _validate_bulk_metadata(
    session, actor, manager_id, *, category, sensitivity, status,
    valid_from, valid_until, product_ids, investor_ids, account_ids,
):
    require(session, actor, manager_id, "write")
    if category not in CATEGORIES:
        raise HTTPException(422, "资料类别无效")
    if sensitivity not in {"standard", "investor_sensitive"}:
        raise HTTPException(422, "敏感级别无效")
    if status not in STATUSES:
        raise HTTPException(422, "资料版本状态无效")
    if valid_from and valid_until and valid_until < valid_from:
        raise HTTPException(422, "资料有效期结束日不能早于开始日")
    if sensitivity == "investor_sensitive" or investor_ids or account_ids:
        require(session, actor, manager_id, "investor_write")
    if product_ids:
        found = set(session.scalars(select(Product.id).where(
            Product.manager_id == manager_id, Product.id.in_(product_ids)
        )))
        if found != set(product_ids):
            raise HTTPException(422, "关联产品不存在或不属于当前牌照")
    if investor_ids:
        found = set(session.scalars(select(Investor.id).where(
            Investor.manager_id == manager_id, Investor.id.in_(investor_ids)
        )))
        if found != set(investor_ids):
            raise HTTPException(422, "关联投资者不存在或不属于当前牌照")
    validate_account_scopes(session, manager_id, account_ids)


def _materialize_uploaded_file(
    session, settings, actor, manager_id, filename, content, *, category,
    material_type, sensitivity, manager_scope, product_ids, investor_ids,
    account_ids, business_ids, valid_from, valid_until, status,
):
    document = archive(
        session, settings, manager_id, filename, content, "bulk_upload", actor
    )
    timestamp = now()
    material = DocumentMaterial(
        document_id=document.id,
        manager_id=manager_id,
        category=category,
        material_type=material_type or None,
        title=document.filename,
        notes="批量上传并整理",
        sensitivity=sensitivity,
        status="organized",
        organization_source="manual",
        confirmed_by=actor.id,
        confirmed_at=timestamp,
        created_at=timestamp,
        updated_at=timestamp,
        revision=1,
    )
    session.add(material)
    job = ParseJob(
        manager_id=manager_id,
        document_id=document.id,
        status="skipped",
        result={"skip_reason": "批量资料已按统一元数据整理，不进入自动解析"},
        updated_at=timestamp,
    )
    session.add(job)
    session.flush()
    version = ensure_foundation(session, document, actor)
    logical = session.get(LogicalMaterial, version.logical_material_id)
    logical.canonical_name = document.filename
    logical.material_type = material_type or None
    logical.sensitivity = sensitivity
    logical.updated_at = timestamp
    state = session.get(MaterialVersionState, version.id)
    apply_version_state(
        state,
        valid_from=valid_from,
        valid_until=valid_until,
        status=status,
        actor=actor,
    )
    replace_scopes(
        session,
        logical,
        actor,
        manager_scope=manager_scope,
        product_ids=product_ids,
        investor_ids=investor_ids,
        account_ids=account_ids,
        business_ids=business_ids,
    )
    synchronize_legacy_material_links(
        session,
        logical,
        product_ids=product_ids,
        investor_ids=investor_ids,
        sensitivity=sensitivity,
    )
    session.flush()
    audit(session, actor, manager_id, "material.bulk_item_created", version.id, {
        "document_id": document.id,
        "logical_material_id": logical.id,
        "sha256": document.sha256,
        "category": category,
        "material_type": material_type or None,
        "verification_status": status,
        "product_ids": product_ids,
        "investor_ids": investor_ids,
        "account_ids": account_ids,
        "business_ids": business_ids,
    })
    return document, version


def _basket(session, manager_id, user_id, *, create=False, lock=False):
    statement = select(MaterialBasket).where(
        MaterialBasket.manager_id == manager_id,
        MaterialBasket.user_id == user_id,
    )
    if lock:
        statement = statement.with_for_update()
    basket = session.scalar(statement)
    if not basket and create:
        basket = MaterialBasket(manager_id=manager_id, user_id=user_id)
        session.add(basket)
        session.flush()
    return basket


def _basket_rows(session, basket):
    if not basket:
        return []
    return list(session.execute(
        select(MaterialBasketItem, MaterialVersion, LogicalMaterial, Document, MaterialVersionState)
        .join(MaterialVersion, MaterialVersion.id == MaterialBasketItem.version_id)
        .join(LogicalMaterial, LogicalMaterial.id == MaterialVersion.logical_material_id)
        .join(Document, Document.id == MaterialVersion.document_id)
        .join(MaterialVersionState, MaterialVersionState.version_id == MaterialVersion.id)
        .where(MaterialBasketItem.basket_id == basket.id)
        .order_by(MaterialBasketItem.added_at, MaterialBasketItem.id)
    ))


def _safe_filename(name):
    value = re.sub(r"[\\/\x00-\x1f]", "_", Path(name).name).strip(" .")
    return value[:180] or "未命名资料.bin"


def _csv_safe(value):
    text = str(value)
    return "'" + text if text.startswith(("=", "+", "-", "@")) else text


def _allocate_names(rows):
    used = {"资料清单.csv"}
    result = {}
    for item, version, logical, document, state in rows:
        original = _safe_filename(document.filename)
        stem, suffix = os.path.splitext(original)
        candidate = original
        index = 2
        while candidate.casefold() in {value.casefold() for value in used}:
            candidate = f"{stem} ({index}){suffix}"
            index += 1
        used.add(candidate)
        result[item.id] = candidate
    return result


def _preflight(session, actor, basket, get_document):
    rows = _basket_rows(session, basket)
    output_names = _allocate_names(rows)
    issues = []
    items = []
    hashes = {}
    for item, version, logical, document, state in rows:
        accessible = True
        try:
            get_document(session, actor, document.id)
        except HTTPException:
            accessible = False
            issues.append({
                "level": "error", "code": "forbidden", "item_id": item.id,
                "message": "所选资料已无权访问，不能导出",
            })
        status = effective_status(state)
        if accessible and status in {"expired", "disabled"}:
            issues.append({
                "level": "error", "code": status, "item_id": item.id,
                "message": "资料已过期" if status == "expired" else "资料已停用",
            })
        elif accessible and status == "pending_verification":
            issues.append({
                "level": "warning", "code": "pending_verification", "item_id": item.id,
                "message": "资料尚未核验",
            })
        if accessible:
            if document.sha256 in hashes:
                issues.append({
                    "level": "warning", "code": "duplicate_content", "item_id": item.id,
                    "message": "与篮子中另一版本内容相同",
                    "duplicate_of_item_id": hashes[document.sha256],
                })
            else:
                hashes[document.sha256] = item.id
        if accessible and output_names[item.id] != _safe_filename(document.filename):
            issues.append({
                "level": "warning", "code": "filename_conflict", "item_id": item.id,
                "message": f"ZIP 内重命名为 {output_names[item.id]}",
            })
        items.append({
            "id": item.id,
            "version_id": version.id,
            "logical_material_id": logical.id,
            "document_id": document.id if accessible else None,
            "canonical_name": logical.canonical_name if accessible else "无权访问的资料",
            "filename": document.filename if accessible else None,
            "output_filename": output_names[item.id] if accessible else None,
            "version_no": version.version_no,
            "sha256": document.sha256 if accessible else None,
            "size": document.size if accessible else None,
            "verification_status": status if accessible else None,
            "valid_until": state.valid_until if accessible else None,
            "added_at": item.added_at,
            "accessible": accessible,
        })
    return {
        "basket_id": basket.id if basket else None,
        "revision": basket.revision if basket else 1,
        "items": items,
        "issues": issues,
        "can_export": bool(items) and not any(i["level"] == "error" for i in issues),
        "requires_confirmation": any(i["level"] == "warning" for i in issues),
    }, rows


def register_material_bulk_routes(app, db, user, settings, get_document):
    @app.post("/api/managers/{manager_id}/documents/bulk", status_code=200)
    async def bulk_upload(
        manager_id: str,
        files: list[UploadFile] = File(...),
        category: str = Form("other"),
        material_type: str = Form(""),
        sensitivity: str = Form("standard"),
        manager_scope: bool = Form(True),
        product_ids: list[str] = Form(default=[]),
        investor_ids: list[str] = Form(default=[]),
        account_ids: list[str] = Form(default=[]),
        business_ids: list[str] = Form(default=[]),
        valid_from: date | None = Form(None),
        valid_until: date | None = Form(None),
        verification_status: str = Form("pending_verification"),
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        if not files or len(files) > 100:
            raise HTTPException(422, "每批须选择 1–100 个文件")
        product_ids = list(dict.fromkeys(product_ids))
        investor_ids = list(dict.fromkeys(investor_ids))
        account_ids = list(dict.fromkeys(account_ids))
        business_ids = list(dict.fromkeys(value.strip() for value in business_ids if value.strip()))
        results = []
        batch_id = uid()
        batch_names = {}
        for upload in files:
            filename = upload.filename or "attachment.bin"
            try:
                content = await upload.read(settings.max_upload + 1)
                await upload.close()
                digest = hashlib.sha256(content).hexdigest()
                _validate_bulk_metadata(
                    session, actor, manager_id,
                    category=category, sensitivity=sensitivity,
                    status=verification_status, valid_from=valid_from,
                    valid_until=valid_until, product_ids=product_ids,
                    investor_ids=investor_ids, account_ids=account_ids,
                )
                duplicate = session.scalar(select(Document).where(
                    Document.manager_id == manager_id, Document.sha256 == digest
                ).order_by(Document.received_at).limit(1))
                normalized_name = Path(filename.replace("\\", "/")).name[:255].casefold()
                if normalized_name in batch_names and batch_names[normalized_name] != digest:
                    results.append({
                        "filename": filename, "status": "conflict",
                        "message": "本批已有同名但内容不同的文件，请改名后重试",
                    })
                    continue
                with session.begin_nested():
                    document, version = _materialize_uploaded_file(
                        session, settings, actor, manager_id, filename, content,
                        category=category, material_type=material_type[:50],
                        sensitivity=sensitivity, manager_scope=manager_scope,
                        product_ids=product_ids, investor_ids=investor_ids,
                        account_ids=account_ids, business_ids=business_ids,
                        valid_from=valid_from, valid_until=valid_until,
                        status=verification_status,
                    )
                results.append({
                    "filename": filename,
                    "status": "duplicate_reused" if duplicate else "created",
                    "message": "已复用相同原件的物理存储" if duplicate else "已归档",
                    "document_id": document.id,
                    "logical_material_id": version.logical_material_id,
                    "version_id": version.id,
                    "sha256": document.sha256,
                    "duplicate_document_id": duplicate.id if duplicate else None,
                    "storage_reused": bool(duplicate),
                })
                batch_names[normalized_name] = digest
            except HTTPException as exc:
                results.append({
                    "filename": filename, "status": "failed",
                    "message": str(exc.detail),
                })
            except Exception:
                results.append({
                    "filename": filename, "status": "failed",
                    "message": "文件归档失败，其他文件不受影响",
                })
        summary = {key: sum(item["status"] == key for item in results) for key in (
            "created", "duplicate_reused", "conflict", "failed"
        )}
        audit(session, actor, manager_id, "material.bulk_uploaded", batch_id, {
            "summary": summary,
        })
        return {"batch_id": batch_id, "summary": summary, "results": results}

    @app.get("/api/managers/{manager_id}/material-basket")
    def get_material_basket(
        manager_id: str,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        require(session, actor, manager_id, "archive")
        basket = _basket(session, manager_id, actor.id)
        result, _ = _preflight(session, actor, basket, get_document)
        return result

    @app.post("/api/managers/{manager_id}/material-basket/items")
    def add_material_basket_items(
        manager_id: str,
        data: S.MaterialBasketChange,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        require(session, actor, manager_id, "archive")
        basket = _basket(session, manager_id, actor.id, create=True, lock=True)
        current = set(session.scalars(select(MaterialBasketItem.version_id).where(
            MaterialBasketItem.basket_id == basket.id
        )))
        added = []
        for version_id in data.version_ids:
            version = session.get(MaterialVersion, version_id)
            if not version or version.manager_id != manager_id:
                raise HTTPException(404, "资料版本不存在")
            get_document(session, actor, version.document_id)
            if version_id not in current:
                session.add(MaterialBasketItem(
                    manager_id=manager_id, basket_id=basket.id, version_id=version_id
                ))
                current.add(version_id)
                added.append(version_id)
        if added:
            basket.revision += 1
            basket.updated_at = now()
            audit(session, actor, manager_id, "material.basket_items_added", basket.id, {
                "version_ids": added, "revision": basket.revision,
            })
        session.flush()
        result, _ = _preflight(session, actor, basket, get_document)
        return result

    @app.delete("/api/managers/{manager_id}/material-basket/items/{item_id}")
    def remove_material_basket_item(
        manager_id: str,
        item_id: str,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        require(session, actor, manager_id, "archive")
        basket = _basket(session, manager_id, actor.id, lock=True)
        if not basket:
            raise HTTPException(404, "资料篮子为空")
        item = session.get(MaterialBasketItem, item_id)
        if not item or item.basket_id != basket.id:
            raise HTTPException(404, "资料篮子条目不存在")
        session.delete(item)
        basket.revision += 1
        basket.updated_at = now()
        audit(session, actor, manager_id, "material.basket_item_removed", basket.id, {
            "item_id": item_id, "version_id": item.version_id,
            "revision": basket.revision,
        })
        session.flush()
        result, _ = _preflight(session, actor, basket, get_document)
        return result

    @app.get("/api/managers/{manager_id}/material-basket/preflight")
    def material_basket_preflight(
        manager_id: str,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        require(session, actor, manager_id, "archive")
        basket = _basket(session, manager_id, actor.id)
        result, _ = _preflight(session, actor, basket, get_document)
        audit(session, actor, manager_id, "material.export_preflighted", basket.id if basket else manager_id, {
            "item_count": len(result["items"]),
            "issues": [{"level": item["level"], "code": item["code"]} for item in result["issues"]],
        })
        return result

    @app.post("/api/managers/{manager_id}/material-exports", status_code=201)
    def create_material_export(
        manager_id: str,
        data: S.MaterialExportCreate,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        require(session, actor, manager_id, "download")
        basket = _basket(session, manager_id, actor.id, lock=True)
        if not basket or basket.revision != data.revision:
            raise HTTPException(409, "资料篮子已变化，请重新预检")
        preflight, rows = _preflight(session, actor, basket, get_document)
        if not preflight["can_export"]:
            raise HTTPException(422, {"message": "资料篮子存在阻断问题", "preflight": preflight})
        if preflight["requires_confirmation"] and not data.accept_warnings:
            raise HTTPException(422, {"message": "请确认预检警告后再导出", "preflight": preflight})
        export_id = uid()
        directory = settings.storage / manager_id / "material-exports"
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / f"{export_id}.zip"
        fd, temporary_name = tempfile.mkstemp(prefix="building-", suffix=".zip", dir=directory)
        os.close(fd)
        manifest_rows = []
        try:
            with zipfile.ZipFile(temporary_name, "w", compression=zipfile.ZIP_DEFLATED) as output:
                for (item, version, logical, document, state), result_item in zip(rows, preflight["items"], strict=True):
                    payload = read_verified(settings, document, subject="资料原件", action="生成资料包")
                    output.writestr(result_item["output_filename"], payload)
                    manifest_rows.append({
                        "logical_material_id": logical.id,
                        "canonical_name": logical.canonical_name,
                        "version_id": version.id,
                        "version_no": version.version_no,
                        "document_id": document.id,
                        "original_filename": document.filename,
                        "output_filename": result_item["output_filename"],
                        "sha256": document.sha256,
                        "size": document.size,
                        "verification_status": result_item["verification_status"],
                        "valid_until": state.valid_until or "",
                    })
                stream = io.StringIO()
                writer = csv.DictWriter(stream, fieldnames=list(manifest_rows[0]))
                writer.writeheader()
                writer.writerows([
                    {key: _csv_safe(value) for key, value in row.items()}
                    for row in manifest_rows
                ])
                output.writestr("资料清单.csv", "\ufeff" + stream.getvalue())
            os.replace(temporary_name, target)
            target.chmod(0o440)
        except Exception:
            Path(temporary_name).unlink(missing_ok=True)
            raise
        digest = hashlib.sha256(target.read_bytes()).hexdigest()
        record = MaterialExport(
            id=export_id,
            manager_id=manager_id,
            user_id=actor.id,
            storage_key=str(target.relative_to(settings.storage)),
            sha256=digest,
            size=target.stat().st_size,
            manifest_json={
                "basket_id": basket.id,
                "basket_revision": basket.revision,
                "items": manifest_rows,
                "issues": preflight["issues"],
            },
        )
        session.add(record)
        session.flush()
        audit(session, actor, manager_id, "material.export_created", record.id, {
            "basket_id": basket.id,
            "basket_revision": basket.revision,
            "item_count": len(manifest_rows),
            "sha256": digest,
            "size": record.size,
        })
        return {
            "id": record.id, "created_at": record.created_at,
            "item_count": len(manifest_rows), "size": record.size,
            "sha256": record.sha256,
            "download_url": f"/material-exports/{record.id}/download",
            "manifest": record.manifest_json,
        }

    @app.get("/api/managers/{manager_id}/material-exports")
    def list_material_exports(
        manager_id: str,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        require(session, actor, manager_id, "archive")
        permissions = rights(session, actor, manager_id)
        statement = select(MaterialExport).where(MaterialExport.manager_id == manager_id)
        if not permissions["admin"]:
            statement = statement.where(MaterialExport.user_id == actor.id)
        records = list(session.scalars(statement.order_by(MaterialExport.created_at.desc()).limit(100)))
        return [{
            "id": record.id, "created_at": record.created_at,
            "item_count": len((record.manifest_json or {}).get("items", [])),
            "size": record.size, "sha256": record.sha256,
        } for record in records]

    @app.get("/api/material-exports/{export_id}/download")
    def download_material_export(
        export_id: str,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        record = session.get(MaterialExport, export_id)
        if not record:
            raise HTTPException(404, "资料导出记录不存在")
        require(session, actor, record.manager_id, "download")
        if record.user_id != actor.id and not rights(session, actor, record.manager_id)["admin"]:
            raise HTTPException(403, "只能下载本人生成的资料包")
        path = open_verified(settings, record, subject="资料包", action="下载")
        audit(session, actor, record.manager_id, "material.export_downloaded", record.id, {
            "sha256": record.sha256, "size": record.size,
        })
        filename = f"资料包-{record.created_at[:10]}-{record.id[:8]}.zip"
        return FileResponse(path, media_type="application/zip", headers={
            "Content-Disposition": f"attachment; filename=material-package.zip; filename*=UTF-8''{quote(filename)}",
            "X-Content-Type-Options": "nosniff",
        })
