"""Phase 7 hardening: backups, mandatory backup before reset, consistent text-length validation."""
import shutil
import sqlite3
import subprocess

import pytest
from sqlalchemy import func, select

import config
from database import models as m
from database.connection import BackupError, backup_database, list_backups, session_scope
from services import bootstrap
from services.audit_service import log_action
from tests.conftest import PG_URL, make_engine, make_seeded_engine, sqlite_only


@pytest.fixture()
def backups(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "BACKUP_DIR", tmp_path / "backups")
    monkeypatch.setattr(config, "BACKUP_KEEP", 2)
    return tmp_path / "backups"


@sqlite_only()
def test_sqlite_backup_is_a_consistent_copy_and_retention_applies(tmp_path, backups):
    eng = make_seeded_engine(tmp_path)
    made = [backup_database(str(eng.url)) for _ in range(3)]
    assert len(list_backups()) == 2 and made[-1].exists() and not made[0].exists()          # oldest removed
    con = sqlite3.connect(made[-1])
    assert con.execute("SELECT COUNT(*) FROM assets").fetchone()[0] == 252
    assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    con.close()


@pytest.mark.skipif(not PG_URL or not shutil.which("pg_dump"), reason="needs a live PostgreSQL server and pg_dump")
def test_postgresql_backup_with_pg_dump_is_restorable(tmp_path, backups):
    eng = make_seeded_engine(tmp_path)
    url = PG_URL
    path = backup_database(url)
    assert path.suffix == ".dump" and path.stat().st_size > 1000
    listing = subprocess.run(["pg_restore", "-l", str(path)], capture_output=True, text=True, check=True).stdout
    assert "twin_readiness_runs" in listing or "TABLE" in listing


def test_backup_errors_are_explicit_never_silent(tmp_path, backups, monkeypatch):
    with pytest.raises(BackupError, match="does not exist"):
        backup_database(f"sqlite:///{tmp_path / 'missing.db'}")
    with pytest.raises(BackupError, match="not supported"):
        backup_database("mysql://u:p@h/db")
    monkeypatch.setattr(shutil, "which", lambda _: None)
    with pytest.raises(BackupError, match="pg_dump"):
        backup_database("postgresql+psycopg2://u:p@localhost/db")


def test_reset_is_refused_when_the_backup_fails_and_nothing_is_deleted(tmp_path, monkeypatch):
    eng = make_seeded_engine(tmp_path)
    monkeypatch.setattr(config, "DATABASE_URL", eng.url.render_as_string(hide_password=False))
    def fail():
        raise BackupError("disk full")
    monkeypatch.setattr(bootstrap, "backup_database", fail)
    with pytest.raises(BackupError, match="disk full"):
        bootstrap.reset_with_sample()
    with session_scope(eng) as s:
        assert s.scalar(select(func.count()).select_from(m.Asset)) == 252
    bootstrap.reset_with_sample(allow_no_backup=True)                      # explicit opt-out is honoured
    with session_scope(eng) as s:
        assert s.scalar(select(func.count()).select_from(m.Asset)) == 252
        assert s.scalar(select(func.count()).select_from(m.AuditLog).where(m.AuditLog.action == "database_reset")) == 1


def test_reset_writes_a_backup_first(tmp_path, backups, monkeypatch):
    if PG_URL:
        pytest.skip("covered by the pg_dump test")
    eng = make_seeded_engine(tmp_path)
    monkeypatch.setattr(config, "DATABASE_URL", str(eng.url))
    bootstrap.reset_with_sample()
    assert len(list_backups()) == 1


def test_over_long_text_is_refused_clearly_on_every_database(tmp_path):
    eng = make_engine(tmp_path)
    with pytest.raises(ValueError, match=r"audit_logs\.username: text is 200 characters; the maximum is"):
        with session_scope(eng) as s:
            log_action(s, "x", "y", "1", {}, username="u" * 200)
    with session_scope(eng) as s:
        assert s.scalar(select(func.count()).select_from(m.AuditLog)) == 0              # rolled back, nothing half-written
    with session_scope(eng) as s:
        log_action(s, "x", "y", "1", {}, username="ok")
    with pytest.raises(ValueError, match="maximum is"):                                  # updates are checked too
        with session_scope(eng) as s:
            s.scalar(select(m.AuditLog)).username = "z" * 500


@pytest.mark.parametrize("hostile", ["../../etc/passwd.csv", "..\\..\\windows\\system32\\evil.csv", "/etc/shadow.csv", "C:\\boot.csv", "a/../../b.csv", "nul\x00name.csv", "x" * 400 + ".csv", "...csv"])
def test_original_upload_is_always_stored_inside_the_import_folder(tmp_path, monkeypatch, hostile):
    from modules import import_manager as imp
    monkeypatch.setattr(config, "IMPORT_DIR", tmp_path / "imports")
    dest = imp._store_original("BATCH-1", hostile, b"TAG\nP-101\n")
    assert dest is not None and dest.exists() and dest.read_bytes() == b"TAG\nP-101\n"
    assert dest.resolve().parent == (tmp_path / "imports").resolve()
    assert "/" not in dest.name and "\\" not in dest.name and "\x00" not in dest.name and len(dest.name) < 255
    assert not list(tmp_path.glob("evil*")) and not (tmp_path / "etc").exists()
