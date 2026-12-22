import argparse
import logging
import signal
import threading
import time
from datetime import datetime, timezone

from sqlalchemy import or_, select

from .config import Settings
from .calendar_refresh import refresh_official_sources
from .db import connect, is_sqlite_busy, now
from .exceptions import resolve_issue
from .mail_classification import classify_pending_mail
from .mail_sync import sync_mailbox
from .models import Document, DocumentMaterial, Mailbox, MailItem, ParseJob
from .processing_progress import report_phase, tracked_worker
from .services import (
    process_document,
    task,
)

log = logging.getLogger("xuchuan.worker")
_reminders_refreshed = {}


def allowed_parse_documents():
    from .archive_extraction import package_condition
    from .valuations import candidates as valuation_candidates
    return select(Document.id).where(
        ~package_condition(),
        ~Document.id.in_(
            select(DocumentMaterial.document_id).where(
                DocumentMaterial.category != "nav_valuation"
            )
        ),
        or_(
            valuation_candidates(),
            Document.metadata_json["archive_document_id"].as_string().is_not(None),
            Document.parent_id.is_(None),
            Document.parent_id.in_(
                select(MailItem.document_id).where(
                    MailItem.category.in_(["nav_valuation", "virtual_nav"])
                )
            ),
        )
    )


def parse_one(factory, settings):
    job_id = None
    try:
        with factory.begin() as db:
            job = db.scalar(
                select(ParseJob)
                .where(
                    ParseJob.status == "queued",
                    or_(ParseJob.document_id.in_(allowed_parse_documents()),
                        ParseJob.result['manual_reparse']['pending'].as_boolean().is_(True)),
                )
                .order_by(ParseJob.updated_at)
                .with_for_update(skip_locked=True)
                .limit(1)
            )
            if not job:
                return False
            job_id = job.id
            document = db.get(Document, job.document_id)
            process_document(db, settings, document)
        return True
    except Exception as exc:
        if is_sqlite_busy(exc):
            # Leave the rolled-back job queued; a database lock is not bad input.
            raise
        # The raw archive was committed before this transaction; processing can be retried.
        log.error("Parse failed: job=%s exception=%s", job_id, type(exc).__name__)
        if job_id:
            with factory.begin() as db:
                job = db.scalar(
                    select(ParseJob).where(ParseJob.id == job_id).with_for_update()
                )
                if job.status == "queued":
                    job.status, job.updated_at = "review", now()
                    job.result = {
                        **({'manual_reparse': {**job.result['manual_reparse'], 'pending': False}} if (job.result or {}).get('manual_reparse') else {}),
                        "errors": [
                            {"reason": "解析事务失败，原件仍保留；请联系管理员或重试"}
                        ]
                    }
                    task(
                        db,
                        job.manager_id,
                        "parse",
                        f"parse:{job.document_id}",
                        {
                            "document_id": job.document_id,
                            "job_id": job.id,
                            **job.result,
                        },
                    )
        return bool(job_id)


@tracked_worker
def run_once(factory, settings, mail=False):
    parsed = 0
    if mail:
        report_phase("mail")
        with factory() as db:
            boxes = list(
                db.scalars(select(Mailbox.id).where(Mailbox.enabled.is_(True)))
            )
        for box_id in boxes:
            try:
                sync_mailbox(factory, settings, box_id)
            except Exception as exc:
                report_phase("mail")
                if is_sqlite_busy(exc):
                    # Do not try to write an error into the same locked database.
                    raise
                log.error(
                    "Mail sync failed: mailbox=%s exception=%s",
                    box_id,
                    type(exc).__name__,
                )
                with factory.begin() as db:
                    box = db.get(Mailbox, box_id)
                    box.error = f"同步失败（{type(exc).__name__}），请检查配置、网络及文件大小；原邮箱未修改"
                    task(
                        db,
                        box.manager_id,
                        "mailbox",
                        f"mailbox:{box.id}",
                        {"mailbox_id": box.id, "error": box.error},
                    )
            else:
                from .models import ExceptionTask

                with factory.begin() as db:
                    issue = db.scalar(
                        select(ExceptionTask).where(
                            ExceptionTask.dedup_key == f"mailbox:{box_id}"
                        )
                    )
                    if issue and issue.status != "resolved":
                        resolve_issue(
                            db,
                            issue,
                            {"via": "mail_sync_recovered"},
                            audit_action="exception.mail_recovered",
                        )
    # Older archives may predate mail routing. Classify them before any queued
    # attachment can be mistaken for a NAV candidate.
    report_phase("classification")
    classify_pending_mail(factory, settings)
    from .archive_extraction import run_extractions
    report_phase("extraction")
    run_extractions(factory, settings)
    from .valuations import run_valuation_imports
    report_phase("valuation")
    run_valuation_imports(factory, settings)
    from .position_imports import run_position_imports
    report_phase("position")
    run_position_imports(factory, settings)
    from .position_changes import run_position_change_checks
    report_phase("checks")
    run_position_change_checks(factory, settings)
    report_phase("parse")
    for _ in range(100):
        if not parse_one(factory, settings):
            break
        parsed += 1
    from .receipts import run_receipt_checks
    report_phase("checks")
    run_receipt_checks(factory)
    from .operation_rules import local_today, refresh_reminder_items
    if _reminders_refreshed.get(settings.database_url) != local_today():
        refresh_reminder_items(factory)
        _reminders_refreshed[settings.database_url] = local_today()
    if mail:
        refresh_official_sources(settings)
    return parsed


def start_report_worker(factory, settings, stop):
    from .weekly_reports.publication import report_loop

    thread = threading.Thread(target=report_loop, args=(factory, settings, stop),
                              daemon=True, name="report-worker")
    thread.start()
    return thread


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    parser.add_argument(
        "--mail",
        action="store_true",
        help="Only explicitly enabled mailboxes will connect",
    )
    args = parser.parse_args()
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    settings = Settings()
    _, factory = connect(settings.database_url)
    stop = threading.Event()
    next_mail = 0.0
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    reports = None if args.once else start_report_worker(factory, settings, stop)
    try:
        while not stop.is_set():
            sync_due = args.mail and time.monotonic() >= next_mail
            try:
                run_once(factory, settings, sync_due)
            except Exception as exc:
                if args.once or not is_sqlite_busy(exc):
                    raise
                log.warning("本机数据库暂时被占用，当前事务已回滚，10 秒后重试")
                stop.wait(10)
                continue
            if sync_due:
                next_mail = time.monotonic() + 60
            if args.once:
                from .weekly_reports.publication import process_one, schedule_due

                schedule_due(factory, datetime.now(timezone.utc))
                process_one(factory, settings)
                break
            # Upload parsing stays responsive even when mailbox polling is less frequent.
            stop.wait(10)
    finally:
        stop.set()
        if reports:
            reports.join(timeout=2)


if __name__ == "__main__":
    main()
