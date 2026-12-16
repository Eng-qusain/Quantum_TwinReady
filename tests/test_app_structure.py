import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_navigation_targets_exist_and_no_auto_discovered_pages_dir():
    src = (ROOT / "app.py").read_text()
    targets = re.findall(r'st\.Page\("([^"]+)"', src)
    assert len(targets) == 15                                  # all required navigation entries
    assert all((ROOT / t).is_file() for t in targets)
    assert not (ROOT / "pages").exists(), "views/ is auto-run by Streamlit on deep links and bypasses app.py"
    assert "expanded=True" in src                              # all 15 entries visible, none hidden behind 'View more'


def test_every_view_is_in_navigation():
    src = (ROOT / "app.py").read_text()
    on_disk = {f"views/{p.name}" for p in (ROOT / "views").glob("*.py")}
    assert on_disk == set(re.findall(r'st\.Page\("([^"]+)"', src))


def test_charts_go_through_the_version_tolerant_helper():
    """st.plotly_chart(width='stretch') shows a deprecation banner on Streamlit 1.50; views must use ui_helpers.show_chart instead."""
    for f in (ROOT / "views").glob("*.py"):
        src = f.read_text()
        assert ".plotly_chart(" not in src, f"{f.name} calls plotly_chart directly"


def test_no_startup_or_cached_spinner_elements():
    """A spinner (or any element) that exists on the first run but not later makes Streamlit 1.50 reset the active tab once.
    The cached boot step and every cached helper therefore run silently."""
    app = (ROOT / "app.py").read_text()
    assert "st.spinner(" not in app and "show_spinner=False" in app
    for f in list((ROOT / "views").glob("*.py")) + [ROOT / "services" / "ui_helpers.py"]:
        assert 'show_spinner="' not in f.read_text(), f"{f.name}: cached function with a spinner message"
