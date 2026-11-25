import sqlite3
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import create_engine, event
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import DeclarativeBase, sessionmaker


def uid():
    return str(uuid4())


def now():
    return datetime.now(timezone.utc).isoformat()


class Base(DeclarativeBase):
    pass


def is_sqlite_busy(exc):
    """Recognize lock contention, including extended SQLITE_BUSY codes."""
    return (
        isinstance(exc, OperationalError)
        and isinstance(exc.orig, sqlite3.OperationalError)
        and (getattr(exc.orig, "sqlite_errorcode", 0) & 0xFF)
        in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}
    )


def connect(url):
    kwargs = (
        {"connect_args": {"check_same_thread": False, "timeout": 30}}
        if url.startswith("sqlite")
        else {"pool_pre_ping": True}
    )
    engine = create_engine(url, **kwargs)
    if url.startswith("sqlite"):

        @event.listens_for(engine, "connect")
        def sqlite_foreign_keys(connection, _):
            connection.execute("PRAGMA foreign_keys=ON")
            # Web requests must not block worker commits while reading. In-memory
            # SQLite keeps its own journal mode; file databases persist WAL.
            mode = connection.execute("PRAGMA journal_mode").fetchone()[0]
            if mode not in {"wal", "memory"}:
                connection.execute("PRAGMA journal_mode=WAL").close()

    return engine, sessionmaker(engine, expire_on_commit=False)
