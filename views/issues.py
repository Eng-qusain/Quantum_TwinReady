import pandas as pd
import plotly.express as px
import streamlit as st

from services import auth_ui

import config
from database.connection import get_engine, session_scope
from modules import issue_manager as im
from modules.import_manager import load_hierarchy
from services.ui_helpers import banner, df_to_xlsx, get_engine_result, page_header, show_chart

page_header("Issue Management", "Track every data-quality problem from identification to verified closure. Issues and their history are never deleted.")
banner()
engine = get_engine()
df = im.issues_frame(engine)
user = auth_ui.actor("Working as", "issue_user", container=st.sidebar)
can_manage, can_verify = auth_ui.can("issues_manage"), auth_ui.can("issues_verify")
if not (can_manage or can_verify):
    st.info("Your role can read issues but not change them.")

t1, t2, t3, t4 = st.tabs(["Issue register", "Issue detail and workflow", "Create issues", "Statistics"])

# ------------------------------------------------------------------ register
with t1:
    st_ = im.statistics(df)
    c = st.columns(6)
    c[0].metric("Total", st_["total"]); c[1].metric("Open", st_["open"]); c[2].metric("Overdue", st_["overdue"], help="Past the target correction date and not closed or rejected.")
    c[3].metric("Closed", st_["closed"]); c[4].metric("Rejected", st_["rejected"])
    c[5].metric("Closure rate", "n/a" if st_["closure_rate"] is None else f"{st_['closure_rate']:.0f}%", help="Closed / (all issues - rejected).")
    if df.empty:
        st.info("No issues yet. Use *Create issues* to raise them from validation findings or reconciliation exceptions, or add one manually.")
    else:
        f1, f2, f3, f4 = st.columns(4)
        s_status = f1.multiselect("Status", config.ISSUE_STATUSES, key="r_status")
        s_sev = f2.multiselect("Severity", config.SEVERITIES, key="r_sev")
        s_pri = f3.multiselect("Priority", config.PRIORITIES, key="r_pri")
        s_resp = f4.multiselect("Responsible", sorted(df["responsible_party"].dropna().unique()), key="r_resp")
        g1, g2, g3, g4 = st.columns(4)
        s_field = g1.multiselect("Field", sorted(df["field"].dropna().unique()), key="r_field")
        s_src = g2.multiselect("Source", sorted(df["source_type"].dropna().unique()), key="r_src")
        overdue_only = g3.checkbox("Overdue only", key="r_over")
        q = g4.text_input("Search", key="r_q")
        v = df
        for col, sel in (("status", s_status), ("severity", s_sev), ("priority", s_pri), ("responsible_party", s_resp), ("field", s_field), ("source_type", s_src)):
            if sel:
                v = v[v[col].isin(sel)]
        if overdue_only:
            v = v[v["overdue"]]
        if q:
            v = v[v.astype(str).apply(lambda col: col.str.contains(q, case=False, na=False, regex=False)).any(axis=1)]
        cols = ["issue_code", "related_tag", "category", "severity", "priority", "status", "responsible_party", "field", "facility", "discipline", "date_identified", "target_date",
                "overdue", "age_days", "closure_date", "reviewed_by", "source_type", "description"]
        st.caption(f"{len(v)} issue(s) shown")
        st.dataframe(v[cols], width="stretch", hide_index=True, height=380)
        d1, d2 = st.columns(2)
        out = v.drop(columns=["id", "source_key", "validation_result_id"])
        d1.download_button("Download Excel", df_to_xlsx(out, "Issue register"), "issue_register.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        d2.download_button("Download CSV", out.to_csv(index=False).encode("utf-8-sig"), "issue_register.csv", "text/csv")

# ------------------------------------------------------------------ detail + workflow
with t2:
    if df.empty:
        st.info("No issues yet.")
    else:
        labels = {int(r.id): f"{r.issue_code} - {r.related_tag or 'no TAG'} - {r.category} [{r.status}]" for r in df.itertuples()}
        iid = st.selectbox("Issue", list(labels), format_func=labels.get, key="issue_pick")
        row = df[df["id"] == iid].iloc[0]
        a, b, c, d = st.columns(4)
        a.metric("Status", row["status"]); b.metric("Severity / priority", f"{row['severity']} / {row['priority']}")
        c.metric("Responsible", row["responsible_party"] or "Unassigned"); d.metric("Target date", "-" if pd.isna(row["target_date"]) else f"{row['target_date']:%Y-%m-%d}" + (" (overdue)" if row["overdue"] else ""))
        st.markdown(f"**{row['category']}** - TAG **{row['related_tag'] or '-'}** - {row['field'] or '-'} / {row['facility'] or '-'} - discipline {row['discipline'] or '-'} - source: {row['source_type']}")
        st.write(row["description"])
        closed = row["status"] in config.CLOSED_STATUSES

        left, right = st.columns(2)
        with left:
            st.subheader("Details")
            if closed:
                st.info(f"This issue is {row['status']} and read-only. Re-open it (with a reason) to change it.")
            with st.form("edit_form"):
                e_resp = st.text_input("Responsible party", row["responsible_party"] or "", disabled=closed)
                e_sev = st.selectbox("Severity", config.SEVERITIES, index=config.SEVERITIES.index(row["severity"]), disabled=closed)
                e_pri = st.selectbox("Priority", config.PRIORITIES, index=config.PRIORITIES.index(row["priority"]), disabled=closed)
                e_tgt = st.date_input("Target correction date", value=None if pd.isna(row["target_date"]) else row["target_date"].date(), disabled=closed)
                e_prop = st.text_area("Proposed correction", row["proposed_correction"] or "", height=80, disabled=closed)
                e_appr = st.text_area("Approved correction", row["approved_correction"] or "", height=80, disabled=closed)
                e_evid = st.text_area("Evidence (document, drawing revision, photo reference...)", row["evidence"] or "", height=80, disabled=closed)
                e_rev = st.text_input("Reviewed by (verifier)", row["reviewed_by"] or "", disabled=closed or auth_ui.enabled(), help="With access control on, the verifier is recorded from the verifier's own login when the issue is closed.")
                saved = st.form_submit_button("Save changes", disabled=closed or not can_manage)
            if saved:
                try:
                    with session_scope(engine) as s:
                        changed = im.update_issue(s, int(iid), {"responsible_party": e_resp, "severity": e_sev, "priority": e_pri, "target_date": e_tgt, "proposed_correction": e_prop,
                                                                "approved_correction": e_appr, "evidence": e_evid, "reviewed_by": e_rev}, user)
                    st.success(f"Saved ({', '.join(changed)})." if changed else "Nothing changed.")
                    st.rerun()
                except ValueError as err:
                    st.error(str(err))
        with right:
            st.subheader("Workflow")
            nxt = [t for t in im.allowed_transitions(row["status"]) if (can_verify if t in ("Closed", "Rejected") else can_manage)]
            st.caption(f"Current status: **{row['status']}**. Allowed next: {', '.join(nxt) or 'none'}")
            target = st.selectbox("Move to", nxt, key=f"wf_target_{iid}")
            hints = {"Assigned": "needs a responsible party", "In Progress": "needs a responsible party", "Pending Verification": "needs a proposed correction",
                     "Closed": "needs approved correction, evidence and a verifier different from the responsible party", "Rejected": "needs a reason", "Open": "re-opening needs a reason"}
            if target in hints:
                st.caption(f"To {target}: {hints[target]} (fill the fields in *Details* and save, or enter them below).")
            w_resp = st.text_input("Responsible party", row["responsible_party"] or "", key=f"wf_resp_{iid}") if target in ("Assigned", "In Progress") else None
            w_prop = st.text_area("Proposed correction", row["proposed_correction"] or "", key=f"wf_prop_{iid}", height=70) if target == "Pending Verification" else None
            w = {}
            if target == "Closed":
                w_appr = st.text_area("Approved correction", row["approved_correction"] or "", key=f"wf_appr_{iid}", height=70)
                w_evid = st.text_area("Evidence", row["evidence"] or "", key=f"wf_evid_{iid}", height=70)
                w_rev = st.text_input("Verified by", user if auth_ui.enabled() else (row["reviewed_by"] or ""), key=f"wf_rev_{iid}", disabled=auth_ui.enabled())
                w = {"approved_correction": w_appr, "evidence": w_evid, "reviewed_by": w_rev}
            if w_resp is not None:
                w = {"responsible_party": w_resp}
            if w_prop is not None:
                w = {"proposed_correction": w_prop}
            w_comment = st.text_area("Comment / reason", key=f"wf_comment_{iid}", height=70)
            if st.button(f"Move to {target}" if target else "No further steps", disabled=not target, type="primary"):
                try:
                    with session_scope(engine) as s:
                        im.transition(s, int(iid), target, user, w_comment, **w)
                    st.success(f"Status changed to {target}.")
                    st.rerun()
                except ValueError as err:
                    st.error(str(err))
            st.subheader("Add a comment")
            note = st.text_input("Comment", key=f"note_{iid}")
            if st.button("Add comment", disabled=not (can_manage or can_verify)):
                try:
                    with session_scope(engine) as s:
                        im.add_comment(s, int(iid), user, note)
                    st.rerun()
                except ValueError as err:
                    st.error(str(err))
        st.subheader("History and audit trail")
        st.dataframe(im.history_frame(engine, int(iid)), width="stretch", hide_index=True)

# ------------------------------------------------------------------ create
with t3:
    st.subheader("From validation findings")
    res = get_engine_result()
    sev_pick = st.multiselect("Severities to raise", [s for s in config.SEVERITIES if s in set(res.findings["severity"])], default=[s for s in ["Critical", "High"] if s in set(res.findings["severity"])], key="c_sev")
    rules_pick = st.multiselect("Only these rules (optional)", sorted(res.findings["rule_code"].unique()), key="c_rules")
    sel = res.findings[res.findings["severity"].isin(sev_pick)] if sev_pick else res.findings.iloc[0:0]
    if rules_pick:
        sel = sel[sel["rule_code"].isin(rules_pick)]
    open_keys = set(df.loc[~df["status"].isin(config.CLOSED_STATUSES), "source_key"].dropna())
    already = int(sum(im.finding_key(r.rule_code, r.record_table, r.record_id) in open_keys for r in sel.itertuples()))
    st.write(f"{len(sel)} finding(s) selected, {already} already have an open issue, **{len(sel) - already} would be created**.")
    ok = st.checkbox(f"I confirm creating {len(sel) - already} issue(s)", key="c_ok")
    if st.button("Create issues from these findings", disabled=not (ok and len(sel) > already and can_manage)):
        with session_scope(engine) as s:
            out = im.issues_from_findings(s, sel, res.records, user)
        st.cache_data.clear()
        st.success(f"Created {out['created']} issue(s); {out['already_open']} already open.")
        st.rerun()
    st.caption("Priority follows severity (Critical P1, High P2, Medium P3, Low P4) and the target date follows the priority (P1 7 days, P2 14, P3 30, P4 60). Exceptions from "
               "*Data Reconciliation* are raised on that page.")
    st.divider()
    st.subheader("Raise an issue manually")
    with session_scope(engine) as s:
        hier = load_hierarchy(s)
    with st.form("manual_form"):
        m1, m2 = st.columns(2)
        m_cat = m1.text_input("Category", "Field observation")
        m_tag = m2.text_input("Related TAG")
        m_desc = st.text_area("Description", height=80)
        m3, m4, m5 = st.columns(3)
        m_sev = m3.selectbox("Severity", config.SEVERITIES, index=2)
        m_field = m4.selectbox("Field", ["(none)"] + sorted(hier["fields"]))
        m_disc = m5.text_input("Discipline")
        m_resp = st.text_input("Responsible party (optional)")
        m_prop = st.text_area("Proposed correction (optional)", height=60)
        go = st.form_submit_button("Create issue", type="primary", disabled=not can_manage)
    if go:
        try:
            with session_scope(engine) as s:
                issue, _ = im.create_issue(s, category=m_cat, description=m_desc, severity=m_sev, created_by=user, related_tag=m_tag, discipline=m_disc, responsible_party=m_resp,
                                           proposed_correction=m_prop, field_id=hier["fields"].get(m_field))
                code = issue.issue_code
            st.success(f"Created {code}.")
            st.rerun()
        except ValueError as err:
            st.error(str(err))

# ------------------------------------------------------------------ statistics
with t4:
    if df.empty:
        st.info("Statistics appear once issues exist.")
    else:
        stt = im.statistics(df)
        k = st.columns(4)
        k[0].metric("Open issues", stt["open"]); k[1].metric("Overdue", stt["overdue"])
        k[2].metric("Closure rate", "n/a" if stt["closure_rate"] is None else f"{stt['closure_rate']:.0f}%")
        k[3].metric("Average days to close", "n/a" if stt["avg_days_to_close"] is None else f"{stt['avg_days_to_close']:.1f}")
        g1, g2 = st.columns(2)
        show_chart(px.bar(stt["by_status"].reset_index(), x="status", y="count", title="Issues by status"), g1)
        show_chart(px.bar(stt["by_severity"].reset_index(), x="severity", y="count", title="Issues by severity"), g2)
        g3, g4 = st.columns(2)
        show_chart(px.bar(stt["by_category"].reset_index().head(15), x="count", y="category", orientation="h", title="Issues by category"), g3)
        show_chart(px.bar(stt["by_responsible"].reset_index(), x="responsible_party", y="count", title="Open issues by responsible party"), g4)
        od = df[df["overdue"]][["issue_code", "related_tag", "category", "severity", "responsible_party", "target_date", "age_days"]]
        st.markdown("**Overdue issues**")
        st.dataframe(od, width="stretch", hide_index=True) if len(od) else st.success("No overdue issues.")
