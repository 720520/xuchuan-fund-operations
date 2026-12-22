import hashlib
import io
import re
import zipfile
import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Literal

from fastapi import Depends, HTTPException, Query
from fastapi.responses import FileResponse, Response
from sqlalchemy import select, update, func
from sqlalchemy.exc import IntegrityError
from pydantic import Field

from ..db import now, uid
from ..models import Product, Manager
from ..security import require, audit
from .models import WeeklyReportDraft as Draft, WeeklyReportVersion as Version, WeeklyReportExport as Export, WeeklyReportCreation as Creation
from .designer import register_designer_routes
from .metric_routes import register_metric_routes
from .metrics import metric_values, validate_bindings
from .schemas import ReportModel
from .editor import CreateDraft, SaveDraft, RevisionRequest, observations, initial_content, build_snapshot, apply_editorial, EditorialContent

ROOT = Path(__file__).resolve().parents[3]


def render_export(snapshot, destination):
    """Bounded local subprocess; snapshot text is JSON, never shell/HTML code."""
    command = [os.getenv("REPORT_NODE", "node"), str(ROOT / "scripts/weekly_reports/export.mjs"), str(destination)]
    try:
        result = subprocess.run(command, input=json.dumps(snapshot, ensure_ascii=False), text=True,
                                capture_output=True, timeout=90, check=False, cwd=ROOT)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise HTTPException(503, "导出服务未就绪或超时，草稿已保留；请检查浏览器与字体配置") from exc
    if result.returncode:
        if "Snapshot too large" in result.stderr or "REPORT_TOO_LONG" in result.stderr:
            raise HTTPException(422,"报表长度超过渲染限制，请减少重点展示的份额或分批生成")
        if "CANVAS_CONTENT_OVERFLOW" in result.stderr:
            raise HTTPException(422, "画布文字或数据卡片超出边框，请增大元素尺寸或缩小字号后重新导出")
        # Details remain in local server logs, never expose paths or snapshot data to users.
        import logging
        logging.getLogger(__name__).error("Weekly export failed: %s", result.stderr[-2000:])
        raise HTTPException(503, "导出失败，草稿已保留；请检查浏览器、字体与报告构建文件")
    return json.loads((destination / "manifest.json").read_text())


class BundleRequest(ReportModel):
    export_ids: list[str] = Field(min_length=1, max_length=50)
    kind: Literal["png", "jpg", "pdf"] = "pdf"


def register_weekly_report_routes(app, db, user, settings, product_query, get_product):
    from .publication_routes import register_publications
    register_publications(app, db, user, settings, product_query)
    register_designer_routes(app, db, user, get_product)
    register_metric_routes(app, db, user, get_product)
    def access(session, actor, draft_id, write=False):
        draft = session.get(Draft, draft_id)
        if not draft:
            raise HTTPException(404, "周报草稿不存在")
        product = get_product(session, actor, draft.product_id)
        if write:
            require(session, actor, draft.manager_id, "write", draft.product_id)
        return draft, product

    def version(session, draft, revision=None):
        record = session.get(Version, (draft.id, revision or draft.revision))
        if not record:
            raise HTTPException(404, "周报版本不存在")
        return record

    def payload(session, draft, product, record):
        _, rows, fingerprint = observations(session, product, draft.share_id, draft.report_date)
        _, metrics_fingerprint = metric_values(session, product, draft.share_id, draft.report_date, rows)
        return {"id": draft.id, "product_id": draft.product_id, "share_id": draft.share_id,
                "report_date": draft.report_date, "revision": record.revision, "latest_revision": draft.revision,
                "content": record.content, "snapshot": record.snapshot, "created_at": record.created_at,
                "source_changed": fingerprint != record.snapshot["provenance"]["fingerprint"] or metrics_fingerprint != record.snapshot["provenance"].get("metrics_fingerprint")}

    @app.get("/api/managers/{manager_id}/weekly-reports")
    def listing(manager_id: str, limit: int = Query(30, ge=1, le=100), offset: int = Query(0, ge=0), actor=Depends(user), session=Depends(db, scope="function")):
        allowed = product_query(session, actor, manager_id).with_only_columns(Product.id)
        conditions = [Draft.manager_id == manager_id, Draft.product_id.in_(allowed)]
        rows = session.execute(
            select(Draft, Version.content["title"].as_string())
            .join(Version, (Version.draft_id == Draft.id) & (Version.revision == Draft.revision))
            .where(*conditions).order_by(Draft.updated_at.desc(), Draft.id).offset(offset).limit(limit)
        ).all()
        return {"total": session.scalar(select(func.count()).select_from(Draft).where(*conditions)), "items": [
            {"id": d.id, "product_id": d.product_id, "title": title,
             "report_date": d.report_date, "revision": d.revision, "updated_at": d.updated_at} for d, title in rows]}

    @app.post("/api/managers/{manager_id}/weekly-reports", status_code=201)
    def create(manager_id: str, data: CreateDraft, actor=Depends(user), session=Depends(db, scope="function")):
        product = get_product(session, actor, data.product_id)
        if product.manager_id != manager_id:
            raise HTTPException(422, "产品不属于当前管理人")
        require(session, actor, manager_id, "write", product.id)
        if product.lifecycle_status == "archived":
            raise HTTPException(422, "归档产品不能新建周报")
        fingerprint = hashlib.sha256(data.model_dump_json(exclude={'request_id'}).encode()).hexdigest()

        def reused():
            record = session.get(Creation, data.request_id) if data.request_id else None
            if not record:
                return None
            if record.owner_id != actor.id or record.manager_id != manager_id or record.payload_hash != fingerprint:
                raise HTTPException(409, "生成请求已用于其他内容，请重新发起")
            prior, prior_product = access(session, actor, record.draft_id, True)
            return payload(session, prior, prior_product, version(session, prior))

        existing = reused()
        if existing:
            return existing
        try:
            with session.begin_nested():
                content = initial_content(product, session.get(Manager, manager_id), data.template, session=session, share_id=data.share_id)
                if data.canvas:
                    content.layout_mode = 'canvas'; content.canvas = data.canvas
                snapshot = build_snapshot(session, product, data.share_id, data.report_date.isoformat(), content)
                draft = Draft(manager_id=manager_id, product_id=product.id, share_id=data.share_id, report_date=data.report_date.isoformat())
                session.add(draft); session.flush()
                record = Version(draft_id=draft.id, revision=1, snapshot=snapshot, content=content.model_dump(), created_by=actor.id)
                session.add(record)
                if data.request_id:
                    session.add(Creation(request_id=data.request_id, owner_id=actor.id, manager_id=manager_id, draft_id=draft.id, payload_hash=fingerprint))
                session.flush()
                audit(session, actor, manager_id, "weekly_report.created", draft.id, {"revision": 1, "share_id": data.share_id})
        except IntegrityError:
            existing = reused()
            if existing:
                return existing
            raise
        return payload(session, draft, product, record)

    @app.get("/api/weekly-reports/{draft_id}")
    def detail(draft_id: str, revision: int | None = Query(None, ge=1), actor=Depends(user), session=Depends(db, scope="function")):
        draft, product = access(session, actor, draft_id)
        return payload(session, draft, product, version(session, draft, revision))

    @app.get("/api/weekly-reports/{draft_id}/versions")
    def history(draft_id: str, actor=Depends(user), session=Depends(db, scope="function")):
        draft, _ = access(session, actor, draft_id)
        return [{"revision": r.revision, "created_at": r.created_at} for r in session.scalars(
            select(Version).where(Version.draft_id == draft.id).order_by(Version.revision.desc()).limit(100))]

    def save(session, actor, draft, product, expected, content, refresh=False):
        validate_bindings(session, product.manager_id, content.canvas)
        prior = version(session, draft)
        snapshot = (build_snapshot(session, product, draft.share_id, draft.report_date, content) if refresh else apply_editorial(prior.snapshot, content))
        changed = session.execute(update(Draft).where(Draft.id == draft.id, Draft.revision == expected).values(revision=expected + 1, updated_at=now()))
        if changed.rowcount != 1:
            raise HTTPException(409, "草稿已被其他人修改；当前编辑仍保留，请重新打开最新版后合并")
        record = Version(draft_id=draft.id, revision=expected + 1, snapshot=snapshot, content=content.model_dump(), created_by=actor.id)
        session.add(record); session.flush(); session.refresh(draft)
        audit(session, actor, draft.manager_id, "weekly_report.refreshed" if refresh else "weekly_report.saved", draft.id, {"revision": draft.revision})
        return payload(session, draft, product, record)

    @app.put("/api/weekly-reports/{draft_id}")
    def edit(draft_id: str, data: SaveDraft, actor=Depends(user), session=Depends(db, scope="function")):
        draft, product = access(session, actor, draft_id, True)
        return save(session, actor, draft, product, data.revision, data.content)

    @app.post("/api/weekly-reports/{draft_id}/refresh")
    def refresh(draft_id: str, data: RevisionRequest, actor=Depends(user), session=Depends(db, scope="function")):
        draft, product = access(session, actor, draft_id, True)
        return save(session, actor, draft, product, data.revision, EditorialContent.model_validate(version(session, draft).content), True)

    @app.post("/api/weekly-reports/{draft_id}/exports", status_code=201)
    def export(draft_id: str, data: RevisionRequest, actor=Depends(user), session=Depends(db, scope="function")):
        draft, product = access(session, actor, draft_id)
        require(session, actor, draft.manager_id, "download")
        record = version(session, draft, data.revision)
        export_id = uid()
        directory = settings.storage.resolve() / "weekly-reports" / export_id
        directory.mkdir(parents=True, exist_ok=False)
        try:
            manifest = render_export({**record.snapshot, "saved_revision": record.revision}, directory)
            for kind in ("png", "jpg", "pdf"):
                file = directory / f"report.{kind}"
                if not file.is_file() or hashlib.sha256(file.read_bytes()).hexdigest() != manifest["files"][kind]["sha256"]:
                    raise HTTPException(503, "导出文件校验失败，请重试")
            record_export = Export(id=export_id, draft_id=draft.id, revision=record.revision, manifest=manifest, created_by=actor.id)
            session.add(record_export); session.flush()
        except Exception:
            shutil.rmtree(directory, ignore_errors=True)
            raise
        audit(session, actor, draft.manager_id, "weekly_report.exported", export_id, {"draft_id": draft.id, "revision": record.revision})
        return {"id": export_id, "revision": record.revision, "files": {k: f"/weekly-report-exports/{export_id}/{k}" for k in ("png", "jpg", "pdf")}}

    @app.get("/api/weekly-report-exports/{export_id}/{kind}")
    def download(export_id: str, kind: Literal["png", "jpg", "pdf"], actor=Depends(user), session=Depends(db, scope="function")):
        record = session.get(Export, export_id)
        if not record:
            raise HTTPException(404, "导出记录不存在")
        draft, product = access(session, actor, record.draft_id)
        require(session, actor, draft.manager_id, "download")
        file = settings.storage.resolve() / "weekly-reports" / record.id / f"report.{kind}"
        if not file.is_file() or hashlib.sha256(file.read_bytes()).hexdigest() != record.manifest["files"][kind]["sha256"]:
            raise HTTPException(409, "导出文件缺失或校验不一致，请重新导出")
        audit(session, actor, draft.manager_id, "weekly_report.downloaded", record.id, {"format": kind, "revision": record.revision})
        return FileResponse(file, filename=f"{product.code}-{draft.report_date}-v{record.revision}-内部草稿.{kind}", media_type={"png": "image/png", "jpg": "image/jpeg", "pdf": "application/pdf"}[kind])

    @app.post("/api/weekly-report-bundle")
    def bundle(data: BundleRequest, actor=Depends(user), session=Depends(db, scope="function")):
        entries = []; total = 0
        for export_id in dict.fromkeys(data.export_ids):
            record = session.get(Export, export_id)
            if not record:
                raise HTTPException(404, "导出记录不存在")
            draft, product = access(session, actor, record.draft_id)
            require(session, actor, draft.manager_id, "download")
            path = settings.storage.resolve() / "weekly-reports" / record.id / f"report.{data.kind}"
            if not path.is_file():
                raise HTTPException(409, "导出文件缺失，请重新导出")
            size = path.stat().st_size
            total += size
            if total > 100 * 1024 * 1024:
                raise HTTPException(422, "打包文件超过100MB，请分批下载")
            blob = path.read_bytes()
            if hashlib.sha256(blob).hexdigest() != record.manifest["files"][data.kind]["sha256"]:
                raise HTTPException(409, "导出文件校验不一致，请重新导出")
            safe_code = re.sub(r'[^\w.-]', '_', product.code)[:60]
            entries.append((f"{safe_code}-{draft.report_date}-v{record.revision}-{record.id}.{data.kind}", blob))
            audit(session, actor, draft.manager_id, "weekly_report.downloaded", record.id, {"format": data.kind, "bundle": True})
        output = io.BytesIO()
        with zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED) as archive:
            for name, blob in entries:
                archive.writestr(name, blob)
        return Response(output.getvalue(), media_type='application/zip', headers={'Content-Disposition': 'attachment; filename="weekly-reports.zip"'})
