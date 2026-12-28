"""Only explicitly filed originals appear in company and product folders."""

import os
import re
import tempfile
import zipfile
from collections import defaultdict
from urllib.parse import quote

from fastapi import Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import Field
from sqlalchemy import select
from starlette.background import BackgroundTask

from .account_opening import _allocate_path, _safe_component
from .models import LibraryEntry, LibraryInfo, Product
from .read_batch import DocumentAccessBatch
from .schemas import Strict
from .security import audit, require
from .simple_archive import save_original
from .storage import open_verified
from .valuations import lock_manager


class Location(Strict):
    product_id: str | None = Field(None, min_length=1, max_length=36)
    parent_id: str | None = Field(None, min_length=1, max_length=36)


class NewFolder(Location):
    name: str = Field(min_length=1, max_length=255)


class LinkFiles(Location):
    document_ids: list[str] = Field(min_length=1, max_length=100)


class Edit(Strict):
    revision: int = Field(ge=1)


class InfoFields(Strict):
    name: str = Field(min_length=1, max_length=120, pattern=r"^[^\r\n\x00]+$")
    value: str = Field(min_length=1, max_length=5000, pattern=r"^[^\x00]+$")


class InfoUpdate(InfoFields, Edit):
    pass


class InfoOrder(Strict):
    previous_ids: list[str] = Field(min_length=1)
    ordered_ids: list[str] = Field(min_length=1)


class Rename(Edit):
    name: str = Field(min_length=1, max_length=255)


class Move(Location, Edit):
    pass


class Download(Strict):
    entry_ids: list[str] = Field(min_length=1, max_length=100)


def _check_product(session, actor, manager_id, product_id):
    if product_id is None:
        return
    product = session.get(Product, product_id)
    if not product or product.manager_id != manager_id:
        raise HTTPException(404, "产品不存在或不属于当前管理人")
    require(session, actor, manager_id, "read", product_id)


def _siblings(session, manager_id, location):
    return session.scalars(select(LibraryEntry).where(
        LibraryEntry.manager_id == manager_id,
        LibraryEntry.product_id == location.product_id,
        LibraryEntry.parent_id == location.parent_id,
    )).all()


def _check_name(name, siblings):
    if name in {".", ".."} or re.search(r"[/\\\x00-\x1f]", name):
        raise HTTPException(422, "名称不能是路径或包含斜杠、换行")
    if any(item.name.casefold() == name.casefold() for item in siblings):
        raise HTTPException(409, "这里已有同名文件或文件夹，请换个名称")


def _add(session, actor, manager_id, location, name, document_id=None):
    entry = LibraryEntry(manager_id=manager_id, product_id=location.product_id, parent_id=location.parent_id,
                         name=name, document_id=document_id)
    session.add(entry)
    session.flush()
    audit(session, actor, manager_id, "library.added", entry.id,
          {"product_id": entry.product_id, "parent_id": entry.parent_id, "document_id": document_id, "name": name})
    return entry


def _link(session, actor, manager_id, location, documents):
    siblings = _siblings(session, manager_id, location)
    linked = {item.document_id for item in siblings}
    names = {item.name.casefold() for item in siblings}
    added = 0
    for doc in documents:
        if doc.id in linked:
            continue
        name = doc.filename.strip() or "未命名"
        stem, ext = os.path.splitext(name)
        index = 1
        while name.casefold() in names:
            index += 1
            suffix = f" ({index})" + ext[:240]
            name = stem[:255 - len(suffix)] + suffix
        _add(session, actor, manager_id, location, name, doc.id)
        names.add(name.casefold())
        linked.add(doc.id)
        added += 1
    return {"added": added}


def _descendants(session, entry):
    children = defaultdict(list)
    for item in session.scalars(select(LibraryEntry).where(
        LibraryEntry.manager_id == entry.manager_id, LibraryEntry.product_id == entry.product_id,
    )):
        children[item.parent_id].append(item)
    pending = [entry]
    while pending:
        for child in children[pending.pop().id]:
            yield child
            pending.append(child)


def register_library_routes(app, db, user, settings, get_document):
    path = "/api/managers/{manager_id}/library"

    def writer(manager_id: str, session=Depends(db, scope="function"), actor=Depends(user)):
        require(session, actor, manager_id, "archive")
        require(session, actor, manager_id, "write")
        # Serialize tree edits, including two simultaneous moves under each other
        # and inserts at a virtual root which has no folder row to lock.
        lock_manager(session, manager_id)
        return actor

    def destination(session, actor, manager_id, location):
        _check_product(session, actor, manager_id, location.product_id)
        if location.parent_id is not None:
            parent = session.get(LibraryEntry, location.parent_id)
            if (not parent or parent.manager_id != manager_id or parent.product_id != location.product_id
                    or parent.document_id is not None):
                raise HTTPException(409, "目标文件夹不存在或已移动，请刷新后重试")

    def editable(session, actor, manager_id, entry_id, revision):
        entry = session.get(LibraryEntry, entry_id)
        if not entry or entry.manager_id != manager_id:
            raise HTTPException(404, "文件或文件夹已移出")
        _check_product(session, actor, manager_id, entry.product_id)
        if entry.document_id:
            get_document(session, actor, entry.document_id)
        if entry.revision != revision:
            raise HTTPException(409, "文件或文件夹已变化，请刷新后重试")
        return entry

    def info_result(item):
        return {"id": item.id, "name": item.name, "value": item.value, "revision": item.revision}

    def info_to_edit(session, actor, manager_id, product_id, info_id, revision):
        _check_product(session, actor, manager_id, product_id)
        item = session.get(LibraryInfo, info_id)
        if not item or item.manager_id != manager_id or item.product_id != product_id:
            raise HTTPException(404, "当前资料夹中没有这条常用信息，请刷新后重试")
        if item.revision != revision:
            raise HTTPException(409, "这条常用信息已被修改，请刷新后重试")
        return item

    def audit_info(session, actor, item, action):
        # Keep free-form contact and account details out of the audit feed.
        audit(session, actor, item.manager_id, action, item.id,
              {"product_id": item.product_id, "revision": item.revision})

    def info_rows(session, manager_id, product_id):
        # Unsorted and newly added items follow the manually ordered ones in creation order.
        return session.scalars(select(LibraryInfo).where(
            LibraryInfo.manager_id == manager_id, LibraryInfo.product_id == product_id,
        ).order_by(LibraryInfo.position.asc().nulls_last(), LibraryInfo.created_at, LibraryInfo.id)).all()

    @app.get(path + "/info")
    def list_info(manager_id: str, product_id: str | None = None,
                  session=Depends(db, scope="function"), actor=Depends(user)):
        require(session, actor, manager_id, "archive")
        _check_product(session, actor, manager_id, product_id)
        return [info_result(item) for item in info_rows(session, manager_id, product_id)]

    @app.post(path + "/info", status_code=201)
    def create_info(manager_id: str, data: InfoFields, product_id: str | None = None,
                    session=Depends(db, scope="function"), actor=Depends(writer, scope="function")):
        _check_product(session, actor, manager_id, product_id)
        item = LibraryInfo(manager_id=manager_id, product_id=product_id, name=data.name, value=data.value)
        session.add(item)
        session.flush()
        audit_info(session, actor, item, "library.info_added")
        return info_result(item)

    @app.post(path + "/info/reorder")
    def reorder_info(manager_id: str, data: InfoOrder, product_id: str | None = None,
                     session=Depends(db, scope="function"), actor=Depends(writer, scope="function")):
        _check_product(session, actor, manager_id, product_id)
        items = info_rows(session, manager_id, product_id)
        if [item.id for item in items] != data.previous_ids:
            raise HTTPException(409, "常用信息列表已变化，请按最新列表重新排序")
        positions = {key: index for index, key in enumerate(data.ordered_ids)}
        if len(data.ordered_ids) != len(items) or positions.keys() != set(data.previous_ids):
            raise HTTPException(422, "排序必须且只能包含当前资料夹的全部常用信息，不能重复")
        if data.ordered_ids != data.previous_ids:
            for item in items:
                item.position = positions[item.id]
            audit(session, actor, manager_id, "library.info_reordered", product_id or manager_id,
                  {"product_id": product_id, "ordered_ids": data.ordered_ids})
        return {"ok": True}

    @app.put(path + "/info/{info_id}")
    def update_info(manager_id: str, info_id: str, data: InfoUpdate, product_id: str | None = None,
                    session=Depends(db, scope="function"), actor=Depends(writer, scope="function")):
        item = info_to_edit(session, actor, manager_id, product_id, info_id, data.revision)
        item.name, item.value = data.name, data.value
        item.revision += 1
        audit_info(session, actor, item, "library.info_updated")
        return info_result(item)

    @app.post(path + "/info/{info_id}/delete")
    def delete_info(manager_id: str, info_id: str, data: Edit, product_id: str | None = None,
                    session=Depends(db, scope="function"), actor=Depends(writer, scope="function")):
        item = info_to_edit(session, actor, manager_id, product_id, info_id, data.revision)
        audit_info(session, actor, item, "library.info_deleted")
        session.delete(item)
        return {"ok": True}

    @app.get(path)
    def listing(manager_id: str, product_id: str | None = None,
                session=Depends(db, scope="function"), actor=Depends(user)):
        require(session, actor, manager_id, "archive")
        _check_product(session, actor, manager_id, product_id)
        entries = session.scalars(select(LibraryEntry).where(
            LibraryEntry.manager_id == manager_id, LibraryEntry.product_id == product_id,
        ).order_by(LibraryEntry.created_at.desc(), LibraryEntry.id)).all()
        sources = DocumentAccessBatch(session, [item.document_id for item in entries if item.document_id])
        results = []
        for entry in entries:
            doc = None
            if entry.document_id:
                try:
                    doc = get_document(session, actor, entry.document_id, sources=sources)
                except HTTPException as exc:
                    if exc.status_code in (403, 404):
                        continue
                    raise
            results.append({"id": entry.id, "parent_id": entry.parent_id, "name": entry.name,
                            "document_id": entry.document_id, "filename": doc.filename if doc else None,
                            "size": doc.size if doc else None, "created_at": entry.created_at,
                            "revision": entry.revision})
        return results

    @app.post(path + "/folders", status_code=201)
    def create_folder(manager_id: str, data: NewFolder, session=Depends(db, scope="function"),
                      actor=Depends(writer, scope="function")):
        destination(session, actor, manager_id, data)
        _check_name(data.name, _siblings(session, manager_id, data))
        entry = _add(session, actor, manager_id, data, data.name)
        return {"id": entry.id}

    @app.post(path + "/upload", status_code=201)
    def upload(manager_id: str, product_id: str | None = Query(None, min_length=1, max_length=36),
               parent_id: str | None = Query(None, min_length=1, max_length=36),
               file: UploadFile = File(...), session=Depends(db, scope="function"),
               actor=Depends(writer, scope="function")):
        location = Location(product_id=product_id, parent_id=parent_id)
        destination(session, actor, manager_id, location)
        name = (file.filename or "附件").replace("\\", "/").rsplit("/", 1)[-1][:255] or "附件"
        doc, _ = save_original(session, settings, manager_id, name,
                               file.file.read(settings.max_upload + 1), actor, product_id, library_upload=True)
        get_document(session, actor, doc.id)
        return _link(session, actor, manager_id, location, [doc])

    @app.post(path + "/link")
    def link(manager_id: str, data: LinkFiles, session=Depends(db, scope="function"),
             actor=Depends(writer, scope="function")):
        destination(session, actor, manager_id, data)
        sources = DocumentAccessBatch(session, data.document_ids)
        documents = []
        for key in dict.fromkeys(data.document_ids):
            doc = get_document(session, actor, key, sources=sources)
            if doc.manager_id != manager_id:
                raise HTTPException(422, "文件不属于当前管理人")
            documents.append(doc)
        return _link(session, actor, manager_id, data, documents)

    @app.post(path + "/{entry_id}/rename")
    def rename(manager_id: str, entry_id: str, data: Rename, session=Depends(db, scope="function"),
               actor=Depends(writer, scope="function")):
        entry = editable(session, actor, manager_id, entry_id, data.revision)
        _check_name(data.name, [item for item in _siblings(session, manager_id, entry) if item.id != entry.id])
        audit(session, actor, manager_id, "library.renamed", entry.id, {"before": entry.name, "after": data.name})
        entry.name = data.name
        entry.revision += 1
        return {"ok": True}

    @app.post(path + "/{entry_id}/move")
    def move(manager_id: str, entry_id: str, data: Move, session=Depends(db, scope="function"),
             actor=Depends(writer, scope="function")):
        entry = editable(session, actor, manager_id, entry_id, data.revision)
        destination(session, actor, manager_id, data)
        if entry.product_id == data.product_id and entry.parent_id == data.parent_id:
            return {"ok": True}
        siblings = _siblings(session, manager_id, data)
        if entry.document_id and any(item.document_id == entry.document_id for item in siblings):
            raise HTTPException(409, "目标文件夹已有这份文件")
        _check_name(entry.name, siblings)
        if not entry.document_id:
            children = list(_descendants(session, entry))
            if data.parent_id == entry.id or any(child.id == data.parent_id for child in children):
                raise HTTPException(422, "不能移动到自身或下级文件夹")
            sources = DocumentAccessBatch(session, [child.document_id for child in children if child.document_id])
            for child in children:
                if child.document_id:
                    get_document(session, actor, child.document_id, sources=sources)
                child.product_id = data.product_id
                child.revision += 1
        audit(session, actor, manager_id, "library.moved", entry.id, {
            "from_product_id": entry.product_id, "from_parent_id": entry.parent_id,
            "product_id": data.product_id, "parent_id": data.parent_id,
        })
        entry.product_id, entry.parent_id = data.product_id, data.parent_id
        entry.revision += 1
        return {"ok": True}

    @app.post(path + "/{entry_id}/remove")
    def remove(manager_id: str, entry_id: str, data: Edit, session=Depends(db, scope="function"),
               actor=Depends(writer, scope="function")):
        entry = editable(session, actor, manager_id, entry_id, data.revision)
        if session.scalar(select(LibraryEntry.id).where(LibraryEntry.parent_id == entry.id).limit(1)):
            raise HTTPException(409, "文件夹内还有内容，请先移出其中的文件和子文件夹")
        audit(session, actor, manager_id, "library.removed", entry.id, {
            "name": entry.name, "document_id": entry.document_id,
            "product_id": entry.product_id, "parent_id": entry.parent_id,
        })
        session.delete(entry)
        return {"ok": True}

    @app.post(path + "/download")
    def download(manager_id: str, data: Download, session=Depends(db, scope="function"), actor=Depends(user)):
        require(session, actor, manager_id, "archive")
        require(session, actor, manager_id, "download")
        entries = session.scalars(select(LibraryEntry).where(
            LibraryEntry.id.in_(data.entry_ids), LibraryEntry.manager_id == manager_id,
            LibraryEntry.document_id.is_not(None),
        )).all()
        if len(entries) != len(set(data.entry_ids)):
            raise HTTPException(404, "部分文件已移出，请刷新后重试")
        for product_id in {entry.product_id for entry in entries}:
            _check_product(session, actor, manager_id, product_id)
        sources = DocumentAccessBatch(session, [item.document_id for item in entries])
        docs = [get_document(session, actor, item.document_id, sources=sources) for item in entries]
        if sum(doc.size for doc in docs) > 250 * 1024 * 1024:
            raise HTTPException(413, "所选文件超过 250 MiB，请分批下载")
        output = tempfile.TemporaryFile()
        used = set()
        try:
            with zipfile.ZipFile(output, "w") as archive:
                for doc in docs:
                    filename = _allocate_path(_safe_component(doc.filename, 255), used)
                    archive.write(open_verified(settings, doc, action="打包"), filename)
            output.seek(0)
        except Exception:
            output.close()
            raise
        audit(session, actor, manager_id, "library.downloaded", manager_id,
              {"document_ids": [doc.id for doc in docs]})
        return StreamingResponse(iter(lambda: output.read(1024 * 256), b""), media_type="application/zip",
                                 headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote('资料夹.zip')}"},
                                 background=BackgroundTask(output.close))
