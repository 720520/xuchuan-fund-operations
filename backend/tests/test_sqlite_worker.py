"""Local web reads and transient write locks must not bring down the worker."""

from contextlib import contextmanager
from email.message import EmailMessage
import sqlite3
import sys
import threading

import pytest
from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from app import mail_sync, worker
from app.db import connect, is_sqlite_busy
from app.models import ExceptionTask, Mailbox, MailReceipt, ParseJob
from conftest import login, product
from test_web_mailboxes import payload


@pytest.fixture
def busy_error(tmp_path):
    # Use a real driver exception (with SQLite's error code), not its message.
    path = tmp_path / "locked.db"
    with sqlite3.connect(path) as setup:
        setup.execute("CREATE TABLE probe (value INTEGER)")
    first = sqlite3.connect(path)
    second = sqlite3.connect(path, timeout=0)
    try:
        first.execute("INSERT INTO probe VALUES (1)")
        with pytest.raises(sqlite3.OperationalError) as error:
            second.execute("INSERT INTO probe VALUES (2)")
        return OperationalError("INSERT INTO probe VALUES (?)", (2,), error.value)
    finally:
        first.close()
        second.close()


def test_reader_does_not_block_worker_commit_and_keeps_snapshot(tmp_path):
    path = tmp_path / "shared.db"
    # Existing databases must retain their contents when changing journal mode.
    with sqlite3.connect(path) as initial:
        initial.execute("CREATE TABLE probe (value INTEGER)")
        initial.execute("INSERT INTO probe VALUES (1)")
    reader_engine, _ = connect(f"sqlite:///{path}")
    writer_engine, _ = connect(f"sqlite:///{path}")
    try:
        with reader_engine.connect() as reader, writer_engine.connect() as writer:
            assert reader.exec_driver_sql("PRAGMA journal_mode").scalar() == "wal"
            assert reader.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
            reader.exec_driver_sql("BEGIN")
            assert reader.exec_driver_sql("SELECT value FROM probe").scalar() == 1
            writer.exec_driver_sql("PRAGMA busy_timeout=50")
            writer.exec_driver_sql("UPDATE probe SET value=2")
            writer.commit()  # DELETE journal mode would fail while reader is open.
            assert reader.exec_driver_sql("SELECT value FROM probe").scalar() == 1
            reader.rollback()
            assert reader.exec_driver_sql("SELECT value FROM probe").scalar() == 2
    finally:
        reader_engine.dispose()
        writer_engine.dispose()


def test_memory_database_still_connects():
    engine, _ = connect("sqlite:///:memory:")
    try:
        with engine.connect() as connection:
            assert connection.exec_driver_sql("PRAGMA journal_mode").scalar() == "memory"
    finally:
        engine.dispose()


def test_busy_detection_does_not_hide_other_database_failures(busy_error):
    assert is_sqlite_busy(busy_error)
    assert not is_sqlite_busy(OperationalError("", (), sqlite3.OperationalError("no such table")))
    assert not is_sqlite_busy(RuntimeError("database is locked"))


def test_worker_retries_busy_round_and_remains_stoppable(monkeypatch, busy_error, caplog):
    stop = threading.Event()
    calls, waits = [], []
    monkeypatch.setattr(worker.threading, "Event", lambda: stop)
    monkeypatch.setattr(stop, "wait", lambda seconds: waits.append(seconds))
    # This stub replaces the DB factory. Report polling has its own integration tests.
    monkeypatch.setattr(worker, "start_report_worker", lambda *_: None)
    monkeypatch.setattr(worker, "connect", lambda _: (None, object()))
    monkeypatch.setattr(worker.signal, "signal", lambda *_: None)
    monkeypatch.setattr(sys, "argv", ["worker", "--mail"])

    def run(factory, settings, mail):
        calls.append(mail)
        if len(calls) == 1:
            raise busy_error
        stop.set()

    monkeypatch.setattr(worker, "run_once", run)
    worker.main()
    assert calls == [True, True]  # Failed mail rounds are still due on retry.
    assert waits[0] == 10
    assert "10 秒后重试" in caplog.text


@pytest.mark.parametrize("once", [False, True])
def test_worker_does_not_hide_fatal_or_one_shot_failures(monkeypatch, busy_error, once):
    failure = busy_error if once else RuntimeError("unexpected failure")
    # This stub replaces the DB factory. Report polling has its own integration tests.
    monkeypatch.setattr(worker, "start_report_worker", lambda *_: None)
    monkeypatch.setattr(worker, "connect", lambda _: (None, object()))
    monkeypatch.setattr(worker.signal, "signal", lambda *_: None)
    monkeypatch.setattr(sys, "argv", ["worker"] + (["--once"] if once else []))

    def run(*args):
        raise failure

    monkeypatch.setattr(worker, "run_once", run)
    with pytest.raises(type(failure)) as caught:
        worker.main()
    assert caught.value is failure


def test_parse_lock_leaves_job_queued_then_recovers(env, monkeypatch, busy_error):
    app, client, ids = env
    login(client)
    product(client, ids["a"])
    response = client.post(
        f"/api/managers/{ids['a']}/documents",
        files={"file": ("nav.csv", "产品代码,份额类别,估值日期,单位净值\nF001,A,2026-08-28,1.1234\n".encode(), "text/csv")},
    )
    assert response.status_code == 201, response.text
    document_id = response.json()["id"]

    def fail(*args):
        raise busy_error

    with monkeypatch.context() as patch:
        patch.setattr(worker, "process_document", fail)
        with pytest.raises(OperationalError):
            worker.parse_one(app.state.factory, app.state.settings)
    with app.state.factory() as db:
        job = db.scalar(select(ParseJob).where(ParseJob.document_id == document_id))
        assert job.status == "queued"
        assert not list(db.scalars(select(ExceptionTask).where(ExceptionTask.kind == "parse")))
    assert worker.parse_one(app.state.factory, app.state.settings)
    with app.state.factory() as db:
        assert db.scalar(select(ParseJob).where(ParseJob.document_id == document_id)).status == "completed"


def test_mail_lock_does_not_attempt_error_write(env, monkeypatch, busy_error):
    app, client, ids = env
    login(client)
    monkeypatch.setattr("app.main.test_connection", lambda _: ["INBOX"])
    response = client.post(f"/api/managers/{ids['a']}/mailboxes", json=payload())
    assert response.status_code == 201, response.text

    def fail(*args):
        raise busy_error

    monkeypatch.setattr(worker, "sync_mailbox", fail)
    monkeypatch.setattr(worker, "task", lambda *args: pytest.fail("must not write into locked DB"))
    with pytest.raises(OperationalError):
        worker.run_once(app.state.factory, app.state.settings, mail=True)
    with app.state.factory() as db:
        assert db.get(Mailbox, response.json()["id"]).error is None


def test_message_lock_rolls_back_and_retries_without_error_task(env, monkeypatch, busy_error):
    app, client, ids = env
    login(client)
    monkeypatch.setattr("app.main.test_connection", lambda _: ["INBOX"])
    response = client.post(
        f"/api/managers/{ids['a']}/mailboxes", json={**payload(), "all_folders": False}
    )
    assert response.status_code == 201, response.text
    box_id = response.json()["id"]
    message = EmailMessage()
    message["Subject"] = "锁冲突恢复测试"
    message.set_content("test")
    raw = message.as_bytes()

    class MailClient:
        def select_folder(self, folder, readonly):
            assert readonly
            return {b"UIDVALIDITY": 1}

        def search(self, criteria):
            return [1]

        def fetch(self, uids, fields):
            return {1: {b"RFC822.SIZE": len(raw), b"BODY[]": raw}}

    @contextmanager
    def open_imap(*args):
        yield MailClient()

    monkeypatch.setattr(mail_sync, "open_imap", open_imap)

    def fail(*args):
        raise busy_error

    with monkeypatch.context() as patch:
        patch.setattr(mail_sync, "ingest_message", fail)
        patch.setattr(mail_sync, "task", lambda *args: pytest.fail("must not write an error task"))
        with pytest.raises(OperationalError):
            mail_sync.sync_mailbox(app.state.factory, app.state.settings, box_id)
    with app.state.factory() as db:
        assert not list(db.scalars(select(MailReceipt)))
        assert db.get(Mailbox, box_id).last_sync is None
    assert mail_sync.sync_mailbox(app.state.factory, app.state.settings, box_id) == 1
    assert mail_sync.sync_mailbox(app.state.factory, app.state.settings, box_id) == 0
