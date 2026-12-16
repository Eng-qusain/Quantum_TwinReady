"""Every page of the real Streamlit app renders without an exception (including the new Phase 5 page and configuration tab)."""
import os
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PAGES = re.findall(r'st\.Page\("([^"]+)"', (ROOT / "app.py").read_text())


@pytest.fixture(scope="module")
def preserve_modules_for_module():
    prefixes = ("database", "services", "modules")
    saved = {n: mod for n, mod in sys.modules.items() if n == "config" or n.startswith(prefixes)}
    yield
    for n in [n for n in sys.modules if n == "config" or n.startswith(prefixes)]:
        del sys.modules[n]
    sys.modules.update(saved)


@pytest.fixture(scope="module")
def app_env(tmp_path_factory, preserve_modules_for_module):
    d = tmp_path_factory.mktemp("appdata")
    os.environ["TWINREADY_DATA_DIR"] = str(d)
    from tests.conftest import fresh_database_url
    os.environ["TWINREADY_DATABASE_URL"] = fresh_database_url(d)           # SQLite file, or a new PostgreSQL schema when TWINREADY_TEST_DATABASE_URL is set
    yield
    os.environ.pop("TWINREADY_DATA_DIR"); os.environ.pop("TWINREADY_DATABASE_URL")


def test_all_pages_render(app_env):
    pytest.importorskip("streamlit.testing.v1")
    from tests.conftest import reset_app_process_state
    reset_app_process_state()
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=120)
    at.run()
    assert not at.exception, at.exception
    for page in PAGES:
        at.switch_page(page); at.run()
        assert not at.exception, (page, [e.value for e in at.exception])
    at.switch_page("views/twin_readiness.py"); at.run()
    assert any(m.label == "Overall readiness" and m.value == "Not Ready" for m in at.metric)
    next(b for b in at.button if b.label == "Save readiness assessment").click().run()          # the save workflow works end to end
    assert not at.exception and any("Saved TWN-" in str(x.value) for x in at.success)
    next(c for c in at.checkbox if c.label.startswith("I confirm creating up to")).check().run()   # bulk issue creation from readiness findings
    next(b for b in at.button if b.label == "Create issues for findings shown").click().run()
    assert not at.exception and any("Created" in str(x.value) and "issue" in str(x.value) for x in at.success)
    at.switch_page("views/issues.py"); at.run()
    assert not at.exception
    at.switch_page("views/settings.py"); at.run()
    next(b for b in at.button if b.label == "Save readiness settings").click().run()
    assert not at.exception and any("Readiness settings saved" in str(x.value) for x in at.success)


def test_reports_page_builds_and_offers_downloads(app_env):
    import sys
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=180)
    at.run()
    at.switch_page("views/reports.py"); at.run()
    assert not at.exception, at.exception
    at.selectbox(key="rep_key").select("twin_readiness").run()
    next(b for b in at.button if b.label == "Build selected report").click().run()
    assert not at.exception, at.exception
    assert any(h.value == "Digital Twin Readiness Report" for h in at.subheader)
    assert len(at.dataframe) >= 3
    next(b for b in at.button if b.label == "Build all eight reports (ZIP)").click().run()
    assert not at.exception, at.exception
    assert "rep_zip" in at.session_state and len(at.session_state["rep_zip"]["bytes"]) > 100_000


def test_dashboard_snapshot_adds_trend_points(app_env):
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=180)
    at.run()
    at.switch_page("views/dashboard.py"); at.run()
    assert not at.exception and any("No saved validation runs" in str(i.value) for i in at.info)
    next(b for b in at.button if b.label == "Save snapshot").click().run()
    assert not at.exception, at.exception
    assert not any("No saved validation runs" in str(i.value) for i in at.info)


def test_reports_page_scope_widgets_drive_the_report(app_env):
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=180)
    at.run()
    at.switch_page("views/reports.py"); at.run()
    at.multiselect(key="rep_fields").select("Samah Field").run()
    at.checkbox(key="rep_use_dates").check().run()
    at.selectbox(key="rep_key").select("data_quality").run()
    next(b for b in at.button if b.label == "Build selected report").click().run()
    assert not at.exception, at.exception
    rep = at.session_state["rep_single"]["report"]
    assert "Field: Samah Field" in rep.scope_text and "Dates:" in rep.scope_text
