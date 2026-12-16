# Testing

```bash
python -m pytest -q                                        # SQLite (default)
TWINREADY_TEST_DATABASE_URL=postgresql+psycopg2://user:pw@localhost/db python -m pytest -q     # PostgreSQL, one schema per test
```
Verified environments for this release: Python 3.12 (newest libraries), Python 3.12 (minimum libraries), Python 3.11.15 (minimum libraries) and PostgreSQL 16 with psycopg2.
Minimum libraries: Streamlit 1.50, pandas 2.2.2, NumPy 2.0, SQLAlchemy 2.0, Plotly 5.20, openpyxl 3.1, XlsxWriter 3.2, ReportLab 4.0.

| Area | Test files |
|---|---|
| Schema, sample data, upgrades | `test_schema.py`, `test_sample_data.py` |
| Import and mapping | `test_imports.py` |
| TAG validation, KPIs, scoring | `test_tags.py`, `test_quality.py`, `test_scoring.py` |
| Reconciliation and issues | `test_reconciliation.py`, `test_issues.py`, `test_integration.py` (data followed from import to verified closure) |
| Digital Twin readiness | `test_twin_readiness.py` |
| Dashboard and reports | `test_dashboard_data.py`, `test_reporting.py` |
| Security, backups, environment, `.env`, account CLI | `test_auth.py`, `test_hardening.py`, `test_env_check.py`, `test_dotenv_cli.py` |
| The running app (every page, workflows, roles) | `test_app_pages.py`, `test_app_auth.py` (Streamlit's page-test harness) |

Planted-defect tests fail if the engines miss any deliberately introduced defect (48 validation, 79 reconciliation, 21 readiness).

## Real-browser walkthrough (not part of pytest)
`tools/browser_walkthrough.py` drives a running app in Firefox through Selenium: it opens all 15 pages, fails on any Streamlit exception box, then runs the dashboard snapshot, a report build and a readiness save, saving screenshots. See the file header for set-up.
