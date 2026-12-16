import re

import pandas as pd
from sqlalchemy import select
import streamlit as st

from services import auth, auth_ui

import config
from database import models as m
from database.connection import get_engine, session_scope
from modules import digital_twin as dt
from modules import rule_admin as ra
from modules.column_mapper import DATASET_LABELS, target_fields
from modules.quality_engine import IMPLEMENTED_RULES
from modules.tag_validator import canonical_tag
from modules.validation_config import ValidationConfig
from services.settings_service import get_kpi_weights
from database.schema import table_counts
from database.connection import BackupError, backup_database, list_backups
from services.bootstrap import reset_with_sample
from services.ui_helpers import banner, load_sql, page_header

page_header("Configuration", "Hierarchy, validation rules, reference lists, KPI weights and database administration.")
banner()
auth_ui.require("configure", "Configuration")
t1, t2, t3, t4, t6, t7, t5 = st.tabs(["Hierarchy", "Validation rules", "Reference lists", "KPI weights", "Digital Twin readiness", "Users and access", "Database"])

with t1:
    st.caption(f"Company: {config.COMPANY_NAME} (fictional)  ->  Field -> Facility -> Area -> System -> Equipment -> TAG")
    st.dataframe(load_sql("SELECT f.code, f.name AS field, f.field_type, fa.name AS facility, a.name AS area FROM fields f "
                          "JOIN facilities fa ON fa.field_id=f.id JOIN areas a ON a.facility_id=fa.id ORDER BY f.name, fa.name, a.name"),
                 width="stretch", hide_index=True)
with t2:
    st.caption("Rules, severities, TAG pattern, prefixes and mandatory fields are stored in the database and drive the validation engine. "
               "Demonstration conventions only - not approved Waha tagging standards. Changes are validated and written to the audit log.")
    admin = auth_ui.actor("Changing as", "cfg_user", "admin")
    rules = load_sql("SELECT rule_code, name, category, severity, enabled, description FROM validation_rules ORDER BY rule_code")
    rules["implemented"] = rules["rule_code"].isin(IMPLEMENTED_RULES)
    st.markdown("**Rules** - enable/disable and set severity")
    edited = st.data_editor(rules, hide_index=True, width="stretch", key="rules_editor", disabled=["rule_code", "name", "category", "description", "implemented"],
                            column_config={"severity": st.column_config.SelectboxColumn(options=config.SEVERITIES, required=True),
                                           "enabled": st.column_config.CheckboxColumn(), "implemented": st.column_config.CheckboxColumn(help="True when the validation engine evaluates this rule.")})
    if st.button("Save rule changes"):
        try:
            with session_scope(get_engine()) as s:
                changed = ra.apply_rule_edits(s, rules, edited, admin)
            st.cache_data.clear()
            st.success(f"Saved {changed} rule change(s).")
        except ValueError as exc:
            st.error(str(exc))
    st.divider()
    with session_scope(get_engine()) as s:
        cfg = ValidationConfig.from_session(s)
    st.markdown("**TAG naming pattern** (regular expression applied to the canonical form of the TAG)")
    pat = st.text_input("Pattern", cfg.tag_pattern, key="cfg_pattern")
    probe = st.text_input("Try a TAG", "p-101", key="cfg_probe")
    try:
        ok = bool(re.match(pat, canonical_tag(probe) or ""))
        st.caption(f"'{probe}' -> canonical '{canonical_tag(probe)}': " + ("matches the pattern" if ok else "does NOT match the pattern"))
    except re.error as exc:
        st.caption(f"Invalid regular expression: {exc}")
    if st.button("Save pattern"):
        try:
            with session_scope(get_engine()) as s:
                ra.set_tag_pattern(s, pat, admin)
            st.cache_data.clear(); st.success("TAG pattern saved.")
        except ValueError as exc:
            st.error(str(exc))
    st.markdown("**TAG prefixes** - add, edit or remove rows")
    pdf = st.data_editor(pd.DataFrame(cfg.prefixes.items(), columns=["prefix", "meaning"]), num_rows="dynamic", hide_index=True, width="stretch", key="prefix_editor")
    if st.button("Save prefixes"):
        try:
            with session_scope(get_engine()) as s:
                ra.apply_prefix_edits(s, pdf, admin)
            st.cache_data.clear(); st.success("Prefixes saved.")
        except ValueError as exc:
            st.error(str(exc))
    st.divider()
    st.markdown("**Mandatory fields per register** (Completeness KPI and rule ATT-004)")
    ds = st.selectbox("Register", list(DATASET_LABELS), format_func=DATASET_LABELS.get, key="cfg_mand_ds")
    opts = target_fields(ds)
    current = [f for f in cfg.mandatory.get(ds, []) if f in opts]
    chosen = st.multiselect("Mandatory fields", opts, current, key=f"cfg_mand_{ds}")
    if st.button("Save mandatory fields"):
        try:
            with session_scope(get_engine()) as s:
                ra.set_mandatory(s, ds, chosen, admin)
            st.cache_data.clear(); st.success(f"Saved {len(chosen)} mandatory fields for {DATASET_LABELS[ds]}.")
        except ValueError as exc:
            st.error(str(exc))
with t3:
    for name, vals in [("Equipment types", config.EQUIPMENT_TYPES), ("Valve types", config.VALVE_TYPES), ("Instrument types", config.INSTRUMENT_TYPES),
                       ("Document types", config.DOCUMENT_TYPES), ("Pipe materials", config.PIPE_MATERIALS), ("Issue statuses", config.ISSUE_STATUSES),
                       ("Readiness statuses", config.READINESS_STATUSES)]:
        st.markdown(f"**{name}:** " + ", ".join(vals))
with t4:
    st.caption("Weights decide how much each KPI contributes to the overall score. They are re-normalised over the KPIs that can be evaluated. Saved in the database.")
    with session_scope(get_engine()) as s:
        cur = get_kpi_weights(s)
    cols = st.columns(5)
    new_w = {k: cols[i].number_input(k, 0.0, 1.0, float(cur[k]), 0.05, key=f"w_{k}") for i, k in enumerate(config.KPI_NAMES)}
    tot = sum(new_w.values())
    st.caption(f"Sum of weights: {tot:.2f}" + ("" if tot > 0 else " - at least one weight must be above zero.") + (" (will be treated proportionally)" if abs(tot - 1) > 1e-9 and tot > 0 else ""))
    b1, b2 = st.columns(2)
    if b1.button("Save weights"):
        try:
            with session_scope(get_engine()) as s:
                ra.save_kpi_weights(s, new_w, admin)
            st.cache_data.clear(); st.success("KPI weights saved.")
        except ValueError as exc:
            st.error(str(exc))
    if b2.button("Restore default weights"):
        with session_scope(get_engine()) as s:
            ra.save_kpi_weights(s, config.DEFAULT_KPI_WEIGHTS, admin)
        st.cache_data.clear(); st.rerun()
with t6:
    st.caption("Digital Twin *data* readiness: which checks run, whether each is a blocker or a warning, the points per status, the overall-status thresholds and the scope. "
               "Saved in the database and written to the audit log; the Digital Twin Readiness page uses them immediately. Demonstration defaults - not a Waha standard.")
    twin_user = auth_ui.actor("Changing as", "twin_cfg_user", "admin")
    with session_scope(get_engine()) as s:
        tws = dt.TwinSettings.from_session(s)
    st.markdown("**Scope** - asset categories expected to have a 3D model object (also used by validation rule TWN-001)")
    scope = st.multiselect("Categories", config.ASSET_CATEGORIES, tws.scope, key="twin_scope")
    if st.button("Save scope"):
        try:
            with session_scope(get_engine()) as s:
                dt.save_scope(s, scope, twin_user)
            st.cache_data.clear(); st.success("Scope saved.")
        except ValueError as exc:
            st.error(str(exc))
    st.markdown("**Checks** - enable or disable, and choose Blocker (asset is Not Ready) or Warning (asset is Ready with Warnings)")
    ck = pd.DataFrame([{"check_code": c[0], "name": c[1], "applies_to": c[3], "level": tws.level(c[0]), "enabled": tws.enabled(c[0])} for c in dt.CHECKS])
    ed = st.data_editor(ck, hide_index=True, width="stretch", key="twin_checks", disabled=["check_code", "name", "applies_to"],
                        column_config={"level": st.column_config.SelectboxColumn(options=["Blocker", "Warning", "Review"], required=True,
                                                                                  help="RDY-N01 is always a Review gate (Not Reviewed); its level cannot be changed."),
                                       "enabled": st.column_config.CheckboxColumn()})
    p1, p2 = st.columns(2)
    p1.markdown("**Points per status** (readiness score = mean points over assessed assets)")
    pts = {s_: p1.number_input(s_, 0.0, 100.0, float(tws.points[s_]), 5.0, key=f"twin_pts_{s_}") for s_ in config.READINESS_STATUSES}
    p2.markdown("**Overall-status thresholds** (percent of assessed assets)")
    th = {"max_not_ready_pct": p2.number_input("Overall Not Ready above this % of Not Ready assets", 0.0, 100.0, float(tws.thresholds["max_not_ready_pct"]), 1.0, key="twin_th1"),
          "max_not_reviewed_pct": p2.number_input("Overall Not Reviewed above this % of Not Reviewed assets", 0.0, 100.0, float(tws.thresholds["max_not_reviewed_pct"]), 1.0, key="twin_th2"),
          "min_ready_pct": p2.number_input("Overall Ready needs at least this % of Ready assets", 0.0, 100.0, float(tws.thresholds["min_ready_pct"]), 1.0, key="twin_th3")}
    stale = st.number_input("A model validation older than this many days is a warning (RDY-W06)", 1, 3650, int(tws.stale_days), 10, key="twin_stale")
    b1, b2 = st.columns(2)
    if b1.button("Save readiness settings", type="primary"):
        try:
            with session_scope(get_engine()) as s:
                dt.save_settings(s, stale, pts, th, {r.check_code: {"enabled": bool(r.enabled), "level": r.level} for r in ed.itertuples(index=False)}, twin_user)
            st.cache_data.clear(); st.success("Readiness settings saved.")
        except ValueError as exc:
            st.error(str(exc))
    if b2.button("Restore readiness defaults"):
        with session_scope(get_engine()) as s:
            dt.save_settings(s, config.TWIN_STALE_DAYS, config.TWIN_POINTS, config.TWIN_THRESHOLDS, {}, twin_user)
        st.cache_data.clear(); st.rerun()
with t7:
    auth_ui.require("admin_users", "user management")
    if auth_ui.enabled():
        st.success("Access control is ON: users must sign in and every action is limited by role.")
    else:
        st.warning("Access control is OFF (local demo mode): everybody acts as the local administrator. Set TWINREADY_AUTH=1 and TWINREADY_ADMIN_PASSWORD, then restart, to require sign-in. "
                   "You can prepare users and passwords here first.")
    st.markdown("**What each role may do**")
    st.dataframe(pd.DataFrame(auth.role_table()), width="stretch", hide_index=True)
    me = auth_ui.actor("Changing as", "users_cfg_user", "admin")
    with session_scope(get_engine()) as s_:
        users = pd.DataFrame([{"username": u.username, "full_name": u.full_name, "role": u.role, "active": u.is_active, "can_log_in": bool(u.password_hash) and u.is_active,
                               "locked": bool(u.locked_until and u.locked_until > m.utcnow()), "last_login": u.last_login} for u in s_.scalars(select(m.User).order_by(m.User.username))])
    st.dataframe(users, width="stretch", hide_index=True)
    st.markdown("**Add a user**")
    with st.form("new_user", clear_on_submit=True):
        n1, n2, n3 = st.columns(3)
        nu, nf, nr = n1.text_input("User name"), n2.text_input("Full name"), n3.selectbox("Role", config.ROLES, index=3)
        npw = st.text_input("Initial password", type="password", help=f"At least {config.MIN_PASSWORD_LEN} characters; share it securely and ask the user to change it.")
        if st.form_submit_button("Create user"):
            try:
                with session_scope(get_engine()) as s_:
                    auth.create_user(s_, nu, nf, nr, npw, by=me)
                st.success(f"User {nu} created.")
                st.rerun()
            except auth.AuthError as exc:
                st.error(str(exc))
    st.markdown("**Change a user**")
    pick = st.selectbox("User", users["username"].tolist(), key="users_pick")
    cur = users[users["username"] == pick].iloc[0]
    e1, e2 = st.columns(2)
    new_role = e1.selectbox("Role", config.ROLES, index=config.ROLES.index(cur["role"]) if cur["role"] in config.ROLES else 3, key=f"users_role_{pick}")
    new_active = e2.checkbox("Active", bool(cur["active"]), key=f"users_active_{pick}")
    new_pw = st.text_input("Set a new password (leave empty to keep the current one)", type="password", key=f"users_pw_{pick}")
    if st.button("Save user changes"):
        try:
            with session_scope(get_engine()) as s_:
                if new_role != cur["role"]:
                    auth.set_role(s_, pick, new_role, by=me)
                if new_active != bool(cur["active"]):
                    auth.set_active(s_, pick, new_active, by=me)
                if new_pw:
                    auth.set_password(s_, pick, new_pw, by=me)
            st.success("Saved.")
            st.rerun()
        except auth.AuthError as exc:
            st.error(str(exc))
    st.caption("Passwords are stored only as salted PBKDF2 hashes. Five wrong passwords lock an account for 10 minutes. Logins, failures, lockouts and every user change are in the audit log. "
               "Role checks are applied in the user interface; run the app behind HTTPS.")

with t5:
    url = config.DATABASE_URL
    st.code(url.split("@")[-1] if "@" in url else url)  # never display credentials
    st.dataframe(pd.DataFrame(table_counts(get_engine()).items(), columns=["table", "rows"]), width="stretch", hide_index=True)
    st.subheader("Backups")
    st.caption(f"Kept in `{config.BACKUP_DIR}`; the newest {config.BACKUP_KEEP} are retained per database. SQLite: consistent file copy. PostgreSQL: `pg_dump` (needs the PostgreSQL client tools). Restore steps are in docs/deployment.md.")
    if st.button("Back up now"):
        try:
            made = backup_database()
            st.success(f"Backup written: {made.name} ({made.stat().st_size / 1024:,.0f} KB)")
        except BackupError as exc:
            st.error(str(exc))
    bk = list_backups()
    if bk:
        st.dataframe(pd.DataFrame([{"file": p.name, "size_kb": round(p.stat().st_size / 1024), "written": pd.Timestamp(p.stat().st_mtime, unit="s")} for p in bk[:10]]), width="stretch", hide_index=True)
    else:
        st.info("No backups yet.")
    st.subheader("Reset database")
    st.warning("Destructive: drops all tables and reloads the fictional sample data. A backup is written first; if it cannot be written the reset is refused.")
    ok = st.checkbox("I understand all current data will be replaced")
    typed = st.text_input("Type RESET to confirm")
    no_backup = st.checkbox("Reset even if no backup can be made (I have my own backup)")
    if st.button("Reset to sample data", disabled=not (ok and typed == "RESET")):
        try:
            reset_with_sample(allow_no_backup=no_backup)
            st.cache_data.clear()
            st.success("Database reset and sample data reloaded.")
            st.rerun()
        except BackupError as exc:
            st.error(f"Reset refused, nothing was deleted: {exc}")
