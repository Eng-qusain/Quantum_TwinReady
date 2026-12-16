import pandas as pd
import plotly.express as px
import streamlit as st

from services import auth_ui

import config
from database.connection import get_engine, session_scope
from modules import digital_twin as dt
from modules import issue_manager as im
from services.ui_helpers import banner, df_to_xlsx, get_twin_result, page_header, show_chart

page_header("Digital Twin Readiness",
            "Does the asset register agree with the (simulated) 3D model object register well enough to feed a Digital Twin? Every status and score is explained below.")
banner()
st.info("**What this measures.** Digital Twin *data* readiness: whether asset records and 3D model object records match, link to documents and are reviewed. "
        "It is **not** 3D visualization and **not** live operational integration - no 3D model is rendered and no plant or external system is connected. "
        "The model object register is simulated sample data.")

engine = get_engine()
full = get_twin_result()
COLORS = {"Ready": "#2E8B57", "Ready with Warnings": "#F0B429", "Not Ready": "#C0392B", "Not Reviewed": "#7F8C8D"}

if full.assets.empty and full.objects.empty:
    st.warning("There are no in-scope assets and no model objects to assess. Import the asset register and the 3D model object register under **Data Import**.")
    st.stop()

# ------------------------------------------------------------------ filters (every number below is recomputed for the selection)
with st.expander("Filters", expanded=False):
    a = full.assets
    f1, f2, f3, f4 = st.columns(4)
    s_field = f1.multiselect("Field", sorted(a["field"].dropna().unique()), key="tw_field")
    s_fac = f2.multiselect("Facility", sorted(a["facility"].dropna().unique()), key="tw_fac")
    s_cat = f3.multiselect("Asset category", sorted(a["category"].dropna().unique()), key="tw_cat")
    s_disc = f4.multiselect("Discipline", sorted(a["discipline"].dropna().unique()), key="tw_disc")
res = dt.apply_filters(full, s_field, s_fac, s_cat, s_disc)
sm = res.summary
filtered = bool(s_field or s_fac or s_cat or s_disc)

# ------------------------------------------------------------------ headline
c = st.columns(5)
c[0].metric("Overall readiness", sm["overall_status"], help=sm["reason"])
c[1].metric("Readiness score", "n/a" if sm["score"] is None else f"{sm['score']:.1f}", help=sm["formula"])
c[2].metric("Assets assessed", sm["in_scope"], help=f"Categories in scope: {', '.join(res.settings.scope)}. {full.out_of_scope} asset(s) in other categories are not assessed.")
c[3].metric("3D coverage", "n/a" if sm["coverage_pct"] is None else f"{sm['coverage_pct']:.1f}%", help="In-scope assets that have at least one model object carrying their TAG.")
c[4].metric("Assets with blockers", sm["assets_with_blockers"])
c = st.columns(5)
for col, s in zip(c[:4], config.READINESS_STATUSES):
    col.metric(s, sm["counts"][s])
    col.caption("n/a" if sm["percent"][s] is None else f"{sm['percent'][s]:.1f}% of assets")
c[4].metric("Model objects with link problems", sm["model_side_problems"], help="Objects with no matching asset, no TAG, or a model object ID used more than once.")
st.caption(f"**Why overall = {sm['overall_status']}:** {sm['reason']}  \nAssessed as of {res.as_of.isoformat()}"
           + (f" - filtered view ({sm['in_scope']} of {len(full.assets)} assets)." if filtered else "."))

t1, t2, t3, t4, t5 = st.tabs(["Summary", "Assets", "Model objects", "Checks and issues", "History and method"])

# ------------------------------------------------------------------ summary
with t1:
    g1, g2 = st.columns(2)
    cnt = pd.DataFrame({"Status": config.READINESS_STATUSES, "Assets": [sm["counts"][s] for s in config.READINESS_STATUSES]})
    show_chart(px.bar(cnt, x="Status", y="Assets", color="Status", color_discrete_map=COLORS, text="Assets", title="Assets by readiness status"), g1)
    by = st.selectbox("Break down by", ["field", "facility", "category", "discipline"], key="tw_by")
    bd = dt.breakdown(res, by)
    if not bd.empty:
        long = bd.melt(id_vars=[by, "assets", "score"], value_vars=config.READINESS_STATUSES, var_name="Status", value_name="Assets")
        show_chart(px.bar(long, x=by, y="Assets", color="Status", color_discrete_map=COLORS, hover_data=["score"], title=f"Readiness by {by}",
                          category_orders={"Status": config.READINESS_STATUSES}), g2)
        st.dataframe(bd.rename(columns={"score": "readiness score"}), width="stretch", hide_index=True)
    cs = dt.check_summary(res)
    cs = cs[cs["failing_records"] > 0].sort_values("failing_records", ascending=False)
    if len(cs):
        show_chart(px.bar(cs, y="check", x="failing_records", color="level", orientation="h", title="Failing checks (records)",
                          color_discrete_map={"Blocker": "#C0392B", "Warning": "#F0B429", "Review": "#7F8C8D"}).update_layout(yaxis=dict(autorange="reversed"), height=420))

# ------------------------------------------------------------------ assets
with t2:
    a = res.assets
    f1, f2, f3 = st.columns([1, 1, 2])
    s_stat = f1.multiselect("Status", config.READINESS_STATUSES, key="tw_status")
    only = f2.checkbox("Only assets with a problem", key="tw_only")
    q = f3.text_input("Search TAG / text", key="tw_q")
    view = a
    if s_stat:
        view = view[view["status"].isin(s_stat)]
    if only:
        view = view[view["status"] != "Ready"]
    if q:
        view = view[view.astype(str).apply(lambda col: col.str.contains(q, case=False, na=False, regex=False)).any(axis=1)]
    st.caption(f"{len(view)} of {len(a)} assessed asset(s) shown. Statuses: Not Ready (a blocker fails) > Not Reviewed (model object never validated) > Ready with Warnings > Ready.")
    cols = ["tag", "category", "field", "facility", "status", "score", "model_object_id", "model_object_status", "last_validation_date", "blockers", "warnings"]
    st.dataframe(view[cols], width="stretch", hide_index=True, height=420)
    d1, d2 = st.columns(2)
    d1.download_button("Download Excel", df_to_xlsx(view[cols], "Asset readiness"), "twin_readiness_assets.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    d2.download_button("Download CSV", view[cols].to_csv(index=False).encode("utf-8-sig"), "twin_readiness_assets.csv", "text/csv")
    if len(view):
        with st.expander("Why is this asset in this status?"):
            labels = {r.asset_id: f"{r.tag} - {r.status}" for r in view.itertuples()}      # fixed mapping: the widget may format its options later
            pick = st.selectbox("Asset", list(labels), format_func=labels.get, key="tw_pick")
            row = view[view["asset_id"] == pick].iloc[0]
            st.markdown(f"**{row['tag']}** ({row['category']}, {row['field']} / {row['facility']}) is **{row['status']}** - score {row['score']:g}.")
            det = res.checks[(res.checks["subject"] == "asset") & (res.checks["record_id"] == pick)]
            if det.empty:
                st.success("Every enabled check passes.")
            else:
                st.dataframe(det[["check_code", "check", "level", "description", "recommended_correction"]], width="stretch", hide_index=True)

# ------------------------------------------------------------------ model objects
with t3:
    o = res.objects
    st.caption("Model objects are also checked from their own side: an object whose TAG is not in the asset register, with no TAG, or sharing its ID with another object cannot be trusted in a Digital Twin.")
    s_state = st.multiselect("Link state", sorted(o["state"].unique()), key="tw_state")
    only_dup = st.checkbox("Duplicate model object IDs only", key="tw_dup")
    view = o
    if s_state:
        view = view[view["state"].isin(s_state)]
    if only_dup:
        view = view[view["duplicate_id"]]
    m1, m2, m3 = st.columns(3)
    m1.metric("Model objects", len(o)); m2.metric("Without asset record", sm["orphan_objects"]); m3.metric("Duplicate model object ID", sm["duplicate_id_objects"])
    st.dataframe(view.drop(columns=["id"]), width="stretch", hide_index=True, height=380)
    st.download_button("Download CSV", view.to_csv(index=False).encode("utf-8-sig"), "twin_model_objects.csv", "text/csv")

# ------------------------------------------------------------------ checks and issues
with t4:
    st.dataframe(dt.check_summary(res).drop(columns=["description"]), width="stretch", hide_index=True)
    ck = res.checks
    if ck.empty:
        st.success("No failing checks in the current selection.")
    else:
        lv = st.multiselect("Level", [x for x in ("Blocker", "Warning", "Review") if x in set(ck["level"])], default=["Blocker"], key="tw_lv")
        shown = ck[ck["level"].isin(lv)] if lv else ck
        st.caption(f"{len(shown)} finding(s) shown. Every finding names the record, the rule, the description and the recommended correction.")
        st.dataframe(shown[["subject", "tag", "model_object_id", "check_code", "check", "level", "field", "facility", "description", "recommended_correction"]],
                     width="stretch", hide_index=True, height=360)
        st.download_button("Download findings (Excel)", df_to_xlsx(shown, "Readiness findings"), "twin_readiness_findings.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        st.subheader("Raise issues")
        who = auth_ui.actor("Raise as", "tw_issue_user")
        ok = st.checkbox(f"I confirm creating up to {len(shown)} issue(s) for the findings shown (findings that already have an open issue are skipped)", key="tw_issue_ok")
        if st.button("Create issues for findings shown", disabled=not ok or shown.empty or not auth_ui.can("issues_manage")):
            with session_scope(engine) as s:
                out = im.issues_from_readiness(s, shown, res.assets, who or "data.steward")
            st.cache_data.clear()
            st.success(f"Created {out['created']} issue(s); {out['already_open']} already had an open issue. See Issue Management.")

# ------------------------------------------------------------------ history and method
with t5:
    st.subheader("Save this assessment")
    st.caption("Saving stores the run and the per-asset results (audit trail and later trends). The registers are not changed.")
    who = auth_ui.actor("Run by", "tw_run_user")
    if st.button("Save readiness assessment", type="primary", disabled=not auth_ui.can("save_run")):
        out = dt.run_assessment(engine, who or "data.steward")
        st.cache_data.clear()
        st.success(f"Saved {out['run_code']}: {out['in_scope']} assets, score {out['score']}, overall {out['overall_status']}.")
    runs = dt.list_runs(engine)
    if runs.empty:
        st.info("No saved assessments yet.")
    else:
        st.dataframe(runs, width="stretch", hide_index=True)
        run_labels = dict(zip(runs["id"], runs["run_code"]))
        rid = st.selectbox("Open a saved run", list(run_labels), format_func=run_labels.get, key="tw_run_pick")
        st.dataframe(dt.run_results(engine, rid), width="stretch", hide_index=True, height=300)
    st.divider()
    st.subheader("How readiness is decided")
    st.markdown("""
Each in-scope asset is matched to its model object on the **normalized TAG** (case, spaces, hyphens and underscores ignored). The first rule that applies sets the status:

1. **Not Ready** - a *blocker* check fails: no model object, ambiguous link (duplicate TAG), duplicate model object ID, object of the wrong type or in a different field/facility, or the equipment register points at another model object.
2. **Not Reviewed** - no blocker, but the model object is Draft or has no validation date, so readiness cannot be confirmed.
3. **Ready with Warnings** - reviewed and linked, but a *warning* check fails: missing or unknown document link, document differs from the register P&ID, TAG spelling differs, status Under Review, validation older than the limit, discipline differs, register lacks a 3D reference.
4. **Ready** - every enabled check passes.
""")
    st.markdown(f"**Score and overall status.** {sm['formula']}")
    st.dataframe(pd.DataFrame([{"check": c[0], "name": c[1], "level": res.settings.level(c[0]), "applies to": c[3], "meaning": c[4]} for c in dt.CHECKS]), width="stretch", hide_index=True)
    st.caption("Levels, points, thresholds, scope and the stale-validation limit are editable on the Configuration page. Demonstration conventions only - not an approved Waha standard.")
