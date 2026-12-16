import pandas as pd
import plotly.express as px
import streamlit as st

from services import auth_ui

from plotly.subplots import make_subplots

import config
from modules import dashboard_data as dd
from modules import digital_twin as dt
from modules import issue_manager as im
from modules import quality_engine as qe
from modules import reconciliation as rc
from services import scoring
from database.connection import get_engine
from services.ui_helpers import banner, get_engine_result, get_recon_result, get_twin_result, get_weights, load_table, page_header, show_chart

page_header("Executive Dashboard", "Registers and live data-quality figures from the validation engine. Charts cover quality by field and discipline, issues, asset distribution, the quality trend over saved runs and the correction closure rate.")
banner()

assets, docs, mobj, equip = load_table("assets"), load_table("documents"), load_table("model_objects"), load_table("equipment")
res = get_engine_result()
weights = get_weights()
kr = qe.summarize(res, weights)
ts = qe.tag_summary(res)
f = res.findings
idf = im.issues_frame(get_engine())
istat = im.statistics(idf)
exc = rc.review_status(get_recon_result().exceptions, rc.load_reviews(get_engine()))
unmatched_docs = f[f["rule_code"].isin(["REF-001", "REF-003"])].drop_duplicates(["record_table", "record_id"]).shape[0]
unmatched_3d = f[f["rule_code"] == "TWN-002"].drop_duplicates(["record_table", "record_id"]).shape[0]
fmt = lambda v: "n/a" if v is None else f"{v:.1f}%"

c = st.columns(5)
c[0].metric("Total assets", ts["total_assets"]); c[1].metric("Total TAGs", ts["total_tags"])
c[2].metric("Valid TAGs", ts["valid_tags"], help="Asset-register TAGs with no failure of TAG-001..TAG-007.")
c[3].metric("Duplicate TAG records", ts["duplicate_tag_records"], help="Asset records whose TAG is duplicated (after normalization).")
c[4].metric("Records missing attributes", ts["records_missing_attributes"], help=f"{ts['missing_attribute_cells']} blank mandatory cells in the asset register.")
c = st.columns(5)
c[0].metric("Records with unmatched documents", unmatched_docs, help="Records whose P&ID or datasheet reference is not in the document register (REF-001/REF-003).")
c[1].metric("Unmatched 3D model objects", unmatched_3d, help="Model objects whose TAG is not in the asset register (TWN-002).")
c[2].metric("Open issues", istat["open"], help="Issues that are not Closed or Rejected.")
c[3].metric("Closed issues", istat["closed"])
c[4].metric("Overall quality score", fmt(kr.overall), help=f"Weighted KPI score. {scoring.status_band(kr.overall)}.")
c = st.columns(5)
c[0].metric("Reconciliation exceptions", len(exc), help="Differences between the registers and the other sources (Data Reconciliation page).")
c[1].metric("Exceptions not reviewed", int((exc["review_status"] == "Not reviewed").sum()))
c[2].metric("Overdue issues", istat["overdue"])
c[3].metric("Issue closure rate", "n/a" if istat["closure_rate"] is None else f"{istat['closure_rate']:.0f}%")
c[4].metric("Avg days to close", "n/a" if istat["avg_days_to_close"] is None else f"{istat['avg_days_to_close']:.1f}")
tw = get_twin_result().summary
c = st.columns(5)
c[0].metric("Digital Twin readiness", tw["overall_status"], help=tw["reason"])
c[1].metric("Readiness score", "n/a" if tw["score"] is None else f"{tw['score']:.1f}", help=tw["formula"])
c[2].metric("Assets Ready", tw["counts"]["Ready"], help="Fully ready; see the Digital Twin Readiness page for the other statuses.")
c[3].metric("Assets Not Ready", tw["counts"]["Not Ready"])
c[4].metric("3D coverage", "n/a" if tw["coverage_pct"] is None else f"{tw['coverage_pct']:.1f}%", help="Data readiness only - not 3D visualization or live integration.")
st.caption(f"{kr.records_with_any_finding:,} of {kr.total_records:,} records have at least one validation finding; "
           f"{kr.records_with_critical_or_high:,} have a Critical/High finding. Details: TAG Validation page.")


SEV_COLORS = {"Critical": "#7B0000", "High": "#C0392B", "Medium": "#F0B429", "Low": "#F7DC6F", "Info": "#95A5A6"}
GROUP_COLORS = {dd.OPEN_GROUP: "#C0392B", dd.CLOSED_GROUP: "#2E8B57"}
LAYOUT = dict(margin=dict(l=0, r=0, t=40, b=0), height=330)
engine = get_engine()

st.subheader("Data quality")
k1, k2 = st.columns(2)
kt = pd.DataFrame([{"KPI": k.name, "Score %": k.score} for k in kr.kpis if k.score is not None])
fig = px.bar(kt, x="Score %", y="KPI", orientation="h", range_x=[0, 100], text="Score %", title="Data-quality KPIs")
fig.update_layout(yaxis=dict(autorange="reversed"), **LAYOUT)
show_chart(fig, k1)
by_field = dd.quality_by(res, weights, "field")
fig = px.bar(by_field, x="field", y="quality_score", text="quality_score", hover_data=["records", "with_critical_or_high"], title="Data quality by field (score %)", labels={"quality_score": "Quality score %", "field": "Field"})
fig.update_traces(texttemplate="%{text:.1f}")
fig.update_layout(yaxis_range=[min(by_field["quality_score"].min() - 5, 90) if len(by_field) else 0, 100], **LAYOUT)
show_chart(fig, k2)
q1, q2 = st.columns(2)
by_disc = dd.quality_by(res, weights, "discipline")
fig = px.bar(by_disc, x="discipline", y="quality_score", text="quality_score", hover_data=["records", "with_critical_or_high"], title="Data quality by discipline (score %)", labels={"quality_score": "Quality score %", "discipline": "Discipline"})
fig.update_traces(texttemplate="%{text:.1f}")
fig.update_layout(yaxis_range=[min(by_disc["quality_score"].min() - 5, 90) if len(by_disc) else 0, 100], **LAYOUT)
show_chart(fig, q1)
sev = f.groupby("severity").size().reindex([x for x in config.SEVERITIES if x in set(f["severity"])]).reset_index(name="findings")
fig = px.bar(sev, x="severity", y="findings", color="severity", color_discrete_map=SEV_COLORS, title="Validation findings by severity")
fig.update_layout(showlegend=False, **LAYOUT)
show_chart(fig, q2)
st.caption("Each score also reports how many of its records carry Critical/High findings (hover), so a high percentage cannot hide serious problems.")

st.subheader("Managed issues")
if idf.empty:
    st.info("No managed issues yet. Raise issues from the TAG Validation, Data Reconciliation or Digital Twin Readiness pages; severity, category and closure charts appear here.")
else:
    i1, i2 = st.columns(2)
    by_sev = dd.issues_by(idf, "severity")
    show_chart(px.bar(by_sev, x="severity", y="issues", color="group", color_discrete_map=GROUP_COLORS, title="Issues by severity").update_layout(**LAYOUT), i1)
    by_cat_i = dd.issues_by(idf, "category")
    show_chart(px.bar(by_cat_i, y="category", x="issues", color="group", orientation="h", color_discrete_map=GROUP_COLORS, title="Issues by category").update_layout(**LAYOUT), i2)

st.subheader("Asset distribution")
d1, d2 = st.columns(2)
eq_dist = dd.distribution(equip, "equipment_type")
if len(eq_dist):
    show_chart(px.pie(eq_dist, names="equipment_type", values="count", title="Equipment by equipment type").update_layout(**LAYOUT), d1)
by_cat = assets.groupby(["field", "category"]).size().reset_index(name="count")
show_chart(px.bar(by_cat, x="field", y="count", color="category", title="Assets by field and category").update_layout(**LAYOUT), d2)

st.subheader("Trend over time")
trend, rtrend = dd.quality_trend(engine), dd.readiness_trend(engine)
t1, t2 = st.columns(2)
if trend.empty:
    t1.info("No saved validation runs yet, so there is no trend. Use **Save snapshot** below (or Save validation run on the TAG Validation page); every saved run adds one real point. Nothing is simulated.")
else:
    kpi_lines = t1.checkbox("Show each KPI", key="dash_trend_kpis")
    cols_ = ["Overall", *config.KPI_NAMES] if kpi_lines else ["Overall"]
    long = trend.melt(id_vars=["run", "when"], value_vars=cols_, var_name="Series", value_name="Score %").dropna(subset=["Score %"])
    fig = px.line(long, x="when", y="Score %", color="Series", markers=True, hover_data=["run"], title=f"Data-quality score per saved run ({len(trend)} run{'s' if len(trend) != 1 else ''})")
    fig.update_layout(yaxis_range=[max(0, long["Score %"].min() - 5), 100], **LAYOUT)
    show_chart(fig, t1)
    if len(trend) == 1:
        t1.caption("Only one saved run so far; save another after correcting data to see a trend.")
if rtrend.empty:
    t2.info("No saved Digital Twin readiness assessments yet. Use **Save snapshot** below.")
else:
    fig = px.line(rtrend, x="started_at", y="score", markers=True, hover_data=["run_code", "overall_status"], title=f"Digital Twin readiness score per saved assessment ({len(rtrend)})", labels={"started_at": "when", "score": "Readiness score"})
    fig.update_layout(yaxis_range=[0, 100], **LAYOUT)
    show_chart(fig, t2)
b1, b2, _ = st.columns([1, 1, 2], vertical_alignment="bottom")
who = auth_ui.actor("Saved by", "dash_snapshot_user", container=b2)
if b1.button("Save snapshot", help="Saves one validation run and one readiness assessment now (the registers are not changed).", disabled=not auth_ui.can("save_run")):
    v = qe.run_validation(engine, who or "data.steward")
    r = dt.run_assessment(engine, who or "data.steward")
    st.cache_data.clear()
    st.success(f"Saved {v['run_code']} (score {v['overall']:.1f}) and {r['run_code']} (readiness {r['score']}).")
    st.rerun()

st.subheader("Correction closure rate")
cs = dd.closure_series(idf)
if cs.empty:
    st.info("No managed issues yet, so there is no closure rate. It is closed issues divided by all issues raised (rejected excluded), accumulated week by week.")
else:
    fig = make_subplots(specs=[[{"secondary_y": True}]])
    fig.add_bar(x=cs["period"], y=cs["opened"], name="Opened", marker_color="#C0392B")
    fig.add_bar(x=cs["period"], y=cs["closed"], name="Closed", marker_color="#2E8B57")
    fig.add_scatter(x=cs["period"], y=cs["closure_rate_pct"], name="Cumulative closure rate %", mode="lines+markers", line=dict(color="#0B3C6E"), secondary_y=True)
    fig.update_yaxes(title_text="Issues per week", secondary_y=False)
    fig.update_yaxes(title_text="Closure rate %", range=[0, 100], secondary_y=True)
    fig.update_layout(barmode="group", title="Issues opened and closed per week, and cumulative closure rate (weeks end on Sunday)", margin=dict(l=0, r=0, t=40, b=0), height=360)
    show_chart(fig)
    rate = istat["closure_rate"]
    st.caption(f"Closure rate now: {'n/a' if rate is None else f'{rate:.1f}%'} = closed / (all issues - rejected).")

st.subheader("Documents")
show_chart(px.bar(docs.groupby("document_type").size().reset_index(name="count"), x="document_type", y="count", title="Documents by type").update_layout(**LAYOUT))
