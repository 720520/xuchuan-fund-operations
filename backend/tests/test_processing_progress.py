from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import json

import pytest

from app.models import ArchiveExtractionJob, Document, ExceptionTask, Mailbox, MailItem, ParseJob, PositionImportJob, ValuationImport, ValuationSnapshot
from app.processing_progress import (
    WorkerProgress, mail_summary, mailbox_scope, progress_directory, queue_summary, report_phase, save_mail_inventory, worker_snapshot,
)
from app.worker import run_once
from conftest import login, product


def document(db, manager_id, filename="nav.csv"):
    doc = Document(manager_id=manager_id, filename=filename, sha256=uuid4().hex * 2,
        storage_key="test-only", size=1, media_type="text/csv", source="upload")
    db.add(doc)
    db.flush()
    return doc


def test_counts_use_shanghai_day_keep_old_pending_and_deduplicate_imports(env):
    app, _, ids = env
    at = datetime(2026, 11, 16, 1, tzinfo=timezone.utc)
    today = "2026-11-15T16:00:00+00:00"  # Midnight in Shanghai.
    yesterday = "2026-11-15T15:59:59+00:00"
    with app.state.factory.begin() as db:
        for manager, status, stamp in [
            ("a", "completed", today), ("a", "review", today),
            ("a", "queued", yesterday), ("a", "completed", yesterday),
            ("a", "skipped", today), ("b", "completed", today),
        ]:
            doc = document(db, ids[manager])
            db.add(ParseJob(manager_id=doc.manager_id, document_id=doc.id, status=status, updated_at=stamp))
        valuation = document(db, ids["a"])
        db.add(ValuationImport(manager_id=ids["a"], document_id=valuation.id, status="succeeded", updated_at=today))
        db.add(ParseJob(manager_id=ids["a"], document_id=valuation.id, status="completed", updated_at=today))
        package = document(db, ids["a"], "example.zip")
        db.add(ArchiveExtractionJob(manager_id=ids["a"], document_id=package.id, status="needs_review", updated_at=today))
        db.add(ParseJob(manager_id=ids["a"], document_id=package.id, status="queued", updated_at=today))
        source = document(db, ids["a"], "mail.eml")
        mail = MailItem(manager_id=ids["a"], document_id=source.id, category="investor_redemption", title="测试", handling_mode="receipt")
        db.add(mail)
        db.flush()
        position = document(db, ids["a"])
        db.add(PositionImportJob(manager_id=ids["a"], document_id=position.id, source_mail_item_id=mail.id,
            status="retry_wait", updated_at=yesterday))
    with app.state.factory() as db:
        day, stages = queue_summary(db, ids["a"], at)
    rows = {row["key"]: row for row in stages}
    assert day == "2026-11-16"
    assert (rows["parse"]["succeeded"], rows["parse"]["review"], rows["parse"]["pending"]) == (1, 1, 1)
    assert rows["valuation"]["succeeded"] == 1
    assert rows["extraction"]["review"] == 1
    assert rows["position"]["pending"] == rows["position"]["retry_wait"] == 1


def test_progress_requires_license_and_sensitive_archive_access(env):
    app, client, ids = env
    path = f"/api/managers/{ids['a']}/processing-progress"
    assert client.get(path).status_code == 401
    login(client)
    product(client, ids["a"])
    response = client.get(path)
    assert response.status_code == 200
    assert response.json()["worker"]["state"] == "unavailable"
    assert all(row["pending"] == 0 for row in response.json()["stages"])
    for user in ("fund", "otherops", "outsider"):
        login(client, user)
        assert client.get(path).status_code == 403
    login(client, "colleague")
    assert client.get(path).status_code == 200


def test_heartbeat_mail_scope_stale_and_broken_snapshots(env):
    app, client, ids = env
    settings = app.state.settings
    with WorkerProgress(settings):
        report_phase("mail", mail={"manager_id": ids["a"], "processed": 3, "total": 10, "failed": 1})
        at = datetime.now(timezone.utc)
        own = worker_snapshot(settings, ids["a"], at)
        assert own["state"] == "running"
        assert own["mail"] == {"processed": 3, "total": 10, "failed": 1}
        assert worker_snapshot(settings, ids["b"], at)["mail"] is None
        # A separate authenticated HTTP request sees telemetry before business commit.
        login(client)
        assert client.get(f"/api/managers/{ids['a']}/processing-progress").json()["worker"]["mail"]["processed"] == 3
    assert worker_snapshot(settings, ids["a"], datetime.now(timezone.utc))["state"] == "idle"
    assert worker_snapshot(settings, ids["a"], at + timedelta(seconds=60))["state"] == "unavailable"
    (progress_directory(settings) / "broken.json").write_text("{partial")
    (progress_directory(settings) / "incomplete.json").write_text(json.dumps({
        "updated_at": (at + timedelta(seconds=60)).isoformat(), "state": "running", "phase": "mail",
        "mail": {"manager_id": ids["a"], "processed": 0, "failed": 0},
    }))
    assert worker_snapshot(settings, ids["a"], at + timedelta(seconds=60))["state"] == "unavailable"


def test_telemetry_failure_does_not_stop_business_and_records_worker_error(env, monkeypatch):
    app, _, ids = env
    settings = app.state.settings
    with pytest.raises(RuntimeError, match="business failure"):
        with WorkerProgress(settings):
            raise RuntimeError("business failure")
    assert worker_snapshot(settings, ids["a"], datetime.now(timezone.utc))["state"] == "error"
    original = Path.write_text
    def fail_telemetry(path, *args, **kwargs):
        if ".worker-progress" in path.parts:
            raise OSError("test storage unavailable")
        return original(path, *args, **kwargs)
    monkeypatch.setattr(Path, "write_text", fail_telemetry)
    assert run_once(app.state.factory, settings) == 0


def test_real_upload_transitions_from_pending_to_completed(env):
    app, client, ids = env
    login(client)
    product(client, ids["a"])
    path = f"/api/managers/{ids['a']}/processing-progress"
    response = client.post(f"/api/managers/{ids['a']}/documents",
        files={"file": ("nav.csv", "产品代码,份额类别,估值日期,单位净值\nF001,A,2026-08-28,1.1234\n".encode(), "text/csv")})
    assert response.status_code == 201
    before = next(row for row in client.get(path).json()["stages"] if row["key"] == "parse")
    assert before["pending"] == 1
    run_once(app.state.factory, app.state.settings)
    result = client.get(path).json()
    after = next(row for row in result["stages"] if row["key"] == "parse")
    assert after["pending"] == 0 and after["succeeded"] == 1
    assert result["worker"]["state"] == "idle"


def test_mail_message_failure_stays_visible_after_worker_finishes(env):
    app, client, ids = env
    login(client)
    with app.state.factory.begin() as db:
        for manager, status, key in [("a", "open", "1"), ("a", "resolved", "2"), ("b", "open", "3")]:
            db.add(ExceptionTask(manager_id=ids[manager], kind="mailbox", status=status, dedup_key=f"mail-message:{key}"))
    run_once(app.state.factory, app.state.settings)
    result = client.get(f"/api/managers/{ids['a']}/processing-progress").json()
    assert result["worker"]["state"] == "idle"
    assert result["mailboxes"]["message_errors"] == 1


def test_mail_overall_aggregates_enabled_scope_and_handles_missing_inventory(env):
    app, client, ids = env
    login(client)
    settings = app.state.settings
    with app.state.factory.begin() as db:
        boxes = []
        for index, (manager, enabled) in enumerate([("a", True), ("a", True), ("a", False), ("b", True)]):
            box = Mailbox(manager_id=ids[manager], label="Test", env_prefix=f"TEST_{index}",
                since="2026-01-01", enabled=enabled)
            db.add(box)
            db.flush()
            boxes.append(box)
        first, second = boxes[:2]
        for box in (first, *boxes[2:]):
            save_mail_inventory(settings, box.id, {"scope": mailbox_scope(box), "total": 150,
                "parsed": 100, "last_sync": None, "updated_at": "2026-12-04T00:00:00+00:00"})
        path = f"/api/managers/{ids['a']}/processing-progress"
        # Call the aggregation directly before this transaction commits.
        result = mail_summary(settings, boxes[:2], {"state": "idle"})
        assert result["total"] is None and result["known_total"] == 150
        assert result["parsed"] == 100 and result["pending_mailboxes"] == 1
        save_mail_inventory(settings, second.id, {"scope": mailbox_scope(second), "total": 50,
            "parsed": 40, "last_sync": None, "updated_at": "2026-12-04T01:00:00+00:00"})
        second_id = second.id
    result = client.get(path).json()["mail_overall"]
    assert (result["total"], result["parsed"], result["scanned_mailboxes"]) == (200, 140, 2)
    assert result["updated_at"] == "2026-12-04T00:00:00+00:00"
    # A cache from an earlier transaction cannot claim current completion.
    with app.state.factory.begin() as db:
        db.get(Mailbox, second_id).last_sync = "2026-12-04T02:00:00+00:00"
    assert client.get(path).json()["mail_overall"]["total"] is None
    with app.state.factory.begin() as db:
        db.get(Mailbox, second_id).last_sync = None
        db.get(Mailbox, second_id).since = "2026-12-01"
    result = client.get(path).json()["mail_overall"]
    assert result["total"] is None and result["parsed"] == 100
    (progress_directory(settings) / "mailboxes" / f"{second_id}.json").write_text("{partial")
    assert client.get(path).json()["mail_overall"] == result


def test_mail_overall_spans_batches_folders_and_retries(env, monkeypatch):
    from email.message import EmailMessage
    from app.mail_sync import sync_mailbox
    import app.mail_sync as sync_module

    app, client, ids = env
    settings = app.state.settings
    login(client)
    message = EmailMessage()
    message.set_content("测试邮件")
    raw = message.as_bytes()
    reject = True
    samples = []

    class FakeIMAP:
        def __init__(self, *_args, **_kwargs):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *_args):
            pass
        def login(self, *_args):
            pass
        def list_folders(self):
            return [((), "/", "INBOX"), ((), "/", "Archive")]
        def select_folder(self, folder, readonly=False):
            assert readonly
            self.folder = folder
            return {b"UIDVALIDITY": 7}
        def search(self, _criteria):
            return list(range(1, 121 if self.folder == "INBOX" else 31))
        def fetch(self, uids, fields):
            uid = uids[0]
            if fields == ["RFC822.SIZE", "INTERNALDATE"]:
                return {uid: {b"RFC822.SIZE": settings.max_upload + 1 if reject and self.folder == "INBOX" and uid == 1 else len(raw)}}
            assert fields == ["BODY.PEEK[]"]
            return {uid: {b"BODY[]": raw}}

    for suffix, value in [("HOST", "test.invalid"), ("USER", "test"), ("PASSWORD", "test")]:
        monkeypatch.setenv("PROGRESS_MAIL_" + suffix, value)
    with app.state.factory.begin() as db:
        box = Mailbox(manager_id=ids["a"], label="Test", env_prefix="PROGRESS_MAIL", since="2026-01-01", enabled=True, all_folders=True)
        db.add(box)
        db.flush()
        box_id = box.id
    original = sync_module.report_phase
    def capture(*args, **kwargs):
        original(*args, **kwargs)
        overall = (kwargs.get("mail") or {}).get("overall")
        if overall:
            samples.append(overall.copy())
            if overall["parsed"] == 25:
                # API sees live counts while the mailbox transaction is open.
                progress = client.get(f"/api/managers/{ids['a']}/processing-progress").json()
                assert progress["mail_overall"]["parsed"] == 25
                assert "overall" not in progress["worker"]["mail"]
    monkeypatch.setattr(sync_module, "report_phase", capture)
    path = f"/api/managers/{ids['a']}/processing-progress"
    with WorkerProgress(settings):
        assert sync_mailbox(app.state.factory, settings, box_id, FakeIMAP) == 100
    result = client.get(path).json()["mail_overall"]
    assert (result["total"], result["parsed"]) == (150, 100)
    assert all(item["total"] == 150 for item in samples)
    assert [item["parsed"] for item in samples] == sorted(item["parsed"] for item in samples)
    assert sync_mailbox(app.state.factory, settings, box_id, FakeIMAP) == 49
    result = client.get(path).json()["mail_overall"]
    assert (result["total"], result["parsed"]) == (150, 149)
    reject = False
    assert sync_mailbox(app.state.factory, settings, box_id, FakeIMAP) == 1
    assert sync_mailbox(app.state.factory, settings, box_id, FakeIMAP) == 0
    result = client.get(path).json()
    assert result["mail_overall"]["parsed"] == result["mail_overall"]["total"] == 150
    assert result["mailboxes"]["message_errors"] == 0


def test_review_drilldown_matches_counts_paginates_and_reuses_issues(env):
    app, client, ids = env
    login(client)
    stamp = "2026-11-15T16:00:00+00:00"
    with app.state.factory.begin() as db:
        for index in range(23):
            doc = document(db, ids["a"], f"review-{index:02}.csv")
            db.add(ParseJob(manager_id=ids["a"], document_id=doc.id, status="review", updated_at=stamp,
                result={"errors": [{"reason": "核对产品代码"}]}))
            db.add(ExceptionTask(manager_id=ids["a"], kind="parse", dedup_key=f"parse:{doc.id}",
                status="resolved" if index == 0 else "open", payload={"document_id": doc.id}))
        for manager, when in [("a", "2026-11-15T15:59:59+00:00"), ("b", stamp)]:
            doc = document(db, ids[manager])
            db.add(ParseJob(manager_id=ids[manager], document_id=doc.id, status="review", updated_at=when))
        valuation = document(db, ids["a"], "valuation.xlsx")
        db.add(ValuationImport(manager_id=ids["a"], document_id=valuation.id, status="needs_review", updated_at=stamp, error="核对估值"))
        db.add(ParseJob(manager_id=ids["a"], document_id=valuation.id, status="review", updated_at=stamp))
        db.add(ExceptionTask(manager_id=ids["a"], kind="parse", dedup_key=f"parse:{valuation.id}", payload={"document_id": valuation.id}))
        package = document(db, ids["a"], "encrypted.zip")
        db.add(ArchiveExtractionJob(manager_id=ids["a"], document_id=package.id, status="needs_review", updated_at=stamp, error="需要密码"))
        db.add(ExceptionTask(manager_id=ids["a"], kind="archive_extraction", dedup_key=f"archive-extraction:{package.id}", payload={"document_id": package.id}))
        source = document(db, ids["a"], "mail.eml")
        mail = MailItem(manager_id=ids["a"], document_id=source.id, category="investor_redemption", title="测试", handling_mode="receipt")
        db.add(mail)
        db.flush()
        position = document(db, ids["a"], "position.xlsx")
        db.add(PositionImportJob(manager_id=ids["a"], document_id=position.id, source_mail_item_id=mail.id, status="unsupported", updated_at=stamp, error_message="表头不支持"))
        db.add(ExceptionTask(manager_id=ids["a"], kind="investor_share", dedup_key=f"investor_position_import:{position.id}", payload={"document_id": position.id}))
    path = f"/api/managers/{ids['a']}/processing-reviews?day=2026-11-16"
    first = client.get(path).json()
    last = client.get(path + "&offset=20").json()
    assert first["total"] == last["total"] == 26
    assert len(first["items"]) == 20 and len(last["items"]) == 6
    items = first["items"] + last["items"]
    assert len({(item["stage"], item["document_id"]) for item in items}) == 26
    handled = [item for item in items if item["handled"]]
    assert len(handled) == 1 and handled[0]["filename"] == "review-00.csv"
    assert handled[0]["issues"][0]["status"] == "resolved"
    with app.state.factory() as db:
        _, stages = queue_summary(db, ids["a"], datetime(2026, 11, 16, 1, tzinfo=timezone.utc))
    for stage in stages:
        result = client.get(path + f"&stage={stage['key']}&limit=50").json()
        assert result["total"] == stage["review"]
        assert all(item["stage"] == stage["key"] and item["issues"] for item in result["items"])
    assert client.get(path + "&stage=valuation").json()["items"][0]["reason"] == "核对估值"
    # Opening the list preserves job outcomes and the original issue identities.
    assert client.get(path + "&limit=50").json()["items"] == items


def test_review_drilldown_permissions_parameters_and_missing_issue(env):
    app, client, ids = env
    path = f"/api/managers/{ids['a']}/processing-reviews"
    assert client.get(path).status_code == 401
    for actor in ("fund", "otherops", "outsider"):
        login(client, actor)
        assert client.get(path).status_code == 403
    login(client, "colleague")
    assert client.get(path).status_code == 200
    for params in ("stage=unknown", "offset=-1", "limit=51", "day=invalid"):
        assert client.get(path + "?" + params).status_code == 422
    with app.state.factory.begin() as db:
        doc = document(db, ids["a"])
        db.add(ParseJob(manager_id=ids["a"], document_id=doc.id, status="review"))
    item = client.get(path).json()["items"][0]
    assert not item["handled"] and item["issues"] == []


def test_valuation_review_links_both_parse_and_version_issues(env):
    app, client, ids = env
    login(client)
    fund = product(client, ids["a"])
    with app.state.factory.begin() as db:
        doc = document(db, ids["a"], "valuation.xlsx")
        snapshot = ValuationSnapshot(manager_id=ids["a"], product_id=fund["id"], document_id=doc.id,
            valuation_date="2026-11-16", fingerprint="test-fingerprint", parser_version="test", payload={}, valid=False)
        db.add(snapshot)
        db.flush()
        db.add(ValuationImport(manager_id=ids["a"], document_id=doc.id, snapshot_id=snapshot.id, status="needs_review"))
        db.add(ParseJob(manager_id=ids["a"], document_id=doc.id, status="review"))
        db.add(ExceptionTask(manager_id=ids["a"], kind="parse", status="resolved", dedup_key=f"parse:{doc.id}", payload={"document_id": doc.id}))
        db.add(ExceptionTask(manager_id=ids["a"], kind="valuation", product_id=fund["id"], dedup_key=f"valuation:{fund['id']}:2026-11-16",
            payload={"valuation_product_id": fund["id"]}, valuation_date="2026-11-16"))
    result = client.get(f"/api/managers/{ids['a']}/processing-reviews?stage=valuation").json()
    assert result["total"] == 1
    item = result["items"][0]
    assert not item["handled"]
    assert {(issue["kind"], issue["status"]) for issue in item["issues"]} == {("parse", "resolved"), ("valuation", "open")}
