# Data dictionary
See `database/models.py` for authoritative column definitions. Key tag columns: `assets.asset_tag`, `wells.well_tag`, `pipelines.line_tag`,
`equipment.equipment_tag`, `valves.valve_tag`, `instruments.instrument_tag`, `model_objects.equipment_tag`. Pressures are stored with `pressure_unit`
(sample data uses bar); temperatures with `temperature_unit` (degC). `data/sample/defect_manifest.csv` lists every deliberately injected defect.

## Phase 3 tables
* `validation_runs`: run_code, started/completed, triggered_by, record_count, finding_count, overall_score, kpis (JSON), weights (JSON), config_snapshot (JSON).
* `validation_results`: one row per finding: run_id, rule_code, record_table + record_id, tag, issue_type, severity, description, recommended_correction, validated_at.
* `app_settings`: key/value JSON (currently `kpi_weights`).
* Databases created by Phase 1-2 are upgraded automatically on start (`validation_results.run_id` is added).

## Phase 4 tables
* `document_extracts`: source_type (Equipment Datasheet / Line List / P&ID Tag List), document_number, document_revision, tag, description, item_class, item_type, design/operating pressure and
  temperature with units, nominal_diameter_in, pipe_material, fluid_service, from_item, to_item, pid_reference + location and provenance columns.
* `reconciliation_reviews`: exception_key (unique), comparison, exception_type, tag, attribute, left/right value at review time, decision, approved_value, comment, reviewed_by/at, issue_id.
* `data_quality_issues`: new columns source_type (Validation / Reconciliation / Manual), source_key (identity of the finding or exception), created_by, created_at, updated_at.
  `issue_history` rows are append-only. Databases from Phase 3 are upgraded automatically.

## Phase 5 tables
* `twin_readiness_runs`: run_code, started_at, triggered_by, as_of_date, in_scope, ready, ready_with_warnings, not_ready, not_reviewed, model_objects, orphan_objects,
  duplicate_id_objects, score, overall_status, reason, settings_snapshot (JSON: checks, points, thresholds, scope, stale days used).
* `twin_readiness_results`: one row per assessed asset of a saved run: run_id, asset_id, asset_tag, category, field, facility, status (CHECK: Ready / Ready with Warnings / Not Ready / Not Reviewed),
  score, model_object_id, blockers, warnings (text listing each failed check).
* `app_settings` gains the key `twin_readiness` (check levels, points, thresholds, stale-validation days). The scope lives in the `params.categories` of rule TWN-001.
* `data_quality_issues.source_type` gains the value `Readiness` (source_key `TWN|<check>|<asset|object>|<record id>`).
* Databases from Phase 4 are upgraded automatically: the two new tables are created and the TWN-001 rule text/parameters are refreshed.

## Phase 6
No schema change. `audit_logs` gains the action `report_generated` (entity = report key; details: format, size in bytes, scope, dataset). Dashboard trends read `validation_runs` (overall_score, kpis) and `twin_readiness_runs`; the closure chart reads `data_quality_issues` (date_identified, closure_date, status).

## Phase 7
* `users` gained `password_hash` (`pbkdf2_sha256$iterations$salt$hash`; empty = cannot sign in), `failed_logins`, `locked_until`, `last_login`. Roles: Administrator, Data Steward, Reviewer, Viewer. A `viewer` demo user is seeded without a password.
* `audit_logs` actions added: `login_success`, `login_failed`, `login_blocked`, `login_locked`, `logout`, `user_created`, `user_role_changed`, `user_activated`, `user_deactivated`, `password_changed`, `password_reset`, `admin_password_initialised`. Passwords and hashes are never written to the audit log.
* Text columns are limited (for example `String(80)`); values longer than the limit are refused with a clear message on every database.
* Backups are files in `data/backups/` (`*.db` SQLite copies, `*.dump` PostgreSQL custom-format dumps); the newest `TWINREADY_BACKUP_KEEP` per database are kept.
