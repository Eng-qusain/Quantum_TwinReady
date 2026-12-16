# Deployment and operations

> Independent portfolio project with fictional data. It is a demonstration platform: read `security.md` before exposing it to anyone.

## 1. Requirements
Python 3.11+ (tested on 3.11.15 and 3.12), the packages in `requirements.txt`, and for PostgreSQL `psycopg2-binary` plus the PostgreSQL client tools (`pg_dump`) for backups. DejaVu Sans fonts are optional (wider PDF character coverage).

## 2. Run locally (SQLite, no login)
```bash
python -m venv .venv && source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m services.env_check                              # optional: validates TWINREADY_* settings
streamlit run app.py
```
The first launch creates `data/twinready.db` and loads the fictional sample data. Earlier-version databases are upgraded in place on start (back up first, see section 5).

## 3. Settings (environment variables)
| Variable | Default | Meaning |
|---|---|---|
| `TWINREADY_DATABASE_URL` | `sqlite:///data/twinready.db` | `sqlite:///path` or `postgresql+psycopg2://user:pw@host:5432/db` |
| `TWINREADY_DATA_DIR` | `./data` | sample files, uploads, exports, backups |
| `TWINREADY_MAX_UPLOAD_MB` | 25 | upload size limit (1-1024) |
| `TWINREADY_LOG_LEVEL` | INFO | DEBUG, INFO, WARNING, ERROR, CRITICAL |
| `TWINREADY_BACKUP_KEEP` | 20 | backups kept per database (1-1000) |
| `TWINREADY_AUTH` | off | `1/true/on/yes` turns on sign-in and roles |
| `TWINREADY_ADMIN_PASSWORD` | - | first administrator password (10+ characters); used only while no administrator has one, never overwrites |
| `TWINREADY_PBKDF2_ITERATIONS` | 600000 | password hashing cost (1000-10,000,000) |
Instead of exporting variables you can copy `.env.example` to `.env` next to `app.py`; the app reads `TWINREADY_*` lines from it at start-up and real environment variables override it (keep it out of version control; it is git-ignored). A malformed value is reported by name at start-up (`services/env_check.py`, Pydantic) instead of crashing; check with `python -m services.env_check`.

## 4. PostgreSQL
```bash
sudo -u postgres psql -c "CREATE USER twinready WITH PASSWORD '...';"
sudo -u postgres psql -c "CREATE DATABASE twinready OWNER twinready;"
pip install psycopg2-binary
export TWINREADY_DATABASE_URL=postgresql+psycopg2://twinready:...@localhost:5432/twinready
streamlit run app.py
```
Tables are created on first start. **Verified live:** the application, the full test suite (every test uses its own schema), a real-browser walkthrough of all 15 pages and the backup (`pg_dump`/`pg_restore`) were run against PostgreSQL 16.
To run the tests on PostgreSQL: `TWINREADY_TEST_DATABASE_URL=postgresql+psycopg2://user:pw@localhost/db python -m pytest -q` (needs a database the user may create schemas in).

## 5. Backups and restore
* **Configuration > Database > Back up now**, or automatically before *Reset database* (the reset is refused if the backup fails, unless you tick the override).
* SQLite: a consistent copy `data/backups/<name>_<timestamp>.db` (SQLite backup API; safe while running). Restore: stop the app, replace `data/twinready.db` with the copy, start.
* PostgreSQL: `pg_dump -Fc` to `data/backups/<db>_<timestamp>.dump`. Restore: `pg_restore --clean --if-exists -h HOST -U USER -d DB data/backups/<file>.dump`.
* The newest `TWINREADY_BACKUP_KEEP` files per database are kept. For scheduled backups use cron or Task Scheduler (for example `pg_dump -Fc ... > file` nightly); the app itself does not schedule.
* Also back up `data/imports/` (original uploaded files are kept there) and your `.env` (secrets, stored safely).

## 6. Turn on access control
```bash
export TWINREADY_AUTH=1
export TWINREADY_ADMIN_PASSWORD='a-long-initial-password'
streamlit run app.py
```
Sign in as `admin`. Then **Configuration > Users and access**: create users and give each a role (Administrator, Data Steward, Reviewer, Viewer), set passwords, deactivate leavers. The seeded demo users (`data.steward`, `reviewer`, `viewer`) have no password and cannot sign in until an administrator sets one. Without `TWINREADY_ADMIN_PASSWORD` (and no administrator password already set) the app refuses to start unprotected. Passwords: 10+ characters, not containing the user name, not repetitive.

**Forgotten administrator password / lockout** - on the app machine: `python -m services.auth_cli list | set-password USER | unlock USER | add-admin NAME` (hidden prompts; audited as user `cli`).

## 7. Production-style hosting
* Run Streamlit behind a reverse proxy that terminates **HTTPS** (WebSocket upgrade must be enabled). nginx sketch:
```
location / { proxy_pass http://127.0.0.1:8501; proxy_http_version 1.1; proxy_set_header Upgrade $http_upgrade; proxy_set_header Connection "upgrade"; proxy_set_header Host $host; proxy_read_timeout 86400; }
```
* Run as an unprivileged user under a service manager (systemd `ExecStart=.../streamlit run app.py --server.address 127.0.0.1 --server.headless true`), with the environment in an `EnvironmentFile` readable only by that user.
* `deploy/Dockerfile` and `deploy/docker-compose.yml` (app + PostgreSQL) are provided **but were not built or run** where this project was developed; test them before relying on them.

## 8. Upgrading
Stop the app, take a backup, replace the code, start. Schema additions are applied automatically and are idempotent (users gained password columns in 0.7; Phase 5 added the readiness tables). Run `python -m pytest -q` after upgrading if you changed anything.

## 9. Troubleshooting
| Symptom | Likely cause / fix |
|---|---|
| "environment settings need fixing" at start | a `TWINREADY_*` value is malformed; the message names it; run `python -m services.env_check` |
| Sign-in page says an administrator password is needed | set `TWINREADY_ADMIN_PASSWORD` and restart |
| Account locked | five wrong passwords lock for 10 minutes; an administrator can reset the password (this clears the lock) |
| Backup button says pg_dump not found | install the PostgreSQL client tools or back up with your own tooling |
| "text is N characters; the maximum is M" | a value exceeds the column length; shorten it (the same rule applies on SQLite and PostgreSQL) |
| PDF shows boxes instead of Arabic | install DejaVu Sans; the Excel report keeps the text either way |
