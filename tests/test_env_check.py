"""Phase 7: environment validation with Pydantic (clear start-up messages, no tracebacks, no secrets echoed)."""
import subprocess
import sys

import pytest

from services.env_check import check_environment

pytestmark = pytest.mark.usefixtures("preserve_app_modules")


def test_defaults_and_valid_settings_pass():
    assert check_environment({}) == []
    ok = {"TWINREADY_DATABASE_URL": "postgresql+psycopg2://u:p@h/db", "TWINREADY_MAX_UPLOAD_MB": "50", "TWINREADY_BACKUP_KEEP": "5", "TWINREADY_LOG_LEVEL": "debug",
          "TWINREADY_AUTH": "On", "TWINREADY_PBKDF2_ITERATIONS": "600000", "TWINREADY_ADMIN_PASSWORD": "Whatever-Long-1"}
    assert check_environment(ok) == []
    assert check_environment({"TWINREADY_DATABASE_URL": "sqlite:////tmp/x.db"}) == []


@pytest.mark.parametrize("name,value,fragment", [
    ("TWINREADY_MAX_UPLOAD_MB", "abc", "valid integer"), ("TWINREADY_MAX_UPLOAD_MB", "0", "greater than or equal to 1"), ("TWINREADY_MAX_UPLOAD_MB", "5000", "less than or equal to 1024"),
    ("TWINREADY_BACKUP_KEEP", "-1", "greater than or equal to 1"), ("TWINREADY_LOG_LEVEL", "LOUD", "DEBUG"), ("TWINREADY_AUTH", "maybe", "must be one of"),
    ("TWINREADY_PBKDF2_ITERATIONS", "10", "greater than or equal to 1000"), ("TWINREADY_DATABASE_URL", "mysql://x/y", "sqlite:///")])
def test_each_bad_value_is_named_with_the_reason(name, value, fragment):
    problems = check_environment({name: value})
    assert len(problems) == 1 and problems[0].startswith(name + ":") and fragment in problems[0] and repr(value) in problems[0]


def test_all_problems_are_reported_together_and_secrets_are_never_echoed():
    p = check_environment({"TWINREADY_MAX_UPLOAD_MB": "x", "TWINREADY_AUTH": "maybe", "TWINREADY_BACKUP_KEEP": "0"})
    assert len(p) == 3
    assert not any("secret" in x for x in check_environment({"TWINREADY_ADMIN_PASSWORD": ["not", "a", "string-secret"]}))


def test_command_line_check():
    ok = subprocess.run([sys.executable, "-m", "services.env_check"], capture_output=True, text=True, env={"PATH": "/usr/bin", "TWINREADY_MAX_UPLOAD_MB": "7"})
    assert ok.returncode == 0 and "environment OK" in ok.stdout
    bad = subprocess.run([sys.executable, "-m", "services.env_check"], capture_output=True, text=True, env={"PATH": "/usr/bin", "TWINREADY_MAX_UPLOAD_MB": "seven"})
    assert bad.returncode == 1 and "TWINREADY_MAX_UPLOAD_MB" in bad.stdout


def test_config_imports_even_with_a_malformed_number(monkeypatch):
    import importlib
    import config
    monkeypatch.setenv("TWINREADY_MAX_UPLOAD_MB", "abc")
    monkeypatch.setenv("TWINREADY_BACKUP_KEEP", "")
    try:
        importlib.reload(config)
        assert config.MAX_UPLOAD_MB == 25 and config.BACKUP_KEEP == 20           # falls back; env_check reports the problem
    finally:
        monkeypatch.undo()
        importlib.reload(config)


def test_the_app_shows_the_problem_instead_of_crashing(monkeypatch, tmp_path):
    from streamlit.testing.v1 import AppTest
    from tests.conftest import reset_app_process_state
    from pathlib import Path
    monkeypatch.setenv("TWINREADY_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TWINREADY_MAX_UPLOAD_MB", "seven")
    reset_app_process_state()
    at = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=60)
    at.run()
    assert not at.exception and "TWINREADY_MAX_UPLOAD_MB" in " ".join(str(e.value) for e in at.error) and not at.metric
