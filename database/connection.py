"""Engine / session management (SQLite default, PostgreSQL optional), backups and text-length validation."""
from __future__ import annotations

import logging
import os
import shutil
import sqlite3
import subprocess
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Iterator

from sqlalchemy import Engine, String, create_engine, event
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

import config

log = logging.getLogger(__name__)
_engines: dict[str, Engine] = {}


def get_engine(url: str | None = None) -> Engine:
    url = url or config.DATABASE_URL
    if url not in _engines:
        kwargs = {"connect_args": {"check_same_thread": False}} if url.startswith("sqlite") else {"pool_pre_ping": True}
        engine = create_engine(url, future=True, **kwargs)
        if url.startswith("sqlite"):
            @event.listens_for(engine, "connect")
            def _fk_on(dbapi_conn, _):  # enforce foreign keys in SQLite
                cur = dbapi_conn.cursor()
                cur.execute("PRAGMA foreign_keys=ON")
                cur.close()
        _engines[url] = engine
    return _engines[url]


@contextmanager
def session_scope(engine: Engine | None = None) -> Iterator[Session]:
    """Transactional scope: commit on success, rollback on any error."""
    session = sessionmaker(bind=engine or get_engine(), expire_on_commit=False)()
    try:
        yield session
        session.commit()
    except ValueError as exc:   # expected input-validation failure: roll back quietly (the caller shows a message)
        session.rollback()
        log.warning("Transaction rolled back: %s", exc)
        raise
    except Exception:
        session.rollback()
        log.exception("Transaction rolled back")
        raise
    finally:
        session.close()


class BackupError(RuntimeError):
    """A database backup could not be made (the message says why and what to do)."""


def backup_database(url: str | None = None) -> Path:
    """Write a backup into data/backups/ and return its path; raises ``BackupError`` instead of silently doing nothing.

    SQLite: a consistent copy made with SQLite's own backup API (safe while the app is running).
    PostgreSQL: ``pg_dump`` in custom format (restore with ``pg_restore``); needs the PostgreSQL client tools on the PATH.
    Old backups beyond ``config.BACKUP_KEEP`` per database are removed (oldest first).
    """
    url = url or config.DATABASE_URL
    config.BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    u = make_url(url)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    if u.get_backend_name() == "sqlite":
        src = Path(u.database or "")
        if not u.database or not src.exists():
            raise BackupError("The SQLite database file does not exist yet, so there is nothing to back up.")
        dest = config.BACKUP_DIR / f"{src.stem}_{stamp}.db"
        try:
            with sqlite3.connect(str(src)) as a, sqlite3.connect(str(dest)) as b:
                a.backup(b)
            b.close()
        except sqlite3.Error as exc:
            dest.unlink(missing_ok=True)
            raise BackupError(f"SQLite backup failed: {exc}") from exc
        prefix = src.stem + "_"
    elif u.get_backend_name() == "postgresql":
        exe = shutil.which("pg_dump")
        if not exe:
            raise BackupError("pg_dump was not found. Install the PostgreSQL client tools (postgresql-client) or take a backup with your own tooling.")
        dest = config.BACKUP_DIR / f"{u.database}_{stamp}.dump"
        cmd = [exe, "-Fc", "-h", u.host or "localhost", "-p", str(u.port or 5432), "-U", u.username or "postgres", "-d", u.database or "", "-f", str(dest)]
        r = subprocess.run(cmd, env={**os.environ, **({"PGPASSWORD": u.password} if u.password else {})}, capture_output=True, text=True, timeout=600)
        if r.returncode != 0 or not dest.exists() or dest.stat().st_size == 0:
            dest.unlink(missing_ok=True)
            raise BackupError(f"pg_dump failed: {(r.stderr or 'no output').strip()[:300]}")
        prefix = f"{u.database}_"
    else:
        raise BackupError(f"Backups are not supported for the '{u.get_backend_name()}' database.")
    old = sorted((p for p in config.BACKUP_DIR.iterdir() if p.name.startswith(prefix) and p.suffix in (".db", ".dump")), key=lambda p: p.stat().st_mtime, reverse=True)
    for p in old[config.BACKUP_KEEP:]:
        p.unlink(missing_ok=True)
    log.info("Database backup written to %s", dest)
    return dest


def backup_sqlite(url: str | None = None) -> Path | None:
    """Backwards-compatible wrapper: SQLite only, returns None for other databases or a missing file."""
    url = url or config.DATABASE_URL
    if not url.startswith("sqlite:///"):
        return None
    try:
        return backup_database(url)
    except BackupError:
        return None


def list_backups() -> list[Path]:
    return sorted((p for p in config.BACKUP_DIR.glob("*") if p.suffix in (".db", ".dump")), key=lambda p: p.stat().st_mtime, reverse=True) if config.BACKUP_DIR.exists() else []


@event.listens_for(Session, "before_flush")
def _check_text_lengths(session: Session, flush_context, instances) -> None:
    """Refuse over-long text with a clear message on every database (PostgreSQL would raise a raw error, SQLite would silently accept it)."""
    for obj in list(session.new) + list(session.dirty):
        table = getattr(obj, "__table__", None)
        if table is None:
            continue
        for col in table.columns:
            limit = getattr(col.type, "length", None)
            if limit and isinstance(col.type, String):
                v = getattr(obj, col.key, None)
                if isinstance(v, str) and len(v) > limit:
                    raise ValueError(f"{table.name}.{col.name}: text is {len(v)} characters; the maximum is {limit}.")


def dispose_all() -> None:
    for e in _engines.values():
        e.dispose()
    _engines.clear()
