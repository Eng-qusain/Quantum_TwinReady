from datetime import date

import pandas as pd
import plotly.express as px
import streamlit as st

from services import auth_ui

import config
from database.connection import get_engine
from modules import quality_engine as qe
from services import data_normalization as dn
from services import scoring
from services.ui_helpers import banner, df_to_xlsx, get_engine_result, get_weights, load_sql, page_header, show_chart

page_header("TAG Validation and Data Quality",
            "Configurable TAG checks and the five quality KPIs. Results are recomputed live from the current data; save a run to keep it in the history.")
banner()
engine = get_engine()
res_all = get_engine_result()
weights = get_weights()

# ------------------------------------------------------------------ run + history
with st.container(border=True):
    c1, c2, c3 = st.columns([2, 1, 3])
    user = auth_ui.actor("Run by", "val_user", container=c1)
    if c2.button("Save validation run", type="primary", help="Stores this run and all findings (validation_results) for audit and trends."):
        out = qe.run_validation(engine, triggered_by=user or "data.steward")
        st.cache_data.clear()
        st.session_state["val_saved"] = out
        st.rerun()
    saved = st.session_state.pop("val_saved", None)
    if saved:
        c3.success(f"Saved {saved['run_code']}: {saved['findings']} findings on {saved['records']} records (overall {saved['overall']:.1f}%).")
    runs = qe.list_runs(engine)
    c3.caption(f"Live results computed {res_all.ran_at:%Y-%m-%d %H:%M:%S} UTC. Saved runs: {len(runs)}"
               + (f" (latest {runs.iloc[0]['run_code']})" if len(runs) else " - none yet."))
    if len(runs):
        with st.expander("Saved validation runs"):
            st.dataframe(runs, width="stretch", hide_index=True)

# ------------------------------------------------------------------ filters
rec = res_all.records
with st.expander("Filters - they scope every KPI and table below", expanded=False):
    a, b, c, d = st.columns(4)
    f_ds = a.multiselect("Register / dataset", sorted(rec["dataset"].unique()))
    f_field = b.multiselect("Field", sorted(rec["field"].dropna().unique()))
    f_fac = c.multiselect("Facility", sorted(rec["facility"].dropna().unique()))
    f_area = d.multiselect("Area", sorted(rec["area"].dropna().unique()))
    e, f, g, h = st.columns(4)
    f_disc = e.multiselect("Discipline", sorted(rec["discipline"].dropna().unique()))
    f_type = f.multiselect("Equipment / record type", sorted(rec["record_type"].dropna().unique()))
    batches = load_sql("SELECT id, batch_code FROM import_batches ORDER BY id")
    f_batch = g.multiselect("Import batch", batches["batch_code"].tolist())
    use_dates = h.checkbox("Filter by load date", help="The date the record was loaded into the database.")
    d_from = d_to = None
    if use_dates:
        dd = st.date_input("Load date range", (date.today(), date.today()), key="val_dates")
        if isinstance(dd, tuple) and len(dd) == 2:
            d_from, d_to = dd
flt = qe.QualityFilters(f_ds, f_field, f_fac, f_area, f_disc, f_type,
                        batches[batches["batch_code"].isin(f_batch)]["id"].tolist(), d_from, d_to)
res = qe.apply_filters(res_all, flt)
if res.records.empty:
    st.warning("No records match the filters.")
    st.stop()
if flt.active:
    st.caption(f"Scope: {len(res.records):,} of {len(res_all.records):,} records.")

# ------------------------------------------------------------------ KPIs
kr = qe.summarize(res, weights)
fmt = lambda v: "n/a" if v is None else f"{v:.1f}%"
cols = st.columns(6)
cols[0].metric("Overall score", fmt(kr.overall), help="Weighted mean of the applicable KPIs. Weights are set in Configuration > KPI weights.")
for col, k in zip(cols[1:], kr.kpis):
    col.metric(k.name, fmt(k.score), help=f"{k.formula}\n\n{k.numerator:,} of {k.denominator:,} {k.unit} OK; {k.failing:,} failing.")
st.caption(f"Status: **{scoring.status_band(kr.overall)}**. Not averaged away: {kr.records_with_any_finding:,} of {kr.total_records:,} records have at least one finding, "
           f"{kr.records_with_critical_or_high:,} have a Critical/High finding.")

kt = pd.DataFrame([{"KPI": k.name, "Score %": None if k.score is None else round(k.score, 2), "OK": k.numerator, "Checked": k.denominator, "Failing": k.failing,
                    "Unit": k.unit, "Weight used": round(k.weight, 3), "Formula": k.formula} for k in kr.kpis])
left, right = st.columns([3, 2])
left.dataframe(kt, width="stretch", hide_index=True)
fig = px.bar(kt.dropna(subset=["Score %"]), x="Score %", y="KPI", orientation="h", range_x=[0, 100], text="Score %", title="KPI scores")
fig.update_layout(height=300, margin=dict(l=0, r=0, t=40, b=0), yaxis=dict(autorange="reversed"))
show_chart(fig, right)

# ------------------------------------------------------------------ detail tabs
rules = load_sql("SELECT rule_code, name, category, severity AS configured_severity, enabled FROM validation_rules ORDER BY rule_code")
t1, t2, t3, t4, t5 = st.tabs(["Validation results", "Summary by rule", "Missing and duplicates", "Mandatory attributes", "How scores are calculated"])

with t1:
    f = res.findings
    s1, s2, s3, s4 = st.columns(4)
    sel_rule = s1.multiselect("Rule", sorted(f["rule_code"].unique()), key="v_rule")
    sel_sev = s2.multiselect("Severity", [x for x in config.SEVERITIES if x in set(f["severity"])], key="v_sev")
    sel_tab = s3.multiselect("Register", sorted(f["record_table"].unique()), key="v_tab")
    q = s4.text_input("Search TAG / text", key="v_q")
    view = f
    if sel_rule:
        view = view[view["rule_code"].isin(sel_rule)]
    if sel_sev:
        view = view[view["severity"].isin(sel_sev)]
    if sel_tab:
        view = view[view["record_table"].isin(sel_tab)]
    if q:
        view = view[view.astype(str).apply(lambda s: s.str.contains(q, case=False, na=False, regex=False)).any(axis=1)]
    m = st.columns(5)
    m[0].metric("Findings shown", len(view))
    for i, sev in enumerate(["Critical", "High", "Medium", "Low"]):
        m[i + 1].metric(sev, int((view["severity"] == sev).sum()))
    show = view.rename(columns={"record_table": "register", "record_id": "record_id", "validated_at": "validation_timestamp"})[
        ["register", "record_id", "tag", "rule_code", "issue_type", "severity", "description", "recommended_correction", "validation_timestamp"]]
    st.dataframe(show, width="stretch", hide_index=True, height=420)
    d1, d2 = st.columns(2)
    d1.download_button("Download CSV", show.to_csv(index=False).encode("utf-8-sig"), "tag_validation_results.csv", "text/csv")
    d2.download_button("Download Excel", df_to_xlsx(show, "Validation results"), "tag_validation_results.xlsx",
                       "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

with t2:
    ev = res.evaluated.drop_duplicates(["rule_code", "dataset", "record_id"]).groupby("rule_code").size().rename("records_checked")
    fl = res.findings.drop_duplicates(["rule_code", "record_table", "record_id"]).groupby("rule_code").size().rename("records_failing")
    rs = rules.merge(ev, on="rule_code", how="left").merge(fl, on="rule_code", how="left").fillna({"records_checked": 0, "records_failing": 0})
    rs["records_checked"] = rs["records_checked"].astype(int)
    rs["records_failing"] = rs["records_failing"].astype(int)
    rs["pass_rate_%"] = (100 * (1 - rs["records_failing"] / rs["records_checked"].where(rs["records_checked"] > 0))).round(1)
    rs["status"] = rs.apply(lambda r: "disabled" if not r["enabled"] else ("no records to check" if r["records_checked"] == 0 else "evaluated"), axis=1)
    st.dataframe(rs.drop(columns="enabled"), width="stretch", hide_index=True)
    sev = res.findings.groupby("severity").size().reindex([s for s in config.SEVERITIES if s in set(res.findings["severity"])]).reset_index(name="findings")
    cat = res.findings.groupby("category").size().reset_index(name="findings")
    g1, g2 = st.columns(2)
    show_chart(px.bar(sev, x="severity", y="findings", title="Findings by severity"), g1)
    show_chart(px.bar(cat, x="category", y="findings", title="Findings by KPI category"), g2)

with t3:
    f = res.findings
    st.markdown("**Missing TAGs**")
    mt = f[f["rule_code"] == "TAG-001"][["record_table", "record_id", "description", "recommended_correction"]]
    st.dataframe(mt, width="stretch", hide_index=True) if len(mt) else st.success("No missing TAGs in scope.")
    st.markdown("**Duplicate TAGs** (grouped after normalization)")
    dp = f[f["rule_code"] == "TAG-002"].copy()
    if len(dp):
        dp["normalized_tag"] = dp["tag"].map(dn.normalize_tag_key)
        st.dataframe(dp.sort_values(["normalized_tag", "record_table", "record_id"])[["normalized_tag", "tag", "record_table", "record_id", "severity", "description"]],
                     width="stretch", hide_index=True)
    else:
        st.success("No duplicate TAGs in scope.")
    st.markdown("**Records with missing mandatory attributes**")
    mc = res.cells[res.cells["filled"] < res.cells["required"]].merge(res.records[["dataset", "record_id", "tag", "field", "facility"]], on=["dataset", "record_id"], how="left")
    mc["missing_count"] = mc["required"] - mc["filled"]
    st.dataframe(mc[["dataset", "record_id", "tag", "field", "facility", "missing_count", "missing_fields"]], width="stretch", hide_index=True) if len(mc) else st.success("All mandatory attributes are populated in scope.")

with t4:
    by = res.cells.groupby("dataset").agg(records=("record_id", "count"), required=("required", "sum"), filled=("filled", "sum")).reset_index()
    by["missing_cells"] = by["required"] - by["filled"]
    by["completeness_%"] = (100 * by["filled"] / by["required"]).round(2)
    st.dataframe(by, width="stretch", hide_index=True)
    ex = res.cells[res.cells["missing_fields"] != ""].assign(field_name=lambda d: d["missing_fields"].str.split(", ")).explode("field_name")
    if len(ex):
        top = ex.groupby(["dataset", "field_name"]).size().reset_index(name="blank_cells").sort_values("blank_cells", ascending=False)
        st.markdown("**Most frequently blank mandatory fields**")
        st.dataframe(top, width="stretch", hide_index=True)
    st.caption("Mandatory fields are configurable per register under Configuration > Validation rules. Corrosion allowance is only required for carbon steel lines.")

with t5:
    st.markdown("""
**Formulas** (shown with the counts on each KPI card so nothing is hidden):

| KPI | Formula | Level |
|---|---|---|
| Completeness | populated mandatory cells / required mandatory cells x 100 | cell |
| Validity | (records checked by validity rules - records failing any) / records checked x 100 | record |
| Uniqueness | (records checked for duplicates - records involved in a duplicate) / records checked x 100 | record |
| Consistency | (records checked by consistency rules - records failing any) / records checked x 100 | record |
| Referential Integrity | (records with references - records with a broken or unknown reference) / records with references x 100 | record |

**Overall score** = weighted mean of the KPIs that could be evaluated; the weights are re-normalised over those KPIs. A KPI with nothing to check shows *n/a*, not 100 %.

**Reading the scores honestly:** a high percentage can still hide serious problems. Always read the failing counts and the Critical/High record count next to it.

**Notes**
- In the sample data the *assets* register mirrors the domain registers, so one underlying problem can appear in both. Use the *Register / dataset* filter to look at one register at a time.
- The rule catalogue (what each rule checks, severity and category) is under Configuration > Validation rules. Rules and severities are demonstration conventions, not approved Waha standards.
- TWN-001..003 are the validation-rule view of the model object register; the full Digital Twin readiness assessment (status per asset, score) is on the **Digital Twin Readiness** page.
""")
    st.markdown("**Weights currently in use:** " + ", ".join(f"{k}: {v:.0%}" for k, v in kr.weights_used.items()))
