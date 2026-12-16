"""Phase 7: the running app with access control ON (TWINREADY_AUTH=1): login gate, roles, identity, sign-out."""
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.usefixtures("preserve_app_modules")
ROOT = Path(__file__).resolve().parents[1]
ADMIN_PW = "Initial-Secret-Pass-1"
USER_PW = "Another-Secret-Pass-7"


def start(monkeypatch, tmp_path, admin_pw=ADMIN_PW):
    from streamlit.testing.v1 import AppTest
    from tests.conftest import fresh_database_url
    monkeypatch.setenv("TWINREADY_AUTH", "1")
    monkeypatch.setenv("TWINREADY_PBKDF2_ITERATIONS", "1000")
    monkeypatch.setenv("TWINREADY_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TWINREADY_DATABASE_URL", fresh_database_url(tmp_path))
    if admin_pw:
        monkeypatch.setenv("TWINREADY_ADMIN_PASSWORD", admin_pw)
    else:
        monkeypatch.delenv("TWINREADY_ADMIN_PASSWORD", raising=False)
    from tests.conftest import reset_app_process_state
    reset_app_process_state()                                  # the one-time bootstrap is cached per process; each app instance has its own database
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=180)
    at.run()
    return at


def sign_in(at, user, pw):
    at.text_input[0].set_value(user)
    at.text_input[1].set_value(pw)
    next(b for b in at.button if b.label == "Sign in").click().run()
    return at


def add_users(roles):
    from database.connection import get_engine, session_scope
    from services import auth
    with session_scope(get_engine()) as s:
        for name, role in roles.items():
            auth.create_user(s, name, name, role, USER_PW, by="test")


def errors(at):
    return " ".join(str(e.value) for e in at.error)


def test_nothing_renders_before_sign_in_and_wrong_passwords_are_refused(monkeypatch, tmp_path):
    at = start(monkeypatch, tmp_path)
    assert not at.exception and [t.label for t in at.text_input] == ["User name", "Password"] and not at.metric
    sign_in(at, "admin", "not-the-password")
    assert "Invalid user name or password." in errors(at) and not at.metric
    sign_in(at, "nobody", "not-the-password")
    assert "Invalid user name or password." in errors(at)
    sign_in(at, "admin", ADMIN_PW)
    assert not at.exception and at.metric and any("Signed in as **admin**" in str(x.value) for x in at.sidebar.markdown)


def test_refuses_to_start_unprotected_without_an_administrator_password(monkeypatch, tmp_path):
    at = start(monkeypatch, tmp_path, admin_pw="")
    assert "TWINREADY_ADMIN_PASSWORD" in errors(at) and not at.metric and not at.text_input


def test_roles_limit_pages_and_actions_and_fix_the_identity(monkeypatch, tmp_path):
    at = start(monkeypatch, tmp_path)
    add_users({"vera": "Viewer", "sam": "Data Steward", "rita": "Reviewer"})
    # ---- viewer: can read and build reports, cannot import, configure, or save runs
    sign_in(at, "vera", USER_PW)
    assert not at.exception and at.metric
    for page, allowed in (("views/settings.py", False), ("views/imports.py", False), ("views/reports.py", True), ("views/twin_readiness.py", True)):
        at.switch_page(page); at.run()
        assert not at.exception, (page, at.exception)
        assert ("does not allow access" in errors(at)) is (not allowed), (page, errors(at))
    save = next(b for b in at.button if b.label == "Save readiness assessment")
    assert save.disabled
    at.switch_page("views/validation.py"); at.run()
    who = next(t for t in at.text_input if t.label == "Run by")
    assert who.value == "vera" and who.disabled                                         # identity comes from the login, not from typing
    # ---- steward: may import, may not configure
    at2 = start(monkeypatch, tmp_path / "s")
    add_users({"sam": "Data Steward"})
    sign_in(at2, "sam", USER_PW)
    at2.switch_page("views/imports.py"); at2.run()
    assert not at2.exception and "does not allow access" not in errors(at2)
    at2.switch_page("views/settings.py"); at2.run()
    assert "does not allow access" in errors(at2)
    at2.switch_page("views/twin_readiness.py"); at2.run()
    assert not next(b for b in at2.button if b.label == "Save readiness assessment").disabled


def test_reviewer_can_verify_but_not_import_and_admin_sees_user_management(monkeypatch, tmp_path):
    at = start(monkeypatch, tmp_path)
    add_users({"rita": "Reviewer"})
    sign_in(at, "rita", USER_PW)
    at.switch_page("views/imports.py"); at.run()
    assert "does not allow access" in errors(at)
    at.switch_page("views/issues.py"); at.run()
    assert not at.exception and any("Working as" == t.label and t.disabled and t.value == "rita" for t in at.sidebar.text_input)
    at3 = start(monkeypatch, tmp_path / "a")
    sign_in(at3, "admin", ADMIN_PW)
    at3.switch_page("views/settings.py"); at3.run()
    assert not at3.exception and "does not allow access" not in errors(at3)
    assert any("Users and access" in str(t.label) for t in at3.tabs)
    assert any(df.value is not None and "can_log_in" in df.value.columns for df in at3.dataframe)


def test_sign_out_returns_to_the_login_form_and_is_audited(monkeypatch, tmp_path):
    at = start(monkeypatch, tmp_path)
    sign_in(at, "admin", ADMIN_PW)
    next(b for b in at.sidebar.button if b.label == "Sign out").click().run()
    # Signed-out state: login form present, no data on screen, no session user. (Streamlit 1.50's AppTest keeps stale sidebar widgets in its
    # tree after a sign-out; a real browser clears them - checked in tools/browser_walkthrough.py / the real-browser run - so the exact widget list is not asserted.)
    labels = [t.label for t in at.text_input]
    assert "User name" in labels and "Password" in labels and not at.metric and "auth_user" not in at.session_state
    import pandas as pd
    from database.connection import get_engine
    with get_engine().connect() as c:
        acts = set(pd.read_sql("SELECT action FROM audit_logs", c)["action"])
    assert {"login_success", "logout", "admin_password_initialised"} <= acts
