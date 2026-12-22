"""Read-only queue counters and best-effort worker telemetry on shared storage.

Telemetry deliberately lives outside business transactions: SQLite holds a write
lock while importing a file or mailbox. Atomic replacement lets the API observe
the worker without committing partially imported business data.
"""
import hashlib
import json
import logging
import os
import threading
from contextvars import ContextVar
from datetime import date, datetime, time, timedelta, timezone
from functools import wraps
from uuid import uuid4
from zoneinfo import ZoneInfo
from typing import Literal

from fastapi import Depends, Query
from sqlalchemy import func, literal, or_, select, union_all

from .db import now
from .models import ArchiveExtractionJob, Document, ExceptionTask, Mailbox, ParseJob, PositionImportJob, ValuationImport, ValuationSnapshot
from .read_batch import TaskReadBatch
from .security import require

log = logging.getLogger(__name__)
_current = ContextVar("worker_progress", default=None)
_worker_id = uuid4().hex
STALE_SECONDS = 45


def progress_directory(settings):
    key = hashlib.sha256(settings.database_url.encode()).hexdigest()[:16]
    return settings.storage / ".worker-progress" / key


class WorkerProgress:
    def __init__(self, settings):
        self.directory = progress_directory(settings)
        self.path = self.directory / f"{_worker_id}.json"
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.state = {"phase": "starting", "state": "running", "mail": None}
        self.warned = False

    def publish(self, **changes):
        with self.lock:
            self.state.update(changes)
            self.state["updated_at"] = now()
            temporary = self.path.with_suffix(".tmp")
            try:
                self.directory.mkdir(parents=True, exist_ok=True)
                temporary.write_text(json.dumps(self.state), encoding="utf-8")
                os.replace(temporary, self.path)
            except OSError:
                # Monitoring must never fail or roll back a business operation.
                if not self.warned:
                    log.warning("后台进度暂时无法写入共享存储")
                    self.warned = True

    def heartbeat(self):
        while not self.stop.wait(5):
            self.publish()

    def __enter__(self):
        self.token = _current.set(self)
        self.publish()
        self.thread = threading.Thread(target=self.heartbeat, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, kind, value, traceback):
        self.stop.set()
        self.thread.join(timeout=6)
        self.publish(state="error" if kind else "idle", phase="error" if kind else "idle", mail=None)
        _current.reset(self.token)


def tracked_worker(function):
    @wraps(function)
    def run(factory, settings, *args, **kwargs):
        with WorkerProgress(settings):
            return function(factory, settings, *args, **kwargs)
    return run


def report_phase(phase, *, mail=None):
    reporter = _current.get()
    if reporter:
        reporter.publish(phase=phase, mail=mail)


def mailbox_scope(box):
    # A changed account or sync range invalidates its previous inventory. Never
    # put credentials or account identifiers in the public progress response.
    configured = bool(box.host and box.username)
    identity = [box.manager_id, box.since, box.all_folders,
        box.host if configured else os.getenv(box.env_prefix + "_HOST"),
        box.username if configured else os.getenv(box.env_prefix + "_USER"),
        "INBOX" if configured else os.getenv(box.env_prefix + "_FOLDER", "INBOX")]
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest()


def save_mail_inventory(settings, mailbox_id, inventory):
    path = progress_directory(settings) / "mailboxes" / f"{mailbox_id}.json"
    temporary = path.with_suffix(f".{uuid4().hex}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(json.dumps(inventory), encoding="utf-8")
        os.replace(temporary, path)
    except OSError:
        log.warning("邮件总进度暂时无法写入共享存储")
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass


def valid_mail_inventory(value):
    return (isinstance(value, dict)
        and isinstance(value.get("scope"), str)
        and isinstance(value.get("updated_at"), str)
        and all(type(value.get(key)) is int and value[key] >= 0 for key in ("total", "parsed"))
        and value["parsed"] <= value["total"])


def mail_summary(settings, boxes, worker):
    total = parsed = scanned = 0
    stamps = []
    live = (worker.get("mail") or {}).get("overall") if worker["state"] == "running" else None
    for box in boxes:
        inventory = None
        try:
            inventory = json.loads((progress_directory(settings) / "mailboxes" / f"{box.id}.json").read_text())
        except (OSError, ValueError):
            pass
        if valid_mail_inventory(live) and live.get("mailbox_id") == box.id:
            inventory = live
        elif isinstance(inventory, dict) and inventory.get("last_sync") != box.last_sync:
            inventory = None
        if not valid_mail_inventory(inventory) or inventory["scope"] != mailbox_scope(box):
            continue
        total += inventory["total"]
        parsed += inventory["parsed"]
        scanned += 1
        stamps.append(inventory["updated_at"])
    return {"total": total if scanned == len(boxes) else None, "known_total": total,
        "parsed": parsed, "scanned_mailboxes": scanned, "pending_mailboxes": len(boxes) - scanned,
        "updated_at": min(stamps, default=None)}


def worker_snapshot(settings, manager_id, at):
    snapshots = []
    for path in progress_directory(settings).glob("*.json"):
        try:
            snapshot = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(snapshot, dict) or snapshot.get("state") not in {"running", "idle", "error"}:
                continue
            if not isinstance(snapshot.get("phase"), str) or (snapshot.get("mail") is not None and not isinstance(snapshot["mail"], dict)):
                continue
            mail = snapshot.get("mail")
            if mail is not None and (not {"manager_id", "processed", "total", "failed"} <= mail.keys()
                    or not isinstance(mail.get("manager_id"), str)
                    or any(type(mail.get(key)) is not int or mail[key] < 0 for key in ("processed", "failed"))
                    or (mail.get("total") is not None and (type(mail["total"]) is not int or mail["total"] < 0))):
                continue
            age = (at - datetime.fromisoformat(snapshot["updated_at"])).total_seconds()
            if 0 <= age <= STALE_SECONDS:
                snapshots.append(snapshot)
        except (OSError, ValueError, KeyError, TypeError):
            continue
    if not snapshots:
        return {"state": "unavailable", "phase": None, "updated_at": None, "mail": None}
    active = [item for item in snapshots if item["state"] == "running"]
    # Prefer this license's mailbox when several worker processes are active.
    own = [item for item in active if (item.get("mail") or {}).get("manager_id") == manager_id]
    selected = max(own or active or snapshots, key=lambda item: item["updated_at"])
    mail = selected.get("mail")
    if mail and mail.get("manager_id") != manager_id:
        mail = None
    return {"state": selected["state"], "phase": selected["phase"], "updated_at": selected["updated_at"],
        "mail": ({**{key: mail[key] for key in ("processed", "total", "failed")},
            **({"overall": mail["overall"]} if valid_mail_inventory(mail.get("overall")) else {})} if mail else None)}


def stage_definitions():
    return [
        ("extraction", "压缩包解压", ArchiveExtractionJob, ("queued",), ("succeeded",), ("needs_review",)),
        ("valuation", "估值导入", ValuationImport, ("queued",), ("succeeded",), ("needs_review",)),
        ("position", "持仓导入", PositionImportJob, ("queued", "retry_wait"), ("succeeded",), ("needs_review", "unsupported")),
        ("parse", "净值解析", ParseJob, ("queued", "processing"), ("completed",), ("review", "failed")),
    ]


def day_bounds(day):
    start = datetime.combine(day, time(), ZoneInfo("Asia/Shanghai")).astimezone(timezone.utc)
    return start.isoformat(), (start + timedelta(days=1)).isoformat()


def stage_query(model, manager_id, start, end, pending, *columns):
    query = select(*columns).where(model.manager_id == manager_id,
        or_(model.status.in_(pending), (model.updated_at >= start) & (model.updated_at < end)))
    if model is ParseJob:
        from .worker import allowed_parse_documents
        query = query.where(model.document_id.in_(allowed_parse_documents()))
        # Imports can write compatibility ParseJobs. Match the summary and drilldown.
        for other in (ValuationImport, PositionImportJob, ArchiveExtractionJob):
            query = query.where(~model.document_id.in_(select(other.document_id)))
    return query


def queue_summary(session, manager_id, at):
    local_day = at.astimezone(ZoneInfo("Asia/Shanghai")).date()
    start, end = day_bounds(local_day)
    stages = []
    for key, label, model, pending, success, review in stage_definitions():
        query = stage_query(model, manager_id, start, end, pending, model.status, func.count())
        counts = dict(session.execute(query.group_by(model.status)).all())
        stages.append({"key": key, "label": label,
            "pending": sum(counts.get(s, 0) for s in pending),
            "succeeded": sum(counts.get(s, 0) for s in success),
            "review": sum(counts.get(s, 0) for s in review),
            "retry_wait": counts.get("retry_wait", 0)})
    return str(local_day), stages


def register_processing_routes(app, db, user, settings, issue_row):
    @app.get("/api/managers/{manager_id}/processing-progress")
    def processing_progress(manager_id: str, actor=Depends(user), session=Depends(db, scope="function")):
        # Global counters include unassigned files and investor imports; product-
        # restricted and cross-license readers must not infer these quantities.
        require(session, actor, manager_id, "archive")
        require(session, actor, manager_id, "investor_read")
        at = datetime.now(timezone.utc)
        day, stages = queue_summary(session, manager_id, at)
        boxes = list(session.scalars(select(Mailbox).where(Mailbox.manager_id == manager_id, Mailbox.enabled.is_(True))))
        message_errors = session.scalar(select(func.count()).select_from(ExceptionTask).where(
            ExceptionTask.manager_id == manager_id, ExceptionTask.kind == "mailbox",
            ExceptionTask.dedup_key.startswith("mail-message:"), ExceptionTask.status != "resolved"))
        worker = worker_snapshot(settings, manager_id, at)
        overall = mail_summary(settings, boxes, worker)
        # The internal scope and mailbox identity are only used for aggregation.
        if worker.get("mail"):
            worker["mail"].pop("overall", None)
        return {"date": day, "updated_at": at.isoformat(), "stages": stages,
            "worker": worker, "mail_overall": overall,
            "mailboxes": {"enabled": len(boxes), "errors": sum(bool(box.error) for box in boxes), "message_errors": message_errors,
                "last_sync": max((box.last_sync for box in boxes if box.last_sync), default=None)}}


    @app.get("/api/managers/{manager_id}/processing-reviews")
    def processing_reviews(
        manager_id: str,
        stage: Literal["all", "extraction", "valuation", "position", "parse"] = "all",
        day: date | None = None,
        limit: int = Query(20, ge=1, le=50),
        offset: int = Query(0, ge=0),
        actor=Depends(user), session=Depends(db, scope="function"),
    ):
        require(session, actor, manager_id, "archive")
        require(session, actor, manager_id, "investor_read")
        day = day or datetime.now(ZoneInfo("Asia/Shanghai")).date()
        start, end = day_bounds(day)
        queries = []
        models = {}
        for key, label, model, _, _, review in stage_definitions():
            models[key] = model
            if stage not in ("all", key):
                continue
            queries.append(stage_query(model, manager_id, start, end, (),
                literal(key).label("stage"), literal(label).label("label"),
                model.document_id.label("document_id"), model.updated_at.label("updated_at"),
            ).where(model.status.in_(review)))
        sources = union_all(*queries).subquery()
        total = session.scalar(select(func.count()).select_from(sources))
        rows = session.execute(select(sources).order_by(sources.c.updated_at.desc(), sources.c.stage,
            sources.c.document_id).limit(limit).offset(offset)).mappings().all()
        # Load the current page only. An original may have different jobs in different stages.
        jobs = {}
        for stage_key, model in models.items():
            ids = [row["document_id"] for row in rows if row["stage"] == stage_key]
            if ids:
                for job in session.scalars(select(model).where(
                    model.manager_id == manager_id, model.document_id.in_(ids)
                )):
                    jobs[stage_key, job.document_id] = job
        snapshot_ids = [job.snapshot_id for job in jobs.values()
                        if isinstance(job, ValuationImport) and job.snapshot_id]
        snapshot_keys = {
            snapshot_id: f"valuation:{product_id}:{valuation_date}"
            for snapshot_id, product_id, valuation_date in session.execute(
                select(ValuationSnapshot.id, ValuationSnapshot.product_id, ValuationSnapshot.valuation_date)
                .where(ValuationSnapshot.manager_id == manager_id, ValuationSnapshot.id.in_(snapshot_ids))
            )
        } if snapshot_ids else {}
        prefixes = {"extraction": "archive-extraction:", "position": "investor_position_import:",
                    "parse": "parse:", "valuation": "parse:"}
        keys = {prefixes[key] + doc_id for key, doc_id in jobs} | set(snapshot_keys.values())
        related = {issue.dedup_key: issue for issue in session.scalars(select(ExceptionTask).where(
            ExceptionTask.manager_id == manager_id, ExceptionTask.dedup_key.in_(keys)
        ))} if keys else {}
        batch = TaskReadBatch(session, list(related.values()))
        names = dict(session.execute(select(Document.id, Document.filename).where(
            Document.manager_id == manager_id, Document.id.in_([row["document_id"] for row in rows])
        )).all()) if rows else {}
        items = []
        for row in rows:
            key, doc_id = row["stage"], row["document_id"]
            job = jobs.get((key, doc_id))
            if job is None or doc_id not in names:
                continue
            keys = [prefixes[key] + doc_id]
            if key == "valuation" and job.snapshot_id in snapshot_keys:
                keys.append(snapshot_keys[job.snapshot_id])
            issues = sorted((related[k] for k in keys if k in related),
                            key=lambda issue: (issue.created_at, issue.id))
            if row["stage"] == "parse":
                errors = (job.result or {}).get("errors", [])
                reason = next((error.get("reason") or error.get("message") for error in errors
                    if isinstance(error, dict) and (error.get("reason") or error.get("message"))), "解析结果需要核对")
            else:
                reason = (job.error_message if row["stage"] == "position" else job.error) or "处理结果需要核对"
            items.append({**row, "filename": names[doc_id], "reason": reason,
                "issues": [issue_row(session, issue, batch) for issue in issues],
                "handled": bool(issues) and all(issue.status == "resolved" for issue in issues)})
        from .archive_extraction import batch_retry_query, BATCH_RETRY_LIMIT
        retry_count = session.scalar(select(func.count()).select_from(
            batch_retry_query(manager_id, day).subquery())) if stage in ("all", "extraction") else 0
        return {"items": items, "total": total, "limit": limit, "offset": offset, "date": str(day),
                "extraction_retry_count": retry_count, "extraction_retry_limit": BATCH_RETRY_LIMIT}
