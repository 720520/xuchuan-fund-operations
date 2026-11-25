"""R03 file-transaction, retry, migration continuity and PostgreSQL races."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from io import BytesIO
from threading import Event

import pytest
from openpyxl import Workbook
from sqlalchemy import delete, func, select

from app import position_imports as imports
from app import services
from app.models import Document, DocumentMaterial, ExceptionTask, InvestorPositionSnapshot, MailItem, PositionImportJob
from conftest import login, product


def workbook(rows=None, supported=True):
    book = Workbook()
    sheet = book.active
    sheet.append(["产品代码", "产品名称", "投资者名称", "份额日期", "持有份额"] if supported else ["普通通知"])
    for row in rows or []:
        sheet.append(row)
    buffer = BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def source(app, ids, rows=None, *, tag="one", content=None, received_at=None):
    with app.state.factory.begin() as db:
        original = services.archive(db, app.state.settings, ids["a"], f"position-{tag}.eml", f"From: qa@invalid\nSubject: {tag}\n\n{tag}".encode(), "email")
        mail = MailItem(manager_id=ids["a"], document_id=original.id, title=f"投资人份额 {tag}", sender="qa@invalid", category="investor_redemption", handling_mode="receipt", status="received")
        db.add(mail)
        db.flush()
        doc = services.archive(db, app.state.settings, ids["a"], f"投资人份额-{tag}.xlsx", content if content is not None else workbook(rows), "email_attachment", parent_id=original.id, **({"received_at": received_at} if received_at else {}))
        return doc.id


def job_for(app, doc_id):
    with app.state.factory() as db:
        return db.scalar(select(PositionImportJob).where(PositionImportJob.document_id == doc_id))


def snapshots(app):
    with app.state.factory() as db:
        return list(db.scalars(select(InvestorPositionSnapshot)))


@pytest.fixture
def setup(env):
    app, client, ids = env
    login(client)
    p = product(client, ids["a"], "HOLD", shares=["总"])
    return app, client, ids, p


def row(p, *, day="2026-10-01", name="持仓投资者", units=100):
    return [p["code"], p["name"], name, day, units]


def test_51_files_and_late_old_arrival_are_discovered_without_replaying_success(setup, monkeypatch):
    app, _, ids, p = setup
    for i in range(51):
        source(app, ids, [row(p, day=(date(2026, 1, 1) + timedelta(days=i)).isoformat())], tag=str(i))
    assert imports.run_position_imports(app.state.factory, app.state.settings) == 50
    assert imports.run_position_imports(app.state.factory, app.state.settings) == 1
    assert len(snapshots(app)) == 51
    # A newly archived original with an older receipt date cannot fall behind a cursor.
    source(app, ids, [row(p, day="2025-12-30")], tag="late", received_at="2020-01-01T00:00:00+00:00")
    assert imports.run_position_imports(app.state.factory, app.state.settings) == 1
    assert len(snapshots(app)) == 52
    monkeypatch.setattr(imports, "read_verified", lambda *_a, **_k: pytest.fail("success was replayed"))
    assert imports.run_position_imports(app.state.factory, app.state.settings) == 0


def test_partial_rows_repair_retry_preserves_success_and_closes_only_its_issues(setup):
    app, client, ids, p = setup
    doc = source(app, ids, [row(p, units=0), ["LATER", "未建产品", "另一投资者", "2026-10-01", 200]])
    imports.run_position_imports(app.state.factory, app.state.settings)
    job = job_for(app, doc)
    assert job.status == "needs_review" and job.attempts == 1
    assert job.summary == {"imported_rows": 1, "duplicate_rows": 0, "issue_rows": 1}
    first = snapshots(app)[0]
    assert first.units == 0
    with app.state.factory.begin() as db:
        unrelated = services.task(db, ids["a"], "investor_share", "unrelated-test", {"reason": "position_difference"})
        unrelated_id = unrelated.id
    product(client, ids["a"], "LATER", shares=["总"])
    result = client.post(f"/api/position-import-jobs/{job.id}/retry", json={"revision": job.revision})
    assert result.status_code == 200, result.text
    assert result.json()["retry_round"] == 2 and result.json()["attempts"] == 0
    assert client.post(f"/api/position-import-jobs/{job.id}/retry", json={"revision": job.revision}).status_code == 409
    imports.run_position_imports(app.state.factory, app.state.settings)
    final = job_for(app, doc)
    assert final.status == "succeeded" and final.total_attempts == 2
    assert final.rows[0] == job.rows[0] and final.rows[0]["snapshot_id"] == first.id
    assert final.summary["imported_rows"] == 2 and len(snapshots(app)) == 2
    with app.state.factory() as db:
        assert db.get(ExceptionTask, unrelated_id).status != "resolved"
        issues = list(db.scalars(select(ExceptionTask).where(ExceptionTask.dedup_key.like(f"%{doc}%"))))
        assert issues and all(issue.status == "resolved" for issue in issues)


def test_corrupt_unsupported_invalid_and_valid_files_are_independent(setup):
    app, _, ids, p = setup
    corrupt = source(app, ids, tag="bad", content=b"not xlsx")
    unsupported = source(app, ids, tag="unsupported", content=workbook(supported=False))
    invalid = source(app, ids, [row(p, units="abc"), row(p, day="not a date"), row(p, name="", units=5), row(p, name="valid")], tag="partial")
    source(app, ids, [row(p, name="last")], tag="good")
    assert imports.run_position_imports(app.state.factory, app.state.settings) == 4
    assert job_for(app, corrupt).status == "needs_review"
    assert job_for(app, unsupported).status == "unsupported"
    assert job_for(app, invalid).summary == {"imported_rows": 1, "duplicate_rows": 0, "issue_rows": 3}
    assert len(snapshots(app)) == 2
    assert imports.run_position_imports(app.state.factory, app.state.settings) == 0


@pytest.mark.parametrize("failure,expected", [(TimeoutError("no sensitive details"), "retry_wait"), (RuntimeError("secret SQL path"), "needs_review")])
def test_file_failure_rolls_back_facts_but_next_file_commits(setup, monkeypatch, failure, expected):
    app, _, ids, p = setup
    bad = source(app, ids, [row(p, name="rollback")], tag="rollback")
    good = source(app, ids, [row(p, name="committed")], tag="committed")
    original = services.import_position_rows
    def fail_after_insert(db, settings, document, *args):
        value = original(db, settings, document, *args)
        if document.id == bad:
            raise failure
        return value
    monkeypatch.setattr(services, "import_position_rows", fail_after_insert)
    imports.run_position_imports(app.state.factory, app.state.settings)
    assert job_for(app, bad).status == expected
    assert "secret" not in job_for(app, bad).error_message
    assert job_for(app, good).status == "succeeded"
    assert [s.source_document_id for s in snapshots(app)] == [good]


def test_transient_attempts_are_due_at_one_and_five_minutes_and_stop_at_three(setup, monkeypatch):
    app, client, ids, p = setup
    doc = source(app, ids, [row(p)])
    with app.state.factory.begin() as db:
        imports.discover_position_jobs(db)
    job = job_for(app, doc)
    def fail(*args, **kwargs):
        raise TimeoutError("test")
    monkeypatch.setattr(imports, "read_verified", fail)
    for stamp, attempts, due in [("2026-10-27T01:00:00+00:00", 1, "2026-10-27T01:01:00+00:00"), ("2026-10-27T01:01:00+00:00", 2, "2026-10-27T01:06:00+00:00"), ("2026-10-27T01:06:00+00:00", 3, None)]:
        with app.state.factory.begin() as db:
            imports.process_position_job(db, app.state.settings, job.id, at=stamp)
        current = job_for(app, doc)
        assert current.attempts == attempts and current.next_retry_at == due
        if due:
            with app.state.factory.begin() as db:
                assert imports.process_position_job(db, app.state.settings, job.id, at=stamp) is None
    assert current.status == "needs_review" and len(current.attempt_history) == 3
    retry = client.post(f"/api/position-import-jobs/{job.id}/retry", json={"revision": current.revision}).json()
    assert retry["retry_round"] == 2 and retry["total_attempts"] == 3 and retry["attempts"] == 0


@pytest.mark.parametrize("missing", [True, False])
def test_missing_or_changed_original_stops_without_retry(setup, missing):
    app, _, ids, p = setup
    doc_id = source(app, ids, [row(p)])
    with app.state.factory() as db:
        doc = db.get(Document, doc_id)
        path = app.state.settings.storage / doc.storage_key
    if missing:
        path.unlink()
    else:
        path.chmod(0o600)
        path.write_bytes(b"changed evidence")
    imports.run_position_imports(app.state.factory, app.state.settings)
    job = job_for(app, doc_id)
    assert job.status == "needs_review" and job.error_code == "original_unavailable" and job.next_retry_at is None
    assert snapshots(app) == []


def test_legacy_success_and_partial_backfill_never_blindly_replay(setup):
    app, client, ids, p = setup
    success = source(app, ids, [row(p)], tag="old-success")
    partial = source(app, ids, [row(p, name="partial"), ["LEGACY", "旧产品", "历史另一人", "2026-10-01", 5]], tag="old-partial")
    imports.run_position_imports(app.state.factory, app.state.settings)
    original_ids = {s.id for s in snapshots(app)}
    # Simulates a 0021 database: facts and audits exist, task table has no entries.
    with app.state.factory.begin() as db:
        db.execute(delete(PositionImportJob))
    assert imports.run_position_imports(app.state.factory, app.state.settings) == 0
    assert job_for(app, success).status == "succeeded"
    old = job_for(app, partial)
    assert old.status == "needs_review" and old.error_code == "legacy_review"
    product(client, ids["a"], "LEGACY", shares=["总"])
    assert client.post(f"/api/position-import-jobs/{old.id}/retry", json={"revision": old.revision}).status_code == 200
    imports.run_position_imports(app.state.factory, app.state.settings)
    assert job_for(app, partial).status == "succeeded"
    assert original_ids < {s.id for s in snapshots(app)} and len(snapshots(app)) == 3
    unknown = source(app, ids, [row(p, name="unknown")], tag="unverified")
    with app.state.factory.begin() as db:
        db.add(DocumentMaterial(document_id=unknown, manager_id=ids["a"], category="subscription_redemption", organization_source="automatic", material_type="position_statement"))
    imports.run_position_imports(app.state.factory, app.state.settings)
    assert job_for(app, unknown).status == "needs_review"
    assert len(snapshots(app)) == 3


def test_import_list_detail_and_retry_permissions_and_source_filter(setup):
    app, client, ids, p = setup
    doc = source(app, ids, [row(p, units="invalid")])
    imports.run_position_imports(app.state.factory, app.state.settings)
    job = job_for(app, doc)
    url = f"/api/managers/{ids['a']}/position-import-jobs"
    result = client.get(url, params={"document_id": doc, "limit": 1}).json()
    assert result["total"] == 1 and result["items"][0]["filename"]
    assert client.get(url, params={"document_id": "absent"}).json()["total"] == 0
    assert client.get(url, params={"status": "nope"}).status_code == 422
    detail = f"/api/position-import-jobs/{job.id}"
    assert client.get(detail).json()["rows"][0]["error_code"] == "invalid_row"
    for role in ("otherops", "fund", "outsider"):
        login(client, role)
        assert client.get(url).status_code == 403
        assert client.get(detail).status_code == 403
        assert client.post(detail + "/retry", json={"revision": job.revision}).status_code == 403
    login(client, "colleague")
    assert client.get(detail).status_code == 200
    assert client.post(detail + "/retry", json={"revision": job.revision}).status_code == 200
    assert client.post(detail + "/retry", json={"revision": job.revision}).status_code == 409


def test_two_postgres_workers_and_interrupted_transaction_are_idempotent(setup, monkeypatch):
    app, _, ids, p = setup
    if app.state.engine.dialect.name != "postgresql":
        pytest.skip("row lock verification requires the dedicated PostgreSQL database")
    first = source(app, ids, [row(p)], tag="first")
    # Different originals containing the same business fact must not duplicate it.
    source(app, ids, [row(p)], tag="second", content=workbook([row(p), [None, None, None, None, None]]))
    with app.state.factory.begin() as db:
        imports.discover_position_jobs(db)
    original = services.import_position_rows
    entered, release = Event(), Event()
    def paused(*args):
        entered.set()
        assert release.wait(10)
        return original(*args)
    monkeypatch.setattr(services, "import_position_rows", paused)
    with ThreadPoolExecutor(2) as pool:
        work = pool.submit(imports.run_position_imports, app.state.factory, app.state.settings)
        assert entered.wait(10)
        assert pool.submit(imports.run_position_imports, app.state.factory, app.state.settings).result(10) == 0
        release.set()
        work.result(10)
    assert len(snapshots(app)) == 1
    monkeypatch.setattr(services, "import_position_rows", original)
    late = source(app, ids, [row(p, day="2026-10-02")], tag="interrupt")
    with app.state.factory.begin() as db:
        imports.discover_position_jobs(db)
    interrupted = job_for(app, late)
    with pytest.raises(RuntimeError):
        with app.state.factory.begin() as db:
            imports.process_position_job(db, app.state.settings, interrupted.id)
            raise RuntimeError("process stopped before commit")
    assert job_for(app, late).status == "queued" and len(snapshots(app)) == 1
    imports.run_position_imports(app.state.factory, app.state.settings)
    assert len(snapshots(app)) == 2


def test_duplicate_facts_and_conflicts_keep_each_original_and_do_not_overwrite(setup):
    app, _, ids, p = setup
    first = source(app, ids, [row(p)], tag="original")
    imports.run_position_imports(app.state.factory, app.state.settings)
    duplicate = source(app, ids, [row(p)], tag="forwarded")
    conflict = source(app, ids, [row(p, units=999)], tag="conflict")
    imports.run_position_imports(app.state.factory, app.state.settings)
    assert len(snapshots(app)) == 1 and snapshots(app)[0].units == 100
    assert job_for(app, duplicate).rows[0]["status"] == "duplicate"
    assert job_for(app, duplicate).rows[0]["snapshot_id"] == job_for(app, first).rows[0]["snapshot_id"]
    assert job_for(app, conflict).status == "needs_review"
    assert job_for(app, conflict).rows[0]["error_code"] == "same_day_position_conflict"


def test_disconnected_file_transaction_is_recorded_in_fresh_session(setup, monkeypatch):
    from sqlalchemy.exc import OperationalError
    app, _, ids, p = setup
    doc = source(app, ids, [row(p)])
    original = imports.process_position_job
    def disconnected(session, settings, job_id, **kwargs):
        original(session, settings, job_id, **kwargs)
        raise OperationalError("test only", {}, Exception("connection gone"), connection_invalidated=True)
    monkeypatch.setattr(imports, "process_position_job", disconnected)
    imports.run_position_imports(app.state.factory, app.state.settings)
    job = job_for(app, doc)
    assert job.attempts == 1 and job.total_attempts == 1 and job.status == "retry_wait"
    assert len(job.attempt_history) == 1 and snapshots(app) == []


def test_manual_snapshot_waits_for_same_manager_import_lock(setup, monkeypatch):
    from fastapi.testclient import TestClient
    from conftest import ORIGIN
    from app.models import Investor
    app, client, ids, p = setup
    if app.state.engine.dialect.name != "postgresql":
        pytest.skip("row lock verification requires the dedicated PostgreSQL database")
    # Existing investor allows the manual request to be assembled before import.
    response = client.post(f"/api/managers/{ids['a']}/investors", json={
        "display_name": "并发投资者", "investor_type": "individual", "source": "manual", "status": "confirmed", "product_ids": [p["id"]],
    })
    assert response.status_code == 201, response.text
    investor = response.json()
    doc = source(app, ids, [row(p, name="并发投资者")])
    entered, release, requested = Event(), Event(), Event()
    original = services.import_position_rows
    def paused(*args):
        entered.set()
        assert release.wait(10)
        return original(*args)
    monkeypatch.setattr(services, "import_position_rows", paused)
    other = TestClient(app, headers={"origin": ORIGIN})
    login(other, "colleague")
    def manual():
        requested.set()
        return other.post(f"/api/investors/{investor['id']}/position-snapshots", json={
            "product_id": p["id"], "share_id": p["shares"][0]["id"],
            "as_of_date": "2026-10-01", "units": "100", "source_document_id": doc,
        })
    with ThreadPoolExecutor(2) as pool:
        worker = pool.submit(imports.run_position_imports, app.state.factory, app.state.settings)
        assert entered.wait(10)
        request = pool.submit(manual)
        assert requested.wait(10)
        # Observe actual PostgreSQL lock waiting rather than sleeping and assuming.
        from sqlalchemy import text
        import time
        deadline = time.monotonic() + 5
        blocked = False
        while time.monotonic() < deadline:
            with app.state.engine.connect() as connection:
                blocked = bool(connection.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() AND wait_event_type='Lock' AND query LIKE '%managers%FOR UPDATE%'")))
            if blocked:
                break
            time.sleep(.02)
        release.set()
        worker.result(10)
        assert blocked
        result = request.result(10)
    other.close()
    assert result.status_code == 409, result.text
    assert len(snapshots(app)) == 1
