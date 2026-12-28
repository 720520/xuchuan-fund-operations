"""Save originals without classification or parsing tasks."""
import hashlib

from fastapi import HTTPException
from sqlalchemy import select

from .db import now
from .models import Document, DocumentMaterial, DocumentMaterialInvestor, DocumentMaterialProduct
from .security import audit
from .services import archive
from .storage import open_verified


def save_original(session, settings, manager_id, filename, content, actor, product_id=None, investor_id=None,
                  *, library_upload=False):
    if not content:
        raise HTTPException(422, "文件为空")
    if len(content) > settings.max_upload:
        raise HTTPException(413, f"文件超出 {settings.max_upload // (1024 * 1024)} MiB 限制")
    # Library packages stay intact. The extraction worker only picks up
    # ordinary uploads and mail. A saved mail file can include investor data.
    sensitivity = "investor_sensitive" if investor_id or (
        library_upload and filename.lower().endswith(".eml")
    ) else "standard"
    # Reuse only originals saved in the same scope. Never expose or relabel a
    # sensitive document merely because its bytes match a general upload.
    candidates = session.scalars(select(Document).join(
        DocumentMaterial, DocumentMaterial.document_id == Document.id,
    ).where(
        Document.manager_id == manager_id,
        Document.product_id == product_id,
        Document.sha256 == hashlib.sha256(content).hexdigest(),
        DocumentMaterial.sensitivity == sensitivity,
    ).order_by(Document.received_at, Document.id))
    for existing in candidates:
        if not (existing.metadata_json or {}).get("save_only"):
            continue
        if (existing.source == "library") != library_upload:
            continue
        if library_upload and existing.filename != filename:
            continue
        investors = set(session.scalars(select(DocumentMaterialInvestor.investor_id).where(
            DocumentMaterialInvestor.document_id == existing.id,
        )))
        if investors != ({investor_id} if investor_id else set()):
            continue
        open_verified(settings, existing, action="复用")
        audit(session, actor, manager_id, "document.upload_reused", existing.id)
        return existing, True
    doc = archive(session, settings, manager_id, filename, content, "library" if library_upload else "upload", actor,
                  product_id, metadata={"save_only": True})
    timestamp = now()
    session.add(DocumentMaterial(
        document_id=doc.id, manager_id=manager_id, category="other", title=doc.filename,
        notes="", sensitivity=sensitivity,
        status="organized", organization_source="manual", confirmed_by=actor.id,
        confirmed_at=timestamp, created_at=timestamp, updated_at=timestamp, revision=1,
    ))
    session.flush()
    if product_id:
        session.add(DocumentMaterialProduct(manager_id=manager_id, document_id=doc.id,
                                           product_id=product_id, created_at=timestamp))
    if investor_id:
        session.add(DocumentMaterialInvestor(manager_id=manager_id, document_id=doc.id,
                                            investor_id=investor_id, created_at=timestamp))
    return doc, False
