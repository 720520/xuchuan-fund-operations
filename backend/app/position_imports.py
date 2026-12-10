"""Bounded, durable holding imports. Lock order: manager, then import job.

Processing holds both locks until the file transaction commits. There is no
committed running state: a killed process rolls back its facts and releases the
claim, so another worker can safely retry without a lease or stale worker write.
"""
from datetime import datetime, timedelta
import errno
import logging
from zipfile import BadZipFile

from fastapi import Depends, HTTPException, Query
from openpyxl.utils.exceptions import InvalidFileException
from pydantic import BaseModel, Field
from sqlalchemy import exists, or_, select, func
from sqlalchemy.exc import DBAPIError, TimeoutError as PoolTimeout

from .db import now
from .exceptions import resolve_issue
from .models import (
    AuditEvent, Document, DocumentMaterial, ExceptionTask, Investor,
    InvestorPositionSnapshot, MailItem, Manager, PositionImportJob, Product,
)
from .security import audit, require
from .position_parser import POSITION_STATEMENT_TERMS
from .storage import read_verified

log = logging.getLogger(__name__)

STATES = {"queued", "retry_wait", "succeeded", "needs_review", "unsupported"}
RETRY_DELAYS = (60, 300)


def source_allowed(session, document, *, sources=None):
    """Holding statements have their own routing category; respect manual stops."""
    pending, seen = [document], set()
    get = sources.get if sources is not None else session.get
    while pending:
        doc = pending.pop()
        if not doc or doc.id in seen:
            continue
        seen.add(doc.id)
        material = get(DocumentMaterial, doc.id)
        if material and material.organization_source == "manual" and material.category != "subscription_redemption":
            return False
        mail = (sources.mail_for_document(doc.id) if sources is not None else
                session.scalar(select(MailItem).where(MailItem.document_id == doc.id)))
        if mail and (mail.classification_source or "").startswith("manual") and (
                mail.handling_mode == "archive" or mail.category != "investor_redemption"):
            return False
        for parent in {doc.parent_id, (doc.metadata_json or {}).get("archive_document_id")} - {None}:
            pending.append(get(Document, parent))
    return True


def position_candidates(job):
    return [row["candidate"] for row in (job.rows or [])
            if row.get("status") == "error" and row.get("error_code") == "product_not_found"
            and isinstance(row.get("candidate"), dict)]


def queue_retry(session, job, actor=None, *, product_id=None):
    # Keep successful row outcomes and attempt history; retry only unresolved rows.
    job.status, job.attempts, job.next_retry_at = "queued", 0, None
    job.retry_round += 1
    job.completed_at = None
    job.error_code, job.error_message = None, ""
    job.updated_at, job.revision = now(), job.revision + 1
    audit(session, actor, job.manager_id, "position_import.retry_requested", job.id, {
        "document_id": job.document_id, "retry_round": job.retry_round, "revision": job.revision,
        **({"product_id": product_id, "via": "product_confirmed"} if product_id else {}),
    })


def requeue_product_positions(session, actor, product, get_document):
    from .product_candidates import matches_product
    from .security import rights
    if actor and not rights(session, actor, product.manager_id)["investor_write"]:
        return []
    documents = []
    for job in session.scalars(select(PositionImportJob).where(
            PositionImportJob.manager_id == product.manager_id,
            PositionImportJob.status == "needs_review").with_for_update()):
        if not any(matches_product(session, job, c, product) for c in position_candidates(job)):
            continue
        try:
            document = get_document(session, actor, job.document_id)
        except HTTPException as exc:
            if exc.status_code == 403:
                continue
            raise
        if (document.product_id and document.product_id != product.id) or not source_allowed(session, document):
            continue
        queue_retry(session, job, actor, product_id=product.id)
        documents.append(document.id)
    return documents


def lock_position_manager(session, manager_id, *, skip_locked=False):
    return session.scalar(select(Manager).where(Manager.id == manager_id)
                          .with_for_update(skip_locked=skip_locked))


def _legacy_state(session, document):
    material = session.get(DocumentMaterial, document.id)
    if not (material and material.organization_source == "automatic"
            and material.material_type == "position_statement"):
        return None
    evidence = session.scalar(select(AuditEvent).where(
        AuditEvent.manager_id == document.manager_id,
        AuditEvent.action == "investor_position_statement.imported",
        AuditEvent.object_id == document.id,
    ).order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc()).limit(1))
    snapshot_ids = list(session.scalars(select(InvestorPositionSnapshot.id).where(
        InvestorPositionSnapshot.source_document_id == document.id)))
    detail = evidence.details if evidence and isinstance(evidence.details, dict) else {}
    verified = bool(evidence and isinstance(detail, dict)
                    and all(isinstance(detail.get(key), int) for key in
                            ("imported_rows", "duplicate_rows", "issue_rows"))
                    and detail["imported_rows"] == len(snapshot_ids))
    summary = {key: detail.get(key, 0) for key in
               ("imported_rows", "duplicate_rows", "issue_rows")}
    summary.update(legacy=True, legacy_verified=verified,
                   legacy_snapshot_ids=snapshot_ids)
    if verified and detail["issue_rows"] == 0 and detail["imported_rows"] + detail["duplicate_rows"] > 0:
        return "succeeded", summary, None, ""
    return "needs_review", summary, "legacy_review", "历史导入结果需核对；已存在的快照不会自动重放"


def undiscovered_positions():
    return select(Document, MailItem).join(
        MailItem, MailItem.document_id == Document.parent_id,
    ).where(
        Document.filename.ilike("%.xlsx"),
        or_(*(column.contains(term) for column in (MailItem.title, Document.filename)
              for term in POSITION_STATEMENT_TERMS)),
        ~exists(select(PositionImportJob.id).where(PositionImportJob.document_id == Document.id)),
    )


def discover_position_jobs(session, limit=50):
    """Anti-join *before* limit: handled originals never occupy the next batch."""
    candidates = list(session.execute(undiscovered_positions()
        .order_by(Document.received_at, Document.id).limit(min(limit, 50))))
    created = 0
    for document, mail in candidates:
        if not lock_position_manager(session, document.manager_id, skip_locked=True):
            continue
        # Another discovery transaction may have committed while acquiring the lock.
        if session.scalar(select(PositionImportJob.id).where(PositionImportJob.document_id == document.id)):
            continue
        legacy = _legacy_state(session, document)
        status, summary, code, message = legacy or ("queued", {"imported_rows": 0, "duplicate_rows": 0, "issue_rows": 0}, None, "")
        job = PositionImportJob(manager_id=document.manager_id, document_id=document.id,
            source_mail_item_id=mail.id, status=status, summary=summary,
            error_code=code, error_message=message,
            completed_at=now() if status == "succeeded" else None)
        session.add(job)
        session.flush()
        created += 1
    return created


def due_job_ids(session, limit=50, at=None):
    at = at or now()
    return list(session.scalars(select(PositionImportJob.id).where(or_(
        PositionImportJob.status == "queued",
        (PositionImportJob.status == "retry_wait") & (PositionImportJob.next_retry_at <= at),
    )).order_by(func.coalesce(PositionImportJob.next_retry_at, PositionImportJob.created_at),
               PositionImportJob.created_at, PositionImportJob.id).limit(min(limit, 50))))


def _restore_legacy_rows(session, job, records):
    """Bind old successful rows to evidence; ambiguity stops instead of replaying."""
    if not job.summary.get("legacy") or job.rows:
        return job.rows
    if not job.summary.get("legacy_verified"):
        raise ValueError("legacy_unverified")
    snapshots = list(session.scalars(select(InvestorPositionSnapshot).where(
        InvestorPositionSnapshot.source_document_id == job.document_id)))
    outcomes, matched = [], set()
    from .services import _base_product_name, _clean_cell, _position_share_name
    from .models import ShareClass
    for record in records:
        if record.get("error_code"):
            continue
        matches = []
        for snapshot in snapshots:
            investor = session.get(Investor, snapshot.investor_id)
            product = session.get(Product, snapshot.product_id)
            share = session.get(ShareClass, snapshot.share_id) if snapshot.share_id else None
            if (snapshot.as_of_date == record["as_of_date"] and snapshot.units == record["units"]
                    and _clean_cell(investor.display_name) == _clean_cell(record["investor_name"])
                    and (product.code == record["product_code"] or
                         _base_product_name(product.name) == _base_product_name(record["product_name"]))
                    and share and share.name == _position_share_name(record)):
                matches.append(snapshot)
        if len(matches) == 1:
            snapshot = matches[0]
            matched.add(snapshot.id)
            outcomes.append({"row_number": record["row_number"], "status": "imported",
                             "snapshot_id": snapshot.id, "error_code": None, "message": "历史成功行已接续"})
        elif len(matches) > 1:
            raise ValueError("legacy_unverified")
    if matched != {value.id for value in snapshots}:
        raise ValueError("legacy_unverified")
    return outcomes


def process_position_job(session, settings, job_id, *, at=None):
    from .services import _position_rows, import_position_rows, task
    timestamp = at or now()
    identity = session.execute(select(PositionImportJob.manager_id).where(PositionImportJob.id == job_id)).first()
    if not identity or not lock_position_manager(session, identity.manager_id, skip_locked=True):
        return None
    job = session.scalar(select(PositionImportJob).where(PositionImportJob.id == job_id)
                         .with_for_update().execution_options(populate_existing=True))
    if not job or job.status not in {"queued", "retry_wait"}:
        return None
    if job.status == "retry_wait" and (not job.next_retry_at or job.next_retry_at > timestamp):
        return None
    job.attempts += 1
    job.total_attempts += 1
    job.last_attempt_at = timestamp
    job.next_retry_at = None
    job.completed_at = None
    job.error_code, job.error_message = None, ""
    document, mail = session.get(Document, job.document_id), session.get(MailItem, job.source_mail_item_id)
    try:
        # Savepoint keeps the attempt result even when the entire file rolls back.
        with session.begin_nested():
            if not source_allowed(session, document):
                job.status, job.error_code = "needs_review", "source_stopped"
                job.error_message = "来源已按人工决定停止处理，请先核对分类"
                _finish_attempt(session, job, timestamp)
                return job
            content = read_verified(settings, document, action="解析")
            records = _position_rows(content)
            if records is None:
                job.status, job.error_code = "unsupported", "unsupported_headers"
                job.error_message = "未找到受支持的持仓表头，原件已保留"
            elif not records:
                job.status, job.error_code = "needs_review", "empty_statement"
                job.error_message = "持仓表没有数据行，请核对原件"
            else:
                previous = _restore_legacy_rows(session, job, records)
                summary, outcomes = import_position_rows(session, settings, document, mail, records, previous)
                job.summary, job.rows = summary, outcomes
                job.status = "needs_review" if summary["issue_rows"] else "succeeded"
                if summary["issue_rows"]:
                    job.error_code, job.error_message = "row_errors", "部分行需核对；成功行已保留，重试仅处理未成功行"
    except (BadZipFile, InvalidFileException, ValueError) as exc:
        job.status = "needs_review"
        job.error_code = str(exc) if str(exc) in {"manager_has_no_member", "legacy_unverified"} else "invalid_workbook"
        job.error_message = {"legacy_unverified": "历史成功记录无法完整对应原件，请人工核对，未重放历史数据",
                             "manager_has_no_member": "牌照下缺少成员账号，请先完善成员"}.get(job.error_code, "附件格式或内容无效，请核对原件")
    except Exception as exc:
        _set_failure(job, exc, timestamp)
    _finish_attempt(session, job, timestamp)
    session.flush()
    return job


def _set_failure(job, exc, timestamp):
    """Only a known transient failure earns an automatic retry."""
    sqlstate = getattr(getattr(exc, "orig", None), "sqlstate", "") or ""
    transient = (isinstance(exc, (TimeoutError, ConnectionError, PoolTimeout))
                 or isinstance(exc, OSError) and exc.errno in {errno.ETIMEDOUT, errno.EAGAIN, errno.ECONNRESET, errno.ECONNREFUSED}
                 or isinstance(exc, DBAPIError) and (exc.connection_invalidated or sqlstate.startswith("08") or sqlstate in {"40001", "40P01"}))
    if isinstance(exc, HTTPException):
        code, message = "original_unavailable", "原件缺失、存储路径或完整性校验异常，请核对原件后重试"
    elif isinstance(exc, (FileNotFoundError, PermissionError)):
        code, message = "original_unavailable", "原件暂不可访问，请核对原件及存储权限"
    elif transient:
        code, message = "temporary_failure", "存储或数据库暂时不可用，已保留原件和已提交结果"
    else:
        code, message = "unexpected_failure", "导入发生未分类异常，请联系管理员核对后重试"
    job.status = "retry_wait" if transient and job.attempts < 3 else "needs_review"
    job.error_code, job.error_message = code, message
    job.next_retry_at = ((datetime.fromisoformat(timestamp) + timedelta(seconds=RETRY_DELAYS[job.attempts - 1])).isoformat()
                         if job.status == "retry_wait" else None)
    log.warning("Position import failed: job=%s category=%s exception=%s", job.id, code, type(exc).__name__)


def _finish_attempt(session, job, timestamp):
    from .services import task
    if job.status == "succeeded":
        job.completed_at = timestamp
        issue = session.scalar(select(ExceptionTask).where(ExceptionTask.dedup_key == f"investor_position_import:{job.document_id}"))
        if issue and issue.status != "resolved":
            resolve_issue(session, issue, {"via": "position_import_job", "job_id": job.id})
        # Legacy row issues used shared keys. Only resolve this original's import
        # issues after all rows succeed; unrelated position-difference tasks stay.
        for related in session.scalars(select(ExceptionTask).where(
            ExceptionTask.manager_id == job.manager_id,
            ExceptionTask.kind == "investor_share", ExceptionTask.status != "resolved",
        )):
            payload = related.payload or {}
            if (payload.get("document_id") == job.document_id and payload.get("reason") in {
                "product_not_found", "investor_name_ambiguous", "same_day_position_conflict",
                "position_statement_unreadable", "manager_has_no_member",
            }):
                resolve_issue(session, related, {"via": "position_import_job", "job_id": job.id})
    elif job.status in {"needs_review", "unsupported"}:
        task(session, job.manager_id, "investor_share", f"investor_position_import:{job.document_id}", {
            "document_id": job.document_id, "source_mail_item_id": job.source_mail_item_id,
            "position_import_job_id": job.id, "reason": job.error_code, "message": job.error_message,
        })
    job.updated_at, job.revision = timestamp, job.revision + 1
    job.attempt_history = [*job.attempt_history, {
        "retry_round": job.retry_round, "attempt": job.attempts, "at": timestamp,
        "status": job.status, "error_code": job.error_code, "summary": job.summary,
    }]
    audit(session, None, job.manager_id, "position_import.attempted", job.id, {
        "document_id": job.document_id, "status": job.status, "retry_round": job.retry_round,
        "attempt": job.attempts, "error_code": job.error_code, "summary": job.summary,
    })


def run_position_imports(factory, settings):
    with factory.begin() as session:
        discover_position_jobs(session, limit=50)
    with factory() as session:
        ids = due_job_ids(session, limit=50)
    processed = 0
    for job_id in ids:
        previous_revision = None
        try:
            with factory.begin() as session:
                previous_revision = session.scalar(select(PositionImportJob.revision).where(PositionImportJob.id == job_id))
                processed += process_position_job(session, settings, job_id) is not None
        except Exception as exc:
            # A disconnect/commit failure can invalidate the whole transaction,
            # including its savepoint. Record the rollback using a fresh session.
            log.warning("Position file transaction rolled back: job=%s exception=%s", job_id, type(exc).__name__)
            try:
                with factory.begin() as session:
                    manager_id = session.scalar(select(PositionImportJob.manager_id).where(PositionImportJob.id == job_id))
                    if not manager_id or not lock_position_manager(session, manager_id, skip_locked=True):
                        continue
                    job = session.scalar(select(PositionImportJob).where(PositionImportJob.id == job_id).with_for_update())
                    # Also handles an ambiguous commit: a committed attempt has
                    # advanced its revision, and must not be counted twice.
                    if not job or job.revision != previous_revision or job.status not in {"queued", "retry_wait"}:
                        continue
                    timestamp = now()
                    job.attempts += 1
                    job.total_attempts += 1
                    job.last_attempt_at = timestamp
                    job.completed_at = None
                    _set_failure(job, exc, timestamp)
                    _finish_attempt(session, job, timestamp)
                    processed += 1
            except Exception as failure:
                log.error("Position failure could not be persisted: job=%s exception=%s", job_id, type(failure).__name__)
    return processed


class PositionImportRetry(BaseModel):
    revision: int = Field(ge=1)


def register_position_import_routes(app, db, user, get_document):
    def access(session, actor, job, *, write=False):
        if not job:
            raise HTTPException(404, "持仓导入任务不存在")
        require(session, actor, job.manager_id, "investor_write" if write else "investor_read")
        require(session, actor, job.manager_id, "write" if write else "archive")
        return get_document(session, actor, job.document_id)

    def result(session, actor, job, *, detail=False):
        document = access(session, actor, job)
        values = {column.name: getattr(job, column.name) for column in job.__table__.columns
                  if column.name not in {"rows", "attempt_history"}}
        values["filename"] = document.filename
        if detail:
            values.update(rows=job.rows, attempt_history=job.attempt_history)
        return values

    @app.get("/api/managers/{manager_id}/position-import-jobs")
    def list_jobs(manager_id: str, status: str = "", document_id: str = "",
                  limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0),
                  session=Depends(db, scope="function"), actor=Depends(user)):
        require(session, actor, manager_id, "investor_read")
        require(session, actor, manager_id, "archive")
        if status and status not in STATES:
            raise HTTPException(422, "任务状态无效")
        query = select(PositionImportJob).where(PositionImportJob.manager_id == manager_id)
        if status:
            query = query.where(PositionImportJob.status == status)
        if document_id:
            query = query.where(PositionImportJob.document_id == document_id)
        visible = []
        for job in session.scalars(query.order_by(PositionImportJob.updated_at.desc(), PositionImportJob.id.desc())):
            try:
                access(session, actor, job)
            except HTTPException as exc:
                if exc.status_code not in {403, 404}:
                    raise
                continue
            visible.append(job)
        return {"items": [result(session, actor, job) for job in visible[offset:offset + limit]],
                "total": len(visible), "limit": limit, "offset": offset}

    @app.get("/api/position-import-jobs/{job_id}")
    def detail(job_id: str, session=Depends(db, scope="function"), actor=Depends(user)):
        job = session.get(PositionImportJob, job_id)
        access(session, actor, job)
        return result(session, actor, job, detail=True)

    @app.post("/api/position-import-jobs/{job_id}/retry")
    def retry(job_id: str, data: PositionImportRetry, session=Depends(db, scope="function"), actor=Depends(user)):
        identity = session.get(PositionImportJob, job_id)
        access(session, actor, identity, write=True)
        lock_position_manager(session, identity.manager_id)
        job = session.scalar(select(PositionImportJob).where(PositionImportJob.id == job_id)
                             .with_for_update().execution_options(populate_existing=True))
        access(session, actor, job, write=True)
        if job.revision != data.revision:
            raise HTTPException(409, "任务已变化，请刷新后重试")
        if job.status not in {"needs_review", "unsupported"}:
            raise HTTPException(409, "仅待核对或不支持的任务可人工重试")
        queue_retry(session, job, actor)
        session.flush()
        return result(session, actor, job, detail=True)
