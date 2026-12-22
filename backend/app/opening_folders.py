"""Opening packages assembled directly from saved originals."""
import csv
import hashlib
import io
import os
import tempfile
import zipfile
from collections import defaultdict
from pathlib import Path
from urllib.parse import quote

from fastapi import Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import select

from . import schemas as S
from .account_opening import _allocate_path, _safe_component
from .db import now, uid
from .material_bulk import _csv_safe
from .models import OpeningFolder, OpeningFolderExport, Product
from .read_batch import DocumentAccessBatch
from .security import audit, require
from .simple_archive import save_original
from .storage import open_verified, read_verified


def register_opening_folder_routes(app, db, user, settings, get_document):
    def documents(session, actor, manager_id, ids, *, sources=None):
        result = []
        for document_id in dict.fromkeys(ids):
            doc = get_document(session, actor, document_id, sources=sources)
            if doc.manager_id != manager_id:
                raise HTTPException(422, "文件不属于当前牌照")
            result.append(doc)
        return result

    def access(session, actor, folder_id, *, write=False):
        query = select(OpeningFolder).where(OpeningFolder.id == folder_id)
        folder = session.scalar(query.with_for_update() if write else query)
        if not folder:
            raise HTTPException(404, "开户资料夹不存在")
        require(session, actor, folder.manager_id, "write" if write else "archive", folder.product_id)
        documents(session, actor, folder.manager_id, folder.document_ids)
        return folder

    def export_result(record):
        return {"id": record.id, "filename": record.filename, "created_at": record.created_at,
                "item_count": len(record.manifest_json["items"]),
                "download_url": f"/opening-folder-exports/{record.id}/download"}

    def result(session, actor, folder, *, sources=None, exports=None):
        docs = documents(session, actor, folder.manager_id, folder.document_ids, sources=sources)
        product = (sources or session).get(Product, folder.product_id)
        if exports is None:
            exports = session.scalars(select(OpeningFolderExport).where(
                OpeningFolderExport.folder_id == folder.id).order_by(OpeningFolderExport.created_at.desc()))
        # Historical exports can contain documents removed from today's selection.
        visible_exports = []
        for record in exports:
            try:
                documents(session, actor, folder.manager_id,
                          [item["document_id"] for item in record.manifest_json["items"]], sources=sources)
            except HTTPException as error:
                if error.status_code in {403, 404}:
                    continue
                raise
            visible_exports.append(export_result(record))
        return {"id": folder.id, "product_id": folder.product_id, "product_name": product.name,
                "title": folder.title, "notes": folder.notes, "revision": folder.revision,
                "updated_at": folder.updated_at, "document_ids": folder.document_ids,
                "documents": [{"id": doc.id, "filename": doc.filename} for doc in docs],
                "exports": visible_exports}

    @app.get("/api/managers/{manager_id}/opening-folders")
    def list_folders(manager_id: str, session=Depends(db, scope="function"), actor=Depends(user)):
        require(session, actor, manager_id, "archive")
        folders = list(session.scalars(select(OpeningFolder).where(
            OpeningFolder.manager_id == manager_id).order_by(OpeningFolder.updated_at.desc(), OpeningFolder.id)))
        if not folders:
            return []
        exports = defaultdict(list)
        document_ids = {key for folder in folders for key in folder.document_ids}
        for record in session.scalars(select(OpeningFolderExport).where(
            OpeningFolderExport.manager_id == manager_id).order_by(OpeningFolderExport.created_at.desc())):
            exports[record.folder_id].append(record)
            document_ids.update(item["document_id"] for item in record.manifest_json["items"])
        sources = DocumentAccessBatch(session, document_ids)
        sources.load(Product, (folder.product_id for folder in folders))
        rows = []
        for folder in folders:
            try:
                require(session, actor, folder.manager_id, "archive", folder.product_id)
                rows.append(result(session, actor, folder, sources=sources, exports=exports[folder.id]))
            except HTTPException as error:
                if error.status_code not in {403, 404}:
                    raise
        return rows

    @app.post("/api/managers/{manager_id}/opening-folders", status_code=201)
    def create_folder(manager_id: str, data: S.OpeningFolderCreate, session=Depends(db, scope="function"), actor=Depends(user)):
        require(session, actor, manager_id, "write", data.product_id)
        require(session, actor, manager_id, "archive")
        product = session.get(Product, data.product_id)
        if not product or product.manager_id != manager_id:
            raise HTTPException(422, "产品不存在或不属于当前牌照")
        docs = documents(session, actor, manager_id, data.document_ids)
        folder = OpeningFolder(manager_id=manager_id, product_id=product.id,
                               title=data.title.strip() or "开户资料", notes=data.notes,
                               document_ids=[doc.id for doc in docs], created_by=actor.id)
        session.add(folder); session.flush()
        audit(session, actor, manager_id, "opening_folder.created", folder.id,
              {"product_id": product.id, "document_ids": folder.document_ids})
        return result(session, actor, folder)

    @app.put("/api/opening-folders/{folder_id}")
    def update_folder(folder_id: str, data: S.OpeningFolderUpdate, session=Depends(db, scope="function"), actor=Depends(user)):
        folder = access(session, actor, folder_id, write=True)
        if folder.revision != data.revision:
            raise HTTPException(409, "资料夹已变化，请刷新后重试")
        docs = documents(session, actor, folder.manager_id, data.document_ids)
        before = list(folder.document_ids)
        folder.title, folder.notes = data.title.strip() or "开户资料", data.notes
        folder.document_ids = [doc.id for doc in docs]
        folder.revision += 1; folder.updated_at = now()
        audit(session, actor, folder.manager_id, "opening_folder.updated", folder.id,
              {"before_document_ids": before, "document_ids": folder.document_ids,
               "revision": folder.revision, "title": folder.title, "notes": folder.notes})
        session.flush()
        return result(session, actor, folder)

    @app.post("/api/opening-folders/{folder_id}/upload", status_code=201)
    async def upload(folder_id: str, file: UploadFile = File(...), session=Depends(db, scope="function"), actor=Depends(user)):
        # Read before acquiring the row lock; saving the original and attaching it
        # then happen in the same transaction, with no separate association step.
        content = await file.read(settings.max_upload + 1)
        await file.close()
        folder = access(session, actor, folder_id, write=True)
        doc, duplicate = save_original(session, settings, folder.manager_id,
                                       file.filename or "附件", content, actor, folder.product_id)
        if doc.id not in folder.document_ids:
            if len(folder.document_ids) >= 100:
                raise HTTPException(422, "每个资料夹最多保存 100 份文件")
            folder.document_ids = [*folder.document_ids, doc.id]
            folder.revision += 1; folder.updated_at = now()
            audit(session, actor, folder.manager_id, "opening_folder.file_added", folder.id,
                  {"document_id": doc.id, "revision": folder.revision})
        return {"id": doc.id, "duplicate": duplicate}

    @app.post("/api/opening-folders/{folder_id}/exports", status_code=201)
    def export_folder(folder_id: str, data: S.OpeningFolderExportCreate, session=Depends(db, scope="function"), actor=Depends(user)):
        folder = access(session, actor, folder_id, write=True)
        require(session, actor, folder.manager_id, "download")
        if folder.revision != data.revision:
            raise HTTPException(409, "资料夹已变化，请刷新后重试")
        docs = documents(session, actor, folder.manager_id, folder.document_ids)
        if not docs:
            raise HTTPException(422, "请先添加文件；空资料夹已保留，可稍后补充")
        # Bound memory used to build a ZIP even when originals came from IMAP.
        if sum(doc.size for doc in docs) > 250 * 1024 * 1024:
            raise HTTPException(413, "资料包超过 250 MiB，请分为多个资料夹")
        export_id = uid()
        directory = settings.storage / folder.manager_id / "opening-folder-exports"
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / f"{export_id}.zip"
        descriptor, temporary = tempfile.mkstemp(prefix="building-", suffix=".zip", dir=directory)
        os.close(descriptor)
        rows, used = [], {"文件清单.csv"}
        try:
            with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                for doc in docs:
                    output_path = _allocate_path(_safe_component(doc.filename), used)
                    archive.writestr(output_path, read_verified(settings, doc, subject="开户资料原件", action="打包"))
                    rows.append({"document_id": doc.id, "filename": doc.filename,
                                 "output_path": output_path, "sha256": doc.sha256, "size": doc.size})
                stream = io.StringIO()
                writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
                writer.writeheader()
                writer.writerows([{k: _csv_safe(v) for k, v in row.items()} for row in rows])
                archive.writestr("文件清单.csv", "\ufeff" + stream.getvalue())
            os.replace(temporary, target)
            target.chmod(0o440)
        except Exception:
            Path(temporary).unlink(missing_ok=True)
            raise
        record = OpeningFolderExport(id=export_id, manager_id=folder.manager_id, folder_id=folder.id,
            folder_revision=folder.revision, filename=f"{_safe_component(folder.title)}.zip",
            storage_key=str(target.relative_to(settings.storage)), sha256=hashlib.sha256(target.read_bytes()).hexdigest(),
            size=target.stat().st_size, manifest_json={"items": rows, "notes": folder.notes}, created_by=actor.id)
        session.add(record); session.flush()
        audit(session, actor, folder.manager_id, "opening_folder.exported", record.id,
              {"folder_id": folder.id, "revision": folder.revision, "document_ids": folder.document_ids})
        return export_result(record)

    @app.get("/api/opening-folder-exports/{export_id}/download")
    def download(export_id: str, session=Depends(db, scope="function"), actor=Depends(user)):
        record = session.get(OpeningFolderExport, export_id)
        if not record:
            raise HTTPException(404, "资料包不存在")
        folder = session.get(OpeningFolder, record.folder_id)
        require(session, actor, record.manager_id, "archive", folder.product_id)
        require(session, actor, record.manager_id, "download")
        documents(session, actor, record.manager_id, [row["document_id"] for row in record.manifest_json["items"]])
        path = open_verified(settings, record, subject="开户资料包", action="下载")
        audit(session, actor, record.manager_id, "opening_folder.downloaded", record.id)
        return FileResponse(path, media_type="application/zip", headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(record.filename)}"})
