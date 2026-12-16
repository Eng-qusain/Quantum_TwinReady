# Quantum TwinReady - Architecture, Schema, Plan, Dependencies

> Independent portfolio project. All data is fictional. Not an official Waha Oil Company application.
> No integration with Avocet, Hexagon, Autodesk, Petrel or any proprietary system is implemented or claimed.

## 1. Proposed architecture
Layered, modular monolith (one Streamlit process, SQLAlchemy persistence):

| Layer | Folder | Responsibility |
|---|---|---|
| Presentation | `app.py`, `views/` | Navigation (`st.navigation`), registers, dashboard, forms |
| Domain modules | `modules/` | Import and mapping (Phase 2); `validation_config`, `tag_validator`, `quality_engine`, `rule_admin` (Phase 3); `reconciliation`, `issue_manager` (Phase 4); `digital_twin` (Phase 5); `dashboard_data`, `reporting`, `report_render` (Phase 6) |
| Services | `services/` | Scoring, unit conversion, normalization, audit, sample data, bootstrap, UI helpers; `auth` / `auth_ui` (sign-in, roles), `env_check` (Pydantic environment validation) |
| Persistence | `database/` | Engine/sessions (`connection.py`), ORM (`models.py`), schema + reference seed (`schema.py`, `seed.py`) |
| Config | `config.py`, `.env.example` | Paths, DB URL, vocabularies, default TAG prefixes/pattern, KPI weights |

Principles: original source rows are immutable (`source_records`); normalized records are separate; validation rules live in the DB
(configurable); nothing is silently discarded or overwritten; every important change goes through a transaction (`session_scope`) and the audit log.
Future integration points: the `import_manager` input adapters and the `reporting` output adapters are the intended seams for external engineering systems.

> Page scripts are in `views/` (not `pages/`) on purpose: Streamlit auto-runs a `pages/` folder's files directly on deep links, bypassing `app.py` (bootstrap + navigation).

## 2. Database schema (25 tables)
```
fields 1-* facilities 1-* areas                      (Company -> Field -> Facility -> Area; System is an attribute of assets)
import_batches 1-* source_records                      (raw JSON per imported row, never modified)
assets, wells, pipelines, equipment, valves,
instruments, documents, model_objects                  (each: field_id/facility_id/area_id FKs + import_batch_id + source_record_id + is_fictional)
validation_rules 1-* validation_results *-1 import_batches
validation_results 0..1-* data_quality_issues 1-* issue_history   (append-only audit trail)
users, audit_logs
validation_runs 1-* validation_results                  (saved engine runs: KPI snapshot, weights, rule configuration)
app_settings                                           (KPI weights and other editable settings)
document_extracts                                      (reference data read from datasheets, line lists, P&ID tag lists)
reconciliation_reviews 0..1-1 data_quality_issues      (reviewer decisions; the issue table also records source_type/source_key)
twin_readiness_runs 1-* twin_readiness_results         (saved Digital Twin data-readiness assessments, per-asset outcome)
```
Design decisions: TAG columns are **indexed but not unique** (legacy duplicates must load so they can be detected); measurement values have
**no CHECK constraints** (validity is a validation-engine concern); issue status/severity/priority have CHECK constraints; SQLite foreign keys are
enforced via `PRAGMA foreign_keys=ON`; units are stored beside values (`pressure_unit`, `temperature_unit`, `unit`).

## 3. Development plan
| Phase | Scope | Status |
|---|---|---|
| 1 | Setup, schema, sample data, navigation, read-only registers, dashboard preview, config page | **Done** |
| 2 | CSV/Excel import, preview, column mapping, rejected-record report | **Done** |
| 3 | TAG validation engine, five KPIs with weights, filters, rule/pattern/prefix/mandatory-field/weight configuration | **Done** |
| 4 | Reconciliation (6 comparisons, side-by-side exceptions, reviews) and issue management (enforced workflow, audit trail) | **Done** |
| 5 | Digital Twin readiness (checks, statuses, score, settings, saved runs, issues) | **Done** |
| 6 | Full dashboard charts; eight Excel and PDF reports | Done |
| 7 | Hardening: PostgreSQL verified live, backups, sign-in and roles, environment validation, final documentation | Done |

## 4. Dependencies
Python 3.11+; streamlit, pandas, numpy, pydantic, SQLAlchemy 2, plotly, openpyxl, XlsxWriter, reportlab, pytest. Optional: psycopg2-binary (PostgreSQL).
`xlrd` is an optional extra for legacy `.xls` files (not in requirements.txt).

## 5. Phase 7 additions
* **Databases:** SQLite (default) and PostgreSQL 16 both run the application and the whole test suite. Raw SQL uses `text()` with bound parameters; text length limits are checked in one place (`before_flush`) so both databases behave the same; schema upgrades use dialect-aware DDL.
* **Backups:** `database/connection.py::backup_database` (SQLite backup API / `pg_dump -Fc`), retention, and a reset that is refused when the backup fails.
* **Access control:** `users` gained password hash, lockout and last-login columns; `services/auth.py` (hashing, lockout, user administration, permission matrix) and `services/auth_ui.py` (login gate, `require`, signed-in identity). Roles and permissions are in `config.PERMISSIONS`.
* **Configuration safety:** `services/env_check.py` validates `TWINREADY_*` settings with Pydantic; `config.py` tolerates malformed numbers so the check can report them.
* **Verification:** three Python/library environments, PostgreSQL, and `tools/browser_walkthrough.py` in a real browser.
