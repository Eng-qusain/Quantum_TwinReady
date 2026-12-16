# Quantum TwinReady
**Oil & gas engineering data quality and Digital Twin readiness platform** - Python, Streamlit, Plotly, Pandas, SQLAlchemy, SQLite (PostgreSQL optional). Version 0.7.1.

> **Independent portfolio / demonstration project.** It is **not** an official Waha Oil Company application, uses no confidential Waha data, and does not integrate with Avocet, Hexagon, Autodesk, Petrel or any other proprietary system.
> All TAGs, equipment, documents and 3D objects are fictional; field names (Waha, Samah, Jalo, Faregh, Dahra, Es Sider Terminal) are public place names used as configurable sample locations.
> TAG formats and rules are demonstration examples, not approved Waha conventions. Replace them with your organisation's standards before any real use.

## Contents
1. [What it does](#1-what-it-does) - 2. [Install](#2-install) - 3. [First start](#3-first-start) - 4. [Configure it (administrator)](#4-configure-it-administrator) - 5. [Use it (end user)](#5-use-it-end-user)
6. [Reading the numbers](#6-reading-the-numbers) - 7. [Where things are](#7-where-things-are) - 8. [Troubleshooting](#8-troubleshooting) - 9. [Tests, size and layout](#9-tests-size-and-layout) - 10. [Suggested improvements](#10-suggested-improvements) - 11. [More documentation](#11-more-documentation)

---
## 1. What it does
It helps an engineering data specialist check that asset information (wells, pipelines, equipment, valves, instruments, documents, 3D model references) is accurate, complete, consistent and traceable, and ready for engineering systems and Digital Twin environments.

| Capability | In one line |
|---|---|
| **Import** | CSV/Excel upload, automatic column detection and mapping, preview, dry run, all-or-nothing import, history, rejected-record report. Nothing is silently dropped. |
| **Validate** | 27 configurable rules (TAGs, attributes, references, consistency, model objects) and five transparent KPIs: completeness, validity, uniqueness, consistency, referential integrity. |
| **Reconcile** | Compare registers with datasheets, line lists, P&IDs and the 3D model object register, side by side. Reviewers record a decision; nothing is overwritten. |
| **Manage issues** | Enforced workflow (Open to Closed), a different person verifies, full audit trail, nothing deleted. |
| **Digital Twin readiness** | Per asset: Ready / Ready with Warnings / Not Ready / Not Reviewed, with a transparent score. *Data* readiness only - not 3D visualization and not live integration. |
| **Dashboard and reports** | Charts for quality, issues, distribution, trend and closure rate; eight Excel and PDF reports. |
| **Operate** | SQLite or PostgreSQL, backups, optional sign-in with four roles, settings validation, audit log. |

The first launch loads a fictional sample dataset (252 assets, 32 wells, 55 lines, 60 equipment, 45 valves, 60 instruments, 219 documents, 152 simulated 3D objects) with deliberately planted problems so there is something to find.

---
## 2. Install
**You need:** Python 3.11 or newer (tested on 3.11 and 3.12) and about 500 MB of disk. No other software is needed for the default SQLite setup.

**Windows (PowerShell)**
```powershell
cd path\to\QuantumTwinReady
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
streamlit run app.py
```
**macOS / Linux**
```bash
cd path/to/QuantumTwinReady
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
streamlit run app.py
```
Streamlit prints a local address (normally `http://localhost:8501`) and opens it in your browser. Stop the app with `Ctrl+C` in the terminal; start it again later with the same two steps (activate the environment, `streamlit run app.py`).
If PowerShell blocks `Activate.ps1`, run `Set-ExecutionPolicy -Scope Process RemoteSigned` once in that window.

Optional extras: `pip install psycopg2-binary` (PostgreSQL), `pip install xlrd` (legacy `.xls` files), DejaVu Sans fonts (wider PDF character coverage).

## 3. First start
1. Run `streamlit run app.py` and open the address it prints.
2. **The database is created when the first page loads** (not when the server starts): `data/twinready.db` plus the fictional sample data. This takes a few seconds; wait for the **Executive Dashboard**.
3. In this default **local demo mode there is no login** - whoever opens the page acts as the local administrator. Turn on access control (section 4.3) before anyone else uses it.
4. Every page shows a banner that the data is fictional.

---
## 4. Configure it (administrator)
### 4.1 Settings
Settings are environment variables beginning `TWINREADY_`. Either set them in your terminal, or copy `.env.example` to `.env` (same folder as `app.py`) and edit it - the app reads it at start-up, and real environment variables override the file. **Do not commit `.env`** (it is git-ignored) and keep it readable only by the account that runs the app.
Check your settings any time: `python -m services.env_check` (a mistake is reported by name instead of crashing the app).

| Variable | Default | Meaning |
|---|---|---|
| `TWINREADY_DATABASE_URL` | `sqlite:///data/twinready.db` | `sqlite:///path` or `postgresql+psycopg2://user:pw@host:5432/db` |
| `TWINREADY_DATA_DIR` | `./data` | sample files, uploaded originals, exports, backups |
| `TWINREADY_MAX_UPLOAD_MB` | 25 | upload size limit (1-1024) |
| `TWINREADY_BACKUP_KEEP` | 20 | backups kept per database (1-1000) |
| `TWINREADY_LOG_LEVEL` | INFO | DEBUG, INFO, WARNING, ERROR, CRITICAL |
| `TWINREADY_AUTH` | off | `1` / `true` / `on` / `yes` turns on sign-in and roles |
| `TWINREADY_ADMIN_PASSWORD` | - | first administrator's password (see 4.3) |
| `TWINREADY_PBKDF2_ITERATIONS` | 600000 | password-hashing cost (1000-10,000,000) |

Setting a variable for one run - Windows PowerShell: `$env:TWINREADY_AUTH="1"` - macOS/Linux: `export TWINREADY_AUTH=1` - then `streamlit run app.py`.

### 4.2 PostgreSQL (optional, recommended for a team)
```bash
# on the database server
sudo -u postgres psql -c "CREATE USER twinready WITH PASSWORD 'choose-a-strong-one';"
sudo -u postgres psql -c "CREATE DATABASE twinready OWNER twinready;"
# on the app machine
pip install psycopg2-binary
```
Then set `TWINREADY_DATABASE_URL=postgresql+psycopg2://twinready:PASSWORD@HOST:5432/twinready` and start the app; the tables are created on the first page load.
Backups from PostgreSQL need the PostgreSQL client tools (`pg_dump`) on the PATH. Verified on PostgreSQL 16.

### 4.3 Turn on sign-in, create users, assign roles
1. Choose an administrator password: **at least 10 characters**, must not contain the user name (`admin`), not just a few repeated characters.
2. Set both variables and restart:
   `TWINREADY_AUTH=1` and `TWINREADY_ADMIN_PASSWORD=your-long-password` (Windows: `$env:...`; or put them in `.env`).
   The password is used only while no administrator has one; it never overwrites an existing password, so you can remove it from the environment afterwards. Without it (and with no administrator password already set) the app **refuses to start unprotected**.
3. Open the app and sign in as **`admin`**.
4. Go to **Configuration > Users and access**. You see the role table, the user list and two forms:
   * **Add a user:** user name (3-60 letters, digits, `.` `_` `-`), full name, role, initial password (same rules) > **Create user**. Give the password to the person securely; they can change it themselves under **Account** in the sidebar.
   * **Change a user:** pick the user, change the role, untick **Active** to deactivate a leaver, or type a new password > **Save user changes**. The last active administrator cannot be demoted or deactivated.
5. The seeded demo users (`data.steward`, `reviewer`, `viewer`) have **no password and cannot sign in** until you set one here (or delete the need: just create your own users and deactivate them).

| Role | May do |
|---|---|
| **Administrator** | everything: Configuration, users, database tools, import, runs, issues, reconciliation, reports |
| **Data Steward** | import data; save validation runs, readiness assessments and dashboard snapshots; raise, edit and work issues; build reports |
| **Reviewer** | record reconciliation decisions; verify, close or reject issues; build reports |
| **Viewer** | read everything; build and download reports |

Whoever works an issue is not who verifies it. With sign-in on, the "Run by / Reviewed by / Working as" names come from the login and cannot be typed, so the audit trail is trustworthy. Five wrong passwords lock an account for 10 minutes. Every sign-in, failure, lockout and user change is in the audit log (never the password).

**Forgotten administrator password** (or locked out): on the machine that runs the app, in the same activated environment:
```
python -m services.auth_cli list                     # users, roles, state
python -m services.auth_cli set-password admin       # hidden prompt, twice; also clears a lockout
python -m services.auth_cli unlock USERNAME
python -m services.auth_cli add-admin NEWNAME        # create or re-activate an administrator
```

### 4.4 Tune the rules to your organisation (**Configuration** page, Administrator)
| Tab | What you can change |
|---|---|
| **Hierarchy** | view the Company > Field > Facility > Area structure used by the filters |
| **Validation rules** | enable/disable each of the 27 rules and set its severity > **Save rule changes**; edit the **TAG naming pattern** (with a **Try a TAG** test box) > **Save pattern**; edit the accepted TAG **prefixes** > **Save prefixes**; choose the **mandatory fields** per register > **Save mandatory fields** |
| **Reference lists** | allowed values (equipment types, units and so on) |
| **KPI weights** | the five weights (default 25 / 25 / 20 / 15 / 15) > **Save weights** |
| **Digital Twin readiness** | scope (which categories need a model object), each check's level (Blocker or Warning) and on/off, points per status, overall-status thresholds, the stale-validation limit (default 180 days) |
| **Users and access** | section 4.3 |
| **Database** | table row counts, **Back up now**, backup list, **Reset database** |

Every change is validated, takes effect immediately, and is written to the audit log. The shipped TAG examples (P-101 pump, V-101 valve, PT-101 pressure transmitter and so on) are demonstrations - replace them.

### 4.5 Backups, reset and restore
* **Back up now** (Configuration > Database) writes `data/backups/<name>_<timestamp>.db` (SQLite) or `.dump` (PostgreSQL, via `pg_dump`). The newest 20 are kept. The app does not schedule backups - use cron or Task Scheduler for regular ones.
* **Reset database** deletes everything and reloads the sample data. It needs the tick-box, typing `RESET`, and it **backs up first and refuses to run if the backup fails** (a separate tick-box overrides that if you have your own backup).
* **Restore SQLite:** stop the app, copy a backup over `data/twinready.db`, start. **Restore PostgreSQL:** `pg_restore --clean --if-exists -h HOST -U USER -d DB data/backups/FILE.dump`.
* Also back up `data/imports/` (the original uploaded files are kept there).

### 4.6 Hosting for a team
Run behind a reverse proxy with **HTTPS** and sign-in on; run as an ordinary (not administrator/root) account. Details, an nginx sketch, systemd notes and the (untested) Docker files are in `docs/deployment.md`; the security model and its limits are in `docs/security.md`.

---
## 5. Use it (end user)
### 5.1 Signing in
When sign-in is on, enter your user name and password. The sidebar then shows who you are and your role, an **Account** box (change your password) and **Sign out**. Buttons you are not allowed to use are greyed out; a page you may not open says so. In local demo mode there is nothing to sign in to.

### 5.2 The pages
| Page | Use it to |
|---|---|
| **Executive Dashboard** | see headline numbers and charts: quality by field and discipline, issues by severity and category, equipment distribution, the quality trend, the closure rate. **Save snapshot** (Steward/Admin) adds a point to the trend. |
| **Asset Register**, **Wells**, **Pipelines and Flowlines**, **Mechanical Equipment**, **Valves**, **Instrumentation**, **Engineering Documents** | browse the registers: search, filters, record details, download as CSV. (Read-only.) |
| **Data Import** | load a CSV/Excel file into a register (5.3 step 2). |
| **TAG Validation** | see KPI cards and every finding with its recommended correction; filter by register, field, facility, area, discipline, batch and date; **Save validation run**. |
| **Data Reconciliation** | see where a register disagrees with a datasheet, line list, P&ID or 3D object, side by side; record a decision. |
| **Digital Twin Readiness** | see each asset's readiness status, the score and why; model-object link problems; raise issues; **Save readiness assessment**. |
| **Issue Management** | work the issues: register, detail and workflow, create, statistics. |
| **Reports** | build the eight Excel and PDF reports. |
| **Configuration** | administrators only. |

### 5.3 Your first 15 minutes (with the sample data)
**Everyone - look around**
1. Open **Executive Dashboard**: the tiles show total assets, valid and duplicate TAGs, missing attributes, unmatched documents and 3D objects, open issues and the overall quality score. The charts below break it down.
2. Open **TAG Validation**: read the five KPI cards (each shows its formula and counts), open the **Validation results** tab, filter to one field, and read a finding - it names the record, the rule, the severity, a description and **how to correct it**.

**Data Steward - load and fix data**
1. **Data Import > New import:** drag in `data/sample/legacy_equipment_export.csv` (a deliberately messy demo file in the project folder). If asked, pick the encoding or worksheet. The **Target dataset** box is pre-selected from the column names (here *Mechanical Equipment*) - check it.
2. Work down the page: **1. Preview** > **2. Map columns** (matched automatically, e.g. `TAG_NO` to `equipment_tag`; change any that are wrong) > **3. Check (dry run)** (what would be accepted, accepted with warnings or rejected, with reasons) > **4. Import** (tick *Mark these records as fictional / demo data* for practice data).
   Rejected rows are never lost: the **Import history** tab lists every batch and offers **Download rejected-record report (Excel)**.
3. Back on **TAG Validation**, press **Save validation run** to store the result.
4. **Issue Management > Create issues:** pick findings and press **Create issues from these findings** (or raise one by hand with **Create issue**). Then **Issue detail and workflow:** pick an issue, set the responsible party, **Move to** *Assigned*, then *In Progress*, then *Pending Verification* (needs your proposed correction). The **History and audit trail** shows every step.
5. **Digital Twin Readiness:** read the overall status and its reason, open an asset under **Assets** to see its checks, then **Save readiness assessment** (History and method tab).

**Reviewer - decide and verify**
1. **Data Reconciliation:** import `data/sample/legacy_datasheet_extracts.csv` first (Data Import; set **Target dataset** to *Document Extracts (datasheet / line list / P&ID tag list data)*), then open **Exceptions and review**. Select an exception, look at the register value beside the source value, choose a **Decision** (*Register value is correct*, *Source document value is correct*, *Custom correction*, *Not a discrepancy (waived)*, *Deferred*) and press **Save review**. Nothing is overwritten; your decision and the approved correction are recorded.
2. **Issue Management > Issue detail and workflow:** open an issue in *Pending Verification*, **Move to** *Closed*: you must give the approved correction and evidence, and you cannot verify an issue assigned to yourself. A refused step changes nothing. Use *Rejected* (with a reason) for issues that are not real.

**Viewer - read and report**
1. Browse any page; nothing you click changes data.
2. **Reports:** pick a report, optionally open **Scope and filters** (field, facility, import batch, dates; *Week ending* for the weekly summary), press **Build selected report**, check the preview, then **Download Excel** or **Download PDF**. **Build all eight reports (ZIP)** makes everything at once.

### 5.4 The eight reports
Engineering Asset Register - TAG Validation - Data Quality Assessment - Engineering Reconciliation - Missing and Duplicate Data - Digital Twin Readiness - Data Issue Register - Weekly Data Quality Summary.
Each states its title, generation time, dataset/batch, the filters applied, the rules applied, KPIs, exceptions with record identifiers and recommended actions. Excel files have filters, frozen headers, number formats and colour coding; PDFs say when a table is cut and that the Excel file holds every row. Reports never change data and every build is audit-logged. See `docs/reports.md`.

---
## 6. Reading the numbers
* **KPIs** = records passing / records checked x 100. A KPI with nothing to check shows *n/a*, never a false 100 %. The overall score is the weighted mean (default weights 25/25/20/15/15). The **"records with a Critical or High finding"** count sits beside it so a high percentage cannot hide serious problems.
* **Severity and priority:** Critical = P1, High = P2, Medium = P3, Low/Info = P4. Target correction times: P1 7 days, P2 14, P3 30, P4 60.
* **Issue workflow:** Open > Under Review / Assigned > In Progress > Pending Verification > Closed (or Rejected). Closed and Rejected issues can be re-opened with a reason; nothing is ever deleted.
* **Readiness statuses** (first match wins): **Not Ready** (a blocker: no model object, duplicate or ambiguous link, wrong type or location...) > **Not Reviewed** (model object Draft or never validated) > **Ready with Warnings** (missing/wrong document link, TAG spelling, validation older than 180 days...) > **Ready**. The score is the mean of points per asset (100 / 75 / 0 / 0); the overall status follows editable thresholds and always shows its reason.
* **Reconciliation numbers** are compared after unit conversion with a 0.5 % tolerance. A TAG that occurs twice is reported once as ambiguous.

---
## 7. Where things are
| Path | Contents |
|---|---|
| `data/twinready.db` | the SQLite database (when not using PostgreSQL) |
| `data/imports/` | the original file of every import, kept for traceability |
| `data/backups/` | backups (`.db` / `.dump`) |
| `data/sample/` | the fictional sample and demo files (including the messy `legacy_*` files) |
| `docs/` | guides; `docs/screenshots/` real screenshots |
| `.env` | your optional settings (never commit it) |

## 8. Troubleshooting
| Problem | What to do |
|---|---|
| Page stays blank on first start | wait: the database is being created and filled; refresh after ~15 seconds |
| "The environment settings need fixing" | a `TWINREADY_*` value is malformed; the message names it; run `python -m services.env_check` |
| "TWINREADY_ADMIN_PASSWORD is not acceptable" | 10+ characters, no user name inside it, not repetitive |
| Cannot sign in | five wrong passwords lock for 10 minutes; an administrator can reset it (4.3), or use `services.auth_cli` |
| Upload refused | wrong type, over the size limit (`TWINREADY_MAX_UPLOAD_MB`), or the file is damaged/truncated; the message says which |
| "text is N characters; the maximum is M" | shorten the value (same limit on SQLite and PostgreSQL) |
| Backup says pg_dump not found | install the PostgreSQL client tools |
| PDF shows boxes for Arabic | install DejaVu Sans; the Excel report keeps the text either way |
| Browser says the app is disconnected | restart `streamlit run app.py`; nothing saved is lost |

## 9. Tests, size and layout
```bash
python -m pytest -q                                   # SQLite
TWINREADY_TEST_DATABASE_URL=postgresql+psycopg2://user:pw@localhost/db python -m pytest -q     # PostgreSQL
```
**268 automated tests** 267 executed against SQLite, plus one PostgreSQL-specific test. passing on Python 3.11 and 3.12, on the newest and on the minimum library versions (Streamlit 1.50, pandas 2.2.2, NumPy 2.0, SQLAlchemy 2.0, Plotly 5.20), and on PostgreSQL 16. `tools/browser_walkthrough.py` drives the running app in a real browser (all 15 pages and three workflows).

**Size:** about **11,000 lines of Python** (about 9,100 lines of code, not counting blank lines and comments): application about 6,600 (pages 1,320 - domain modules 3,180 - services 1,190 - database 690 - entry points 210), tests about 2,450, tools about 90; plus 11 Markdown documents (about 820 lines).
```
app.py  config.py  requirements.txt  .env.example
views/      the 15 Streamlit pages             modules/   import, validation, quality, reconciliation, issues, readiness, dashboard data, reporting
services/   scoring, normalization, audit, sample data, bootstrap, UI helpers, auth, settings check
database/   models, schema/migrations, connection, backups, seeding
data/       sample, imports, exports, backups    docs/   guides    tests/   268 tests    tools/   browser walkthrough    deploy/   Docker files (untested)
```

## 10. Suggested improvements
**Highest value first**
1. **Edit registers in the application, and apply approved corrections.** Registers are read-only today; approved corrections are recorded in reviews and issues but someone must apply them in the source system. Editable tables with an audit trail and a one-click "apply approved correction" would close the loop (the specification asks for editable tables).
2. **Real data connectors.** Import adapters for actual exports (equipment lists, line lists, instrument indexes) and an IFC/model-metadata reader to build the 3D object register from a real model instead of simulated objects.
3. **Scheduled jobs.** Nightly validation and readiness snapshots, automatic backups and a weekly report by e-mail or Teams, so the trend charts fill themselves.
4. **Continuous integration.** A pipeline running the full matrix (Python 3.11/3.12 x minimum/newest libraries x SQLite/PostgreSQL) plus the browser walkthrough, with linting and a dependency vulnerability scan.
5. **Proper schema migrations** (Alembic) in place of the current idempotent column additions.
6. **Concurrency control.** Version checks so two reviewers editing the same issue or exception cannot overwrite each other; a multi-user load test.
7. **Stronger access control.** Single sign-on (OpenID Connect), multi-factor sign-in, password expiry, and role checks inside the service layer as well as the pages.
8. **Rule sets as configuration files.** Export/import naming conventions and rule sets (versioned, per operating company) and a "what changed" report between versions.
9. **More engineering checks.** Pressure rating against line class, plausible ranges by equipment type, and a connectivity graph (lines whose from/to equipment is missing, isolated equipment).
10. **Arabic and right-to-left support** in the interface and PDFs (text shaping and fonts), given the Libyan context.
11. **Reports with charts, company templates and a sign-off page; incremental validation** for databases in the hundreds of thousands of records (measured to about 36,000 so far).
12. **Onboarding:** a guided first-run tour and role-specific home pages.

## 11. More documentation
`docs/user_guide.md` page-by-page - `docs/deployment.md` hosting, PostgreSQL, backups, HTTPS - `docs/security.md` security model and its limits - `docs/testing.md` - `docs/architecture.md` design, schema, dependencies -
`docs/data_dictionary.md` - `docs/validation_rules.md` every rule and KPI formula - `docs/reconciliation_and_issues.md` - `docs/digital_twin_readiness.md` - `docs/reports.md`.

**Known limits:** registers are read-only; access control is enforced in the user interface only (no single sign-on or multi-factor); the Docker files in `deploy/` were written but not built; PostgreSQL was verified on version 16 and browsers on headless Firefox only; there was no multi-user load test.
