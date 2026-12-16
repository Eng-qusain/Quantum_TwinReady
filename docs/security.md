# Security and reliability (specification section 18)

| Requirement | How it is met | Where it is tested |
|---|---|---|
| Validate all uploaded files | type, size (`TWINREADY_MAX_UPLOAD_MB`) and real content are checked; malformed files are refused, not truncated | `test_imports.py` |
| Limit accepted file sizes | default 25 MB, configurable 1-1024 | `test_imports.py`, `test_env_check.py` |
| Protect against unsafe file paths | uploaded names are never used as paths; report and backup names are generated (`TwinReady_<key>_<timestamp>`) | `test_hardening.py` (hostile names such as `../../etc/passwd`, absolute and Windows paths, NUL bytes), `test_reporting.py` |
| Do not execute uploaded scripts or formulas | files are only parsed; Excel reports write text and numbers, never formulas (hostile text such as `=1+1` stays text) | `test_reporting.py` (also end to end from an import) |
| Parameterized database queries | SQLAlchemy ORM and bound parameters throughout; raw SQL uses `text()` with bound values (a PostgreSQL run found and fixed two unwrapped queries) | full suite on SQLite and PostgreSQL |
| Do not expose credentials | passwords stored only as salted PBKDF2 hashes; never logged or audited; the admin password only comes from the environment; the database URL is shown without credentials | `test_auth.py` (audit trail scanned for secrets) |
| Keep database backups | `Back up now`, automatic backup before reset (reset refused if it fails), retention, SQLite API copy and `pg_dump` | `test_hardening.py` (incl. a real `pg_dump`/`pg_restore` listing) |
| Maintain audit logs | every import, rule or setting change, run, decision, issue step, report, login, lockout, user and role change | `test_auth.py`, `test_reporting.py`, `test_issues.py` |
| Handle invalid input gracefully | clear messages for bad files, settings, passwords, over-long text, malformed environment values | `test_env_check.py`, `test_hardening.py`, others |
| Avoid data loss during failed imports | one all-or-nothing transaction; rejected rows kept with reasons | `test_imports.py` |
| Use transactions for important updates | `session_scope` commits or rolls back as a unit | throughout |

## Access control
Optional (`TWINREADY_AUTH=1`). Roles: Administrator (everything), Data Steward (import, save runs, raise and work issues), Reviewer (reconciliation decisions, verify/close/reject issues), Viewer (read, build reports). Whoever works an issue is not who verifies it. The name recorded in the audit trail is the signed-in user and cannot be typed. Five wrong passwords lock an account for 10 minutes; unknown users get the same message and cost the same time as known ones.

## Account recovery
`python -m services.auth_cli` (list, set-password, unlock, add-admin) lets an operator with access to the host reset a forgotten administrator password; passwords are typed at a hidden prompt and each action is audited as `cli`. Anyone with shell access to the host and the database can use it, which is the same trust level as access to the database itself.

## Honest limits
* Access control is enforced in the user interface layer; the Python modules do not check roles, so do not expose them to untrusted code. There is no single sign-on, no multi-factor sign-in and no password expiry or reset-by-email.
* Streamlit does not expire a session by itself; sign-out clears it. Run behind HTTPS (see `deployment.md`).
* With access control off, everybody is the local administrator (intended for a single-user demo only).
* Backups are not encrypted and not scheduled by the app.
* Rules, TAG conventions and sample data are demonstration material, not an approved Waha Oil Company standard.
