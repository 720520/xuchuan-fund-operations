"""R03 file-transaction, retry, migration continuity and PostgreSQL races."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from io import BytesIO
from threading import Event
from zipfile import ZipFile
import re

import pytest
from openpyxl import Workbook
from sqlalchemy import delete, func, select

from app import position_imports as imports
from app import services
from app.models import Document, DocumentMaterial, ExceptionTask, InvestorPositionSnapshot, MailItem, PositionImportJob, ShareClass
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


def source(app, ids, rows=None, *, tag="one", content=None, received_at=None, title=None, filename=None):
    with app.state.factory.begin() as db:
        original = services.archive(db, app.state.settings, ids["a"], f"position-{tag}.eml", f"From: qa@invalid\nSubject: {tag}\n\n{tag}".encode(), "email")
        mail = MailItem(manager_id=ids["a"], document_id=original.id, title=title or f"投资人份额 {tag}", sender="qa@invalid", category="investor_redemption", handling_mode="receipt", status="received")
        db.add(mail)
        db.flush()
        doc = services.archive(db, app.state.settings, ids["a"], filename or f"投资人份额-{tag}.xlsx", content if content is not None else workbook(rows), "email_attachment", parent_id=original.id, **({"received_at": received_at} if received_at else {}))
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


def holder_workbook(code="HOLD", name="测试产品HOLD", *, share_class="A", units=25, day="20261208"):
    """Sanitized Shenwan layout, including its incorrect cached dimension."""
    book = Workbook()
    sheet = book.active
    sheet["A1"] = "投资者份额信息"
    headers = ["投资者名称", "份额类别", "持有份额", "资产市值", "冻结份额", "冻结市值",
               "分红方式", "客户类型", "证件类型", "证件号码", "管理人名称", "销售商",
               "单位净值", "产品代码", "产品备案代码", "份额日期", "产品份额", "份额占比", "净值日期", "产品名称"]
    for col, header in enumerate(headers, 1):
        sheet.cell(6, col, header)
    for rn, cls, amount in [(7, " ", 100), (8, share_class, units)]:
        for col, value in {1: "测试投资者", 2: cls, 3: amount, 5: 999,
                           14: code, 15: "FILING01", 16: day, 17: 125,
                           19: "20261207", 20: name}.items():
            sheet.cell(rn, col, value)
    sheet["D10"] = " "
    sheet["S12"] = "申万宏源证券有限公司"
    sheet["S13"] = "2026年12月08日"
    book.create_sheet("Sheet2")
    raw, result = BytesIO(), BytesIO()
    book.save(raw)
    with ZipFile(raw) as src, ZipFile(result, "w") as dst:
        for item in src.infolist():
            content = src.read(item.filename)
            if item.filename == "xl/worksheets/sheet1.xml":
                content = re.sub(rb'<dimension ref="[^"]+"', b'<dimension ref="A1:S10"', content)
            dst.writestr(item, content)
    return result.getvalue()


def test_holder_parser_uses_actual_columns_business_date_and_explicit_class():
    rows = services._position_rows(holder_workbook(units=0))
    assert [r["row_number"] for r in rows] == [7, 8]
    assert all(r["product_code"] == "HOLD" and r["product_name"] == "测试产品HOLD" for r in rows)
    assert all(r["as_of_date"] == "2026-12-08" for r in rows)
    assert [r["units"] for r in rows] == [100, 0]
    assert [services._position_share_name(r) for r in rows] == ["总", "A类"]


@pytest.mark.parametrize("kwargs", [
    {"share_class": "未知"}, {"share_class": "A", "name": "测试产品HOLDB类"},
    {"units": -1}, {"units": "0.0000001"}, {"day": "20260230"},
])
def test_holder_parser_retains_invalid_business_rows(kwargs):
    rows = services._position_rows(holder_workbook(**kwargs))
    assert rows[1]["row_number"] == 8 and rows[1]["error_code"] == "invalid_row"


@pytest.mark.parametrize("term_in", ["title", "filename"])
def test_holder_discovery_repairs_unknown_mail_and_imports_classes_once(setup, term_in):
    app, _, ids, p = setup
    doc_id = source(app, ids, content=holder_workbook(p["code"], p["name"]),
                    title="产品持有人份额表" if term_in == "title" else "资料通知",
                    filename="管理人20261208持有人份额表.xlsx" if term_in == "filename" else "附件.xlsx")
    with app.state.factory.begin() as db:
        doc = db.get(Document, doc_id)
        original_hash = doc.sha256
        mail = db.scalar(select(MailItem).where(MailItem.document_id == doc.parent_id))
        mail.category, mail.handling_mode, mail.status = "unknown", "pending", "pending"
        mail_id = mail.id
    assert imports.run_position_imports(app.state.factory, app.state.settings) == 1
    assert job_for(app, doc_id).summary == {"imported_rows": 2, "duplicate_rows": 0, "issue_rows": 0}
    with app.state.factory() as db:
        holdings = db.execute(select(ShareClass.name, InvestorPositionSnapshot.units).join(
            InvestorPositionSnapshot, InvestorPositionSnapshot.share_id == ShareClass.id)).all()
        assert set(holdings) == {("总", 100), ("A类", 25)}
        assert db.get(MailItem, mail_id).category == "investor_redemption"
        assert db.get(DocumentMaterial, doc_id).sensitivity == "investor_sensitive"
        assert db.get(Document, doc_id).sha256 == original_hash
    before = {s.id for s in snapshots(app)}
    assert imports.run_position_imports(app.state.factory, app.state.settings) == 0
    assert {s.id for s in snapshots(app)} == before


def test_holder_code_and_name_mismatch_cannot_import_into_known_product(setup):
    app, _, ids, p = setup
    doc_id = source(app, ids, content=holder_workbook(p["code"], "另一产品"))
    imports.run_position_imports(app.state.factory, app.state.settings)
    job = job_for(app, doc_id)
    assert job.status == "needs_review"
    assert all(r["error_code"] == "product_identity_mismatch" for r in job.rows)
    assert snapshots(app) == []


def test_holder_discovery_respects_manual_stop(setup):
    app, _, ids, p = setup
    doc_id = source(app, ids, content=holder_workbook(p["code"], p["name"]),
                    title="持有人份额表", filename="管理人持有人份额表.xlsx")
    with app.state.factory.begin() as db:
        doc = db.get(Document, doc_id)
        mail = db.scalar(select(MailItem).where(MailItem.document_id == doc.parent_id))
        mail.classification_source, mail.handling_mode = "manual", "archive"
    imports.run_position_imports(app.state.factory, app.state.settings)
    assert job_for(app, doc_id).error_code == "source_stopped"
    assert snapshots(app) == []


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
