"""Phase 7 operations: optional .env file, and the administrator command-line tool."""
import os
from datetime import timedelta

import pytest
from sqlalchemy import select

import config
from database import models as m
from database.connection import session_scope
from services import auth, auth_cli


@pytest.fixture(autouse=True)
def fast_hashes(monkeypatch):
    monkeypatch.setattr(config, "PBKDF2_ITERATIONS", 1000)


# ------------------------------------------------------------------ .env
def test_dotenv_sets_only_twinready_names_and_real_environment_wins(tmp_path, monkeypatch):
    f = tmp_path / ".env"
    f.write_text("# comment\n\nTWINREADY_MAX_UPLOAD_MB=40\nTWINREADY_LOG_LEVEL=\"DEBUG\"\nTWINREADY_AUTH='1'\nPATH=/evil\nnot a line\nTWINREADY_BACKUP_KEEP = 7 \n"
                 "TWINREADY_ALREADY=from-file\nlowercase=1\nTWINREADY_EMPTY=\nTWINREADY_Q=\"unterminated\n", encoding="utf-8")
    for k in ("TWINREADY_MAX_UPLOAD_MB", "TWINREADY_LOG_LEVEL", "TWINREADY_AUTH", "TWINREADY_BACKUP_KEEP", "TWINREADY_EMPTY", "TWINREADY_Q"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("TWINREADY_ALREADY", "from-environment")
    old_path = os.environ["PATH"]
    done = config.load_dotenv(f)
    assert os.environ["TWINREADY_MAX_UPLOAD_MB"] == "40" and os.environ["TWINREADY_LOG_LEVEL"] == "DEBUG" and os.environ["TWINREADY_AUTH"] == "1"
    assert os.environ["TWINREADY_BACKUP_KEEP"] == "7" and os.environ["TWINREADY_EMPTY"] == ""
    assert os.environ["TWINREADY_ALREADY"] == "from-environment"          # the real environment overrides the file
    assert os.environ["PATH"] == old_path and "lowercase" not in os.environ   # nothing outside TWINREADY_* is touched
    assert "TWINREADY_ALREADY" not in done and "TWINREADY_MAX_UPLOAD_MB" in done
    for k in done:
        monkeypatch.delenv(k, raising=False)


def test_tests_ignore_a_local_dotenv_file():
    assert os.environ.get("TWINREADY_NO_DOTENV") == "1"                       # set in conftest, honoured by config.py


def test_missing_or_unreadable_dotenv_is_not_an_error(tmp_path):
    assert config.load_dotenv(tmp_path / "nope.env") == [] and config.load_dotenv(tmp_path) == []


def test_example_file_matches_what_the_checker_accepts(monkeypatch):
    from pathlib import Path
    from services.env_check import check_environment
    lines = [l for l in (Path(config.BASE_DIR) / ".env.example").read_text().splitlines() if l and not l.startswith("#")]
    env = dict(l.split("=", 1) for l in lines)
    assert env and check_environment(env) == []


# ------------------------------------------------------------------ account CLI
@pytest.fixture()
def cli(engine, monkeypatch):
    monkeypatch.setattr(config, "DATABASE_URL", engine.url.render_as_string(hide_password=False))
    lines: list[str] = []

    def run(*args, passwords=()):
        it = iter(passwords)
        code = auth_cli.main(list(args), ask=lambda _prompt: next(it), out=lines.append)
        return code, "\n".join(lines)
    run.engine = engine
    return run


def mk_admin(eng, name="boss", pw="Long-Secret-Pass-1"):
    with session_scope(eng) as s:
        auth.create_user(s, name, name, "Administrator", pw, by="test")


def login(eng, u, p):
    with session_scope(eng) as s:
        return auth.authenticate(s, u, p).user is not None


def test_cli_resets_a_forgotten_sole_administrator_password_and_clears_the_lock(cli):
    mk_admin(cli.engine)
    for _ in range(config.MAX_FAILED_LOGINS):
        login(cli.engine, "boss", "wrong-password-1")
    assert login(cli.engine, "boss", "Long-Secret-Pass-1") is False                                  # locked
    code, out = cli("set-password", "boss", passwords=["Fresh-Recovery-Pass-9", "Fresh-Recovery-Pass-9"])
    assert code == 0 and "Password changed" in out and "Fresh-Recovery" not in out
    assert login(cli.engine, "boss", "Fresh-Recovery-Pass-9") is True and login(cli.engine, "boss", "Long-Secret-Pass-1") is False


def test_cli_refuses_mismatched_weak_and_unknown(cli):
    mk_admin(cli.engine)
    assert cli("set-password", "boss", passwords=["Fresh-Recovery-Pass-9", "different-password-1"])[0] == 1
    code, out = cli("set-password", "boss", passwords=["short", "short"])
    assert code == 1 and "at least" in out
    code, out = cli("set-password", "ghost", passwords=["Fresh-Recovery-Pass-9"] * 2)
    assert code == 1 and "not found" in out
    assert login(cli.engine, "boss", "Long-Secret-Pass-1") is True                                  # nothing changed


def test_cli_unlock_add_admin_and_list_never_show_secrets(cli):
    mk_admin(cli.engine)
    with session_scope(cli.engine) as s:
        u = s.scalar(select(m.User).where(m.User.username == "boss"))
        u.locked_until = m.utcnow() + timedelta(minutes=9)
    assert "True" in cli("list")[1].splitlines()[1] or "locked" in cli("list")[1]
    assert cli("unlock", "boss")[0] == 0 and login(cli.engine, "boss", "Long-Secret-Pass-1") is True
    assert cli("add-admin", "second", passwords=["Delta-Strong-Pass-44"] * 2)[0] == 0 and login(cli.engine, "second", "Delta-Strong-Pass-44") is True
    code, out = cli("add-admin", "reviewer", passwords=["Omega-Strong-Pass-55"] * 2)           # promotes an existing demo user
    assert code == 0
    with session_scope(cli.engine) as s:
        assert s.scalar(select(m.User).where(m.User.username == "reviewer")).role == "Administrator"
    listing = cli("list")[1]
    assert "pbkdf2" not in listing and "Strong" not in listing and "Long-Secret" not in listing
    import pandas as pd
    from sqlalchemy import text
    with cli.engine.connect() as c:
        acts = pd.read_sql(text("SELECT username, action FROM audit_logs"), c)
    assert {"password_reset", "user_unlocked", "user_created", "user_role_changed"} <= set(acts["action"]) and "cli" in set(acts["username"])


def test_cli_usage_errors(cli):
    assert cli()[0] == 2 and cli("explode")[0] == 2 and cli("set-password")[0] == 2 and cli("list", "extra")[0] == 2
