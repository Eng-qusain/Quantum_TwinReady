"""Phase 7: authentication, lockout, user administration and the role/permission matrix."""
from datetime import timedelta

import pandas as pd
import pytest
from sqlalchemy import select, text

import config
from database import models as m
from database.connection import session_scope
from services import auth


@pytest.fixture(autouse=True)
def fast_hashes(monkeypatch):
    monkeypatch.setattr(config, "PBKDF2_ITERATIONS", 1000)


GOOD = "Correct-Horse-9"


def login(eng, u, p):
    with session_scope(eng) as s:
        r = auth.authenticate(s, u, p)
        return r.user is not None, r.error


def mk(eng, name="alice", role="Data Steward", pw=GOOD):
    with session_scope(eng) as s:
        auth.create_user(s, name, name.title(), role, pw, by="admin")


# ------------------------------------------------------------------ passwords
def test_hash_format_salt_and_verification():
    a, b = auth.hash_password(GOOD), auth.hash_password(GOOD)
    assert a != b and a.startswith("pbkdf2_sha256$1000$") and GOOD not in a
    assert auth.verify_password(GOOD, a) and not auth.verify_password(GOOD + "x", a) and not auth.verify_password("", a)
    assert not auth.verify_password(GOOD, None) and not auth.verify_password(GOOD, "garbage") and not auth.verify_password(GOOD, "md5$1$a$b")


@pytest.mark.parametrize("pw,why", [("short1", "at least"), ("a" * 300, "at most"), ("alicealice-1X", "user name"), ("aaaaaaaaaaaa", "repetitive")])
def test_password_policy(pw, why):
    with pytest.raises(auth.AuthError, match=why):
        auth.validate_password(pw, "alice")
    auth.validate_password(GOOD, "alice")


# ------------------------------------------------------------------ login, failures, lockout
def test_login_success_and_generic_failures(engine):
    mk(engine)
    assert login(engine, "alice", GOOD) == (True, None)
    assert login(engine, "ALICE", GOOD)[0] is True                                   # user names are case-insensitive
    bad = login(engine, "alice", "wrong-password-1")
    unknown = login(engine, "nobody", "wrong-password-1")
    assert bad == unknown == (False, "Invalid user name or password.")             # same message: no user enumeration
    with session_scope(engine) as s:
        u = s.scalar(select(m.User).where(m.User.username == "alice"))
        assert u.failed_logins == 1 and u.last_login is not None                    # the failure was counted
    assert login(engine, "alice", GOOD)[0] is True
    with session_scope(engine) as s:
        assert s.scalar(select(m.User).where(m.User.username == "alice")).failed_logins == 0      # and a success resets it


def test_lockout_after_repeated_failures_even_for_the_right_password(engine):
    mk(engine)
    for _ in range(config.MAX_FAILED_LOGINS):
        assert login(engine, "alice", "wrong-password-1")[0] is False
    ok, err = login(engine, "alice", GOOD)
    assert ok is False and "Too many failed attempts" in err
    with session_scope(engine) as s:
        u = s.scalar(select(m.User).where(m.User.username == "alice"))
        assert u.locked_until > m.utcnow()
        u.locked_until = m.utcnow() - timedelta(seconds=1)                           # the lock expires
    assert login(engine, "alice", GOOD)[0] is True


def test_inactive_and_password_less_accounts_cannot_log_in(engine):
    mk(engine)
    with session_scope(engine) as s:
        auth.set_active(s, "alice", False, by="admin")
    assert login(engine, "alice", GOOD)[0] is False
    with session_scope(engine) as s:
        assert s.scalar(select(m.User).where(m.User.username == "data.steward")).password_hash is None      # seeded demo users have no password
    assert login(engine, "data.steward", "")[0] is False and login(engine, "data.steward", "anything-at-all")[0] is False


def test_audit_trail_records_events_but_never_passwords(engine):
    mk(engine, pw="Secret-Value-77")
    login(engine, "alice", "Secret-Value-77"); login(engine, "alice", "Wrong-Guess-55"); login(engine, "ghost", "Another-Guess-1")
    with session_scope(engine) as s:
        auth.set_password(s, "alice", "Brand-New-Pass-3", by="alice", old_password="Secret-Value-77")
    with engine.connect() as c:
        logs = pd.read_sql(text("SELECT username, action, entity_id, details FROM audit_logs"), c)
    assert {"user_created", "login_success", "login_failed", "password_changed"} <= set(logs["action"])
    blob = logs.astype(str).to_string()
    for secret in ("Secret-Value-77", "Wrong-Guess-55", "Another-Guess-1", "Brand-New-Pass-3"):
        assert secret not in blob
    assert "pbkdf2" not in blob


# ------------------------------------------------------------------ user administration
def test_create_user_validation(engine):
    with session_scope(engine) as s:
        for name in ("a", "-bad", "bad name", "x" * 61, "semi;colon", ""):
            with pytest.raises(auth.AuthError):
                auth.create_user(s, name, "x", "Viewer", GOOD, by="admin")
        with pytest.raises(auth.AuthError, match="Role"):
            auth.create_user(s, "carol", "x", "Superuser", GOOD, by="admin")
    mk(engine, "carol", "Viewer")
    with session_scope(engine) as s:
        with pytest.raises(auth.AuthError, match="already exists"):
            auth.create_user(s, "CAROL", "x", "Viewer", GOOD, by="admin")


def test_last_administrator_cannot_be_demoted_or_deactivated(engine):
    mk(engine, "boss", "Administrator")
    with session_scope(engine) as s:
        with pytest.raises(auth.AuthError, match="last active administrator"):
            auth.set_role(s, "boss", "Viewer", by="boss")
    with session_scope(engine) as s:
        with pytest.raises(auth.AuthError, match="last active administrator"):
            auth.set_active(s, "boss", False, by="boss")
    mk(engine, "boss2", "Administrator")
    with session_scope(engine) as s:
        auth.set_role(s, "boss", "Viewer", by="boss2")
        auth.set_active(s, "boss", False, by="boss2")


def test_change_password_requires_the_old_one_and_clears_a_lock(engine):
    mk(engine)
    with session_scope(engine) as s:
        with pytest.raises(auth.AuthError, match="current password"):
            auth.set_password(s, "alice", "Another-Pass-42", by="alice", old_password="wrong-old-pass")
    for _ in range(config.MAX_FAILED_LOGINS):
        login(engine, "alice", "wrong-password-1")
    with session_scope(engine) as s:
        auth.set_password(s, "alice", "Another-Pass-42", by="admin")               # administrator reset: no old password, lock cleared
    assert login(engine, "alice", "Another-Pass-42")[0] is True and login(engine, "alice", GOOD)[0] is False


# ------------------------------------------------------------------ first administrator
def test_admin_password_comes_only_from_the_environment(engine, monkeypatch):
    monkeypatch.delenv("TWINREADY_ADMIN_PASSWORD", raising=False)
    with session_scope(engine) as s:
        with pytest.raises(auth.AuthConfigError, match="TWINREADY_ADMIN_PASSWORD"):
            auth.ensure_admin_password(s)
    monkeypatch.setenv("TWINREADY_ADMIN_PASSWORD", "weak")
    with session_scope(engine) as s:
        with pytest.raises(auth.AuthConfigError, match="not acceptable"):
            auth.ensure_admin_password(s)
    monkeypatch.setenv("TWINREADY_ADMIN_PASSWORD", "Initial-Secret-Pass-1")
    with session_scope(engine) as s:
        auth.ensure_admin_password(s)
    assert login(engine, "admin", "Initial-Secret-Pass-1")[0] is True
    with session_scope(engine) as s:
        auth.set_password(s, "admin", "Changed-Secret-Pass-2", by="admin", old_password="Initial-Secret-Pass-1")
    with session_scope(engine) as s:
        auth.ensure_admin_password(s)                                              # never overwrites an existing administrator password
    assert login(engine, "admin", "Changed-Secret-Pass-2")[0] is True and login(engine, "admin", "Initial-Secret-Pass-1")[0] is False


# ------------------------------------------------------------------ permissions
def test_permission_matrix():
    P = auth.can
    assert all(P("Administrator", p) for p in config.PERMISSIONS)
    assert P("Viewer", "view") and P("Viewer", "report") and not any(P("Viewer", p) for p in config.PERMISSIONS if p not in ("view", "report"))
    assert P("Data Steward", "import") and P("Data Steward", "issues_manage") and P("Data Steward", "save_run")
    assert not P("Data Steward", "issues_verify") and not P("Data Steward", "reconcile") and not P("Data Steward", "configure")
    assert P("Reviewer", "reconcile") and P("Reviewer", "issues_verify") and not P("Reviewer", "import") and not P("Reviewer", "issues_manage")
    assert not auth.can(None, "view") and not auth.can("Nonsense", "report")
    with pytest.raises(KeyError):
        auth.can("Viewer", "launch_missiles")
    t = auth.role_table()
    assert len(t) == len(config.PERMISSIONS) and set(t[0]) == {"permission", *config.ROLES}
    assert config.PERMISSIONS["issues_verify"] != config.PERMISSIONS["issues_manage"]       # whoever works an issue is not who verifies it


def test_demo_users_use_known_roles_and_a_viewer_exists(engine):
    with session_scope(engine) as s:
        roles = {u.username: u.role for u in s.scalars(select(m.User))}
    assert set(roles.values()) <= set(config.ROLES) and roles["viewer"] == "Viewer"
