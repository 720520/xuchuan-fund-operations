"""Manager-scoped configuration and snapshot actions for the report desk."""

import hashlib
import io
import json
import re
import zipfile
from datetime import UTC, date, datetime
from typing import Literal
from uuid import UUID

from fastapi import Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import Field
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import load_only

from ..db import now
from ..models import Product, ShareClass
from ..security import audit, require, rights
from .models import PublicationArtifact as Artifact
from .models import PublicationJob as Job
from .models import (
    ReportIndex,
    ReportPlan,
    ReportSchedule,
)
from .policy import Plan, check_plan, current_plan, parse_series
from .publication import contents, data_row, enqueue, fresh, next_time
from .schemas import ReportModel


class SavePlan(ReportModel):
    revision: int = Field(ge=0)
    config: Plan


class Request(ReportModel):
    revision: int = Field(ge=1)
    report_date: date
    start_date: date | None = None
    shares: list[str] = Field(min_length=1, max_length=50)
    mode: Literal["batch", "singles", "classic", "focus", "summary", "management"]
    period: Literal["weekly", "monthly", "quarterly", "annual"] = "weekly"
    request_id: UUID


class Review(ReportModel):
    decision: Literal["approved", "rejected"]
    note: str = Field(min_length=1, max_length=1500)


Kind = Literal["png", "jpg", "pdf"]


class Bundle(ReportModel):
    ids: list[str] = Field(min_length=1, max_length=52)
    kind: Kind


def check_interval(start_date, report_date):
    if start_date and start_date > report_date:
        raise HTTPException(422, "开始日期不能晚于截止日期")


def register_publications(app, db, user, settings, product_query):
    actor_dep = Depends(user)
    session_dep = Depends(db, scope="function")
    file_dep = File(...)

    def visible(session, actor, manager_id):
        key = ("publication_visibility", actor.id, manager_id)
        if key in session.info:
            return session.info[key]
        products = product_query(session, actor, manager_id).with_only_columns(Product.id)
        allowed = select(ShareClass.id).where(ShareClass.product_id.in_(products))
        session.info[key] = set(session.scalars(allowed))
        return session.info[key]

    def check_access(session, actor, job):
        if not job:
            raise HTTPException(404, "找不到报表")
        if not set(job.shares) <= visible(session, actor, job.manager_id):
            raise HTTPException(403, "需要全部所含产品的查看权限")
        if job.layout == "management":
            require(session, actor, job.manager_id, "admin")

    def check_mode(session, actor, manager_id, plan, data):
        check_interval(data.start_date, data.report_date)
        if data.mode == "management" or (data.mode == "batch" and plan.oversight):
            require(session, actor, manager_id, "admin")
        if not set(data.shares) <= visible(session, actor, manager_id):
            raise HTTPException(403, "包含未授权份额")

    def info(j):
        return {
            key: getattr(j, key)
            for key in (
                "id",
                "title",
                "period",
                "layout",
                "start_date",
                "report_date",
                "batch_id",
                "state",
                "message",
                "created_at",
                "attempts",
                "review_note",
                "reviewed_by",
                "reviewed_at",
                "shares",
                "plan_revision",
            )
        }

    def get_plan(session, manager_id, revision):
        row = session.get(ReportSchedule, manager_id)
        if not row or row.revision != revision:
            raise HTTPException(409, "配置版本已变化，请重新加载")
        return current_plan(session, manager_id, revision)

    @app.get("/api/managers/{manager_id}/publication-plan")
    def plan(
        manager_id: str,
        revision: int | None = Query(None, ge=1),
        actor=actor_dep,
        session=session_dep,
    ):
        require(session, actor, manager_id, "write")
        schedule = session.get(ReportSchedule, manager_id)
        versions = session.execute(
            select(ReportPlan.revision, ReportPlan.created_at)
            .where(ReportPlan.manager_id == manager_id)
            .order_by(ReportPlan.revision.desc())
            .limit(100)
        )
        indices = session.execute(
            select(ReportIndex.id, ReportIndex.name, ReportIndex.source, ReportIndex.created_at)
            .where(ReportIndex.manager_id == manager_id)
            .order_by(ReportIndex.created_at.desc())
        )
        return {
            "config": current_plan(session, manager_id, revision).model_dump(mode="json"),
            "revision": schedule.revision if schedule else 0,
            "next_at": schedule.next_at if schedule else None,
            "versions": [dict(r._mapping) for r in versions],
            "indices": [dict(r._mapping) for r in indices],
            "admin": rights(session, actor, manager_id)["admin"],
        }

    @app.put("/api/managers/{manager_id}/publication-plan")
    def save(manager_id: str, data: SavePlan, actor=actor_dep, session=session_dep):
        require(session, actor, manager_id, "write")
        if data.config.oversight:
            require(session, actor, manager_id, "admin")
        check_plan(session, manager_id, data.config)
        revision = data.revision + 1
        due = next_time(data.config, datetime.now(UTC))
        try:
            with session.begin_nested():
                session.add(
                    ReportPlan(
                        manager_id=manager_id,
                        revision=revision,
                        created_by=actor.id,
                        config=data.config.model_dump(mode="json"),
                    )
                )
                session.flush()
                if data.revision:
                    changed = session.execute(
                        update(ReportSchedule)
                        .where(
                            ReportSchedule.manager_id == manager_id, ReportSchedule.revision == data.revision
                        )
                        .values(revision=revision, next_at=due)
                    )
                    if not changed.rowcount:
                        raise HTTPException(409, "配置已变化，请重新加载")
                else:
                    session.add(ReportSchedule(manager_id=manager_id, revision=revision, next_at=due))
                session.flush()
        except IntegrityError:
            raise HTTPException(409, "配置已变化，请重新加载") from None
        audit(
            session,
            actor,
            manager_id,
            "publication.configured",
            manager_id,
            {"revision": revision, "next_at": due},
        )
        return {"revision": revision, "next_at": due}

    @app.post("/api/managers/{manager_id}/publication-indices", status_code=201)
    def upload(
        manager_id: str,
        name: str = Form(..., max_length=80),
        source: str = Form(..., max_length=500),
        file: UploadFile = file_dep,
        actor=actor_dep,
        session=session_dep,
    ):
        require(session, actor, manager_id, "write")
        if not name.strip() or not source.strip():
            raise HTTPException(422, "请填写基准名称和数据来源")
        blob = file.file.read(2_000_001)
        series = parse_series(blob, file.filename or "")
        row = ReportIndex(
            manager_id=manager_id,
            name=name.strip(),
            source=source.strip(),
            points=series,
            created_by=actor.id,
        )
        session.add(row)
        session.flush()
        audit(
            session,
            actor,
            manager_id,
            "publication.index_imported",
            row.id,
            {"count": len(series), "sha256": hashlib.sha256(blob).hexdigest()},
        )
        return {"id": row.id, "count": len(series), "start": min(series), "end": max(series)}

    @app.get("/api/managers/{manager_id}/publication-data")
    def overview(
        manager_id: str,
        report_date: date,
        start_date: date | None = None,
        share_id: str | None = None,
        actor=actor_dep,
        session=session_dep,
    ):
        check_interval(start_date, report_date)
        query = (
            product_query(session, actor, manager_id)
            .join(ShareClass, ShareClass.product_id == Product.id)
            .where(Product.lifecycle_status != "archived", ShareClass.manager_id == manager_id)
            .add_columns(ShareClass)
            .order_by(Product.name, ShareClass.name, ShareClass.id)
        )
        if share_id is not None:
            query = query.where(ShareClass.id == share_id)
        pairs = session.execute(query).all()
        if share_id is not None and not pairs:
            raise HTTPException(404, "未找到可查看的份额")
        plan = current_plan(session, manager_id)
        order = {p.share_id: i for i, p in enumerate(plan.profiles)}
        pairs.sort(key=lambda pair: order.get(pair[1].id, len(order)))
        return {
            "items": [
                data_row(session, product, share, plan, report_date, start_date, detail=share_id is not None)
                for product, share in pairs
            ]
        }

    @app.post("/api/managers/{manager_id}/publication-preview")
    def preview(manager_id: str, data: Request, actor=actor_dep, session=session_dep):
        require(session, actor, manager_id, "write")
        plan = get_plan(session, manager_id, data.revision)
        check_mode(session, actor, manager_id, plan, data)
        if data.mode in ("batch", "singles"):
            raise HTTPException(422, "请选择单个模板预览")
        return contents(
            session,
            manager_id,
            plan,
            data.shares,
            data.mode,
            data.period,
            data.report_date,
            start_date=data.start_date,
        )

    @app.post("/api/managers/{manager_id}/publications", status_code=202)
    def generate(manager_id: str, data: Request, actor=actor_dep, session=session_dep):
        require(session, actor, manager_id, "write")
        plan = get_plan(session, manager_id, data.revision)
        check_mode(session, actor, manager_id, plan, data)
        try:
            with session.begin_nested():
                jobs = enqueue(
                    session,
                    manager_id,
                    actor,
                    data.revision,
                    plan,
                    data.report_date,
                    data.period,
                    data.mode,
                    data.shares,
                    str(data.request_id),
                    datetime.now(UTC),
                    start_date=data.start_date,
                )
        except IntegrityError:
            raise HTTPException(409, "该任务正在提交，请刷新任务列表") from None
        return {"items": [info(j) for j in jobs]}

    @app.get("/api/managers/{manager_id}/publications")
    def history(
        manager_id: str,
        offset: int = Query(0, ge=0),
        limit: int = Query(25, ge=1, le=100),
        actor=actor_dep,
        session=session_dep,
    ):
        scope = visible(session, actor, manager_id)
        permissions = rights(session, actor, manager_id)
        filters = [Job.manager_id == manager_id]
        if not permissions["admin"]:
            filters.append(Job.layout != "management")
        if not permissions["all_products"]:
            # Filter the complete set before counting or paging. No summary title/count leaks.
            options = session.execute(select(Job.id, Job.shares).where(*filters))
            filters.append(Job.id.in_([k for k, members in options if set(members) <= scope]))
        rows = session.scalars(
            select(Job).where(*filters).order_by(Job.created_at.desc(), Job.id).limit(limit).offset(offset)
        )
        total = session.scalar(select(func.count()).select_from(Job).where(*filters))
        return {"items": [info(j) for j in rows], "total": total}

    @app.get("/api/publications/{job_id}")
    def detail(job_id: str, actor=actor_dep, session=session_dep):
        job = session.get(Job, job_id)
        check_access(session, actor, job)
        artifact = session.get(Artifact, job.id)
        changed = None
        if artifact:
            try:
                changed = not fresh(session, job, artifact.snapshot)
            except HTTPException:
                changed = True
        return {**info(job), "snapshot": artifact.snapshot if artifact else None, "source_changed": changed}

    @app.post("/api/publications/{job_id}/retry")
    def retry(job_id: str, actor=actor_dep, session=session_dep):
        job = session.get(Job, job_id)
        check_access(session, actor, job)
        require(session, actor, job.manager_id, "write")
        get_plan(session, job.manager_id, job.plan_revision)
        changed = session.execute(
            update(Job)
            .where(Job.id == job.id, Job.state.in_(["failed", "waiting"]))
            .values(next_at=now(), attempts=0, state="queued", message="")
        )
        if not changed.rowcount:
            raise HTTPException(409, "仅等待数据或失败时可以重试")
        audit(session, actor, job.manager_id, "publication.retried", job.id)
        return info(job)

    @app.post("/api/publications/{job_id}/review")
    def review(job_id: str, data: Review, actor=actor_dep, session=session_dep):
        job = session.get(Job, job_id)
        check_access(session, actor, job)
        require(session, actor, job.manager_id, "write")
        if job.state != "ready" or not data.note.strip():
            raise HTTPException(409, "需要待复核的报表和复核依据")
        if data.decision == "approved":
            artifact = session.get(Artifact, job_id)
            if not fresh(session, job, artifact.snapshot) or artifact.snapshot["publication"]["issues"]:
                raise HTTPException(409, "数据或配置有变动或存在待补资料，请核实并重新生成")
        changed = session.execute(
            update(Job)
            .where(Job.id == job_id, Job.state == "ready")
            .values(
                state=data.decision, reviewed_by=actor.id, reviewed_at=now(), review_note=data.note.strip()
            )
        )
        if not changed.rowcount:
            raise HTTPException(409, "该份报表已复核")
        audit(session, actor, job.manager_id, f"publication.{data.decision}", job.id, {"note": data.note})
        return info(job)

    def file_for(session, actor, job, kind):
        check_access(session, actor, job)
        require(session, actor, job.manager_id, "download")
        artifact = session.get(Artifact, job.id, options=(load_only(Artifact.storage_id, Artifact.manifest),))
        if not artifact:
            raise HTTPException(409, "报表尚未生成")
        path = settings.storage.resolve() / "publications" / artifact.storage_id / f"report.{kind}"
        if (
            not path.is_file()
            or hashlib.sha256(path.read_bytes()).hexdigest() != artifact.manifest["files"][kind]["sha256"]
        ):
            raise HTTPException(409, "文件缺失或校验不一致，请重新生成")
        audit(
            session,
            actor,
            job.manager_id,
            "publication.downloaded",
            job.id,
            {"format": kind, "state": job.state},
        )
        return path, artifact.manifest

    def filename(job, kind):
        title = re.sub(r"[^a-zA-Z0-9一-鿿_-]+", "-", job.title)[:48].strip("-")
        prefix = f"{job.start_date}至" if job.start_date else ""
        return f"{prefix}{job.report_date}-{title}-{job.id[:8]}-内部核对.{kind}"

    @app.get("/api/publications/{job_id}/files/{kind}")
    def download(job_id: str, kind: Kind, actor=actor_dep, session=session_dep):
        job = session.get(Job, job_id)
        return FileResponse(file_for(session, actor, job, kind)[0], filename=filename(job, kind))

    @app.post("/api/publication-bundle")
    def bundle(data: Bundle, actor=actor_dep, session=session_dep):
        buf = io.BytesIO()
        total = 0
        contents = []
        scope = None
        with zipfile.ZipFile(buf, "w") as archive:
            for job_id in dict.fromkeys(data.ids):
                job = session.get(Job, job_id)
                path, manifest = file_for(session, actor, job, data.kind)
                if scope and scope != job.manager_id:
                    raise HTTPException(422, "请选择同一管理人的报表")
                scope = job.manager_id
                total += path.stat().st_size
                if total > 100 * 1024 * 1024:
                    raise HTTPException(422, "文件合计超过 100 MB，请分批下载")
                name = filename(job, data.kind)
                archive.write(path, name)
                contents.append(
                    {
                        "filename": name,
                        "job_id": job.id,
                        "report_date": job.report_date,
                        "start_date": job.start_date,
                        "batch": job.batch_id,
                        "layout": job.layout,
                        "period": job.period,
                        "state": job.state,
                        "revision": job.plan_revision,
                        "shares": manifest.get("shares", job.shares),
                        "sha256": manifest["files"][data.kind]["sha256"],
                    }
                )
            archive.writestr("manifest.json", json.dumps(contents, ensure_ascii=False, indent=2))
        return Response(buf.getvalue(), media_type="application/zip")
