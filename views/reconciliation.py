import pandas as pd
import plotly.express as px
import streamlit as st

from services import auth_ui

import config
from database.connection import get_engine, session_scope
from modules import issue_manager as im
from modules import reconciliation as rc
from services.ui_helpers import banner, df_to_xlsx, get_recon_result, load_table, page_header, show_chart

page_header("Data Reconciliation",
            "Compare the registers with datasheets, line lists, P&ID tag lists, the asset register and the 3D model register. Differences are shown side by side; "
            "nothing is overwritten - you review each one and record the approved correction.")
banner()
engine = get_engine()
res = get_recon_result()
ex_all = rc.review_status(res.exceptions, rc.load_reviews(engine))

if load_table("document_extracts").empty:
    st.warning("No document extracts are loaded, so the comparisons against datasheets, the line list and P&ID tag lists can only report every register record as *missing*. "
               "Import your extracts under **Data Import** (target: Document Extracts), or use **Configuration > Database > Reset to sample data** to load the demonstration extracts.")

# ------------------------------------------------------------------ scope + headline numbers
names = list(rc.COMPARISONS.values())
chosen = st.multiselect("Comparisons", names, default=names, help="Each comparison matches records on the normalized TAG (case, spaces, hyphens and underscores ignored).")
ex = ex_all[ex_all["comparison"].isin(chosen)]
if ex.empty:
    st.success("No exceptions in the selected comparisons." if chosen else "Select at least one comparison.")
    st.stop()
reviewed = ex["decision"].notna()
c = st.columns(5)
c[0].metric("Exceptions", len(ex)); c[1].metric("High severity", int((ex["severity"] == "High").sum()) + int((ex["severity"] == "Critical").sum()))
c[2].metric("Not yet reviewed", int((ex["review_status"] == "Not reviewed").sum()), help="Reviewed exceptions keep their recorded decision; 'Re-review needed' means the values changed afterwards.")
c[3].metric("Reviewed", int(reviewed.sum())); c[4].metric("Re-review needed", int((ex["review_status"] == "Re-review needed").sum()))
st.caption(f"Tolerance for numeric values: {config.RECON_TOLERANCE_PCT}% (after unit conversion). Whitespace-only TAG differences are reported by TAG validation (TAG-004), not here.")

t1, t2, t3, t4 = st.tabs(["Summary", "Exceptions and review", "Exception report", "How it works"])

with t1:
    piv = ex.pivot_table(index="exception_type", columns="comparison", values="exception_key", aggfunc="count", fill_value=0)
    piv["Total"] = piv.sum(axis=1)
    st.dataframe(piv.sort_values("Total", ascending=False), width="stretch")
    g = ex.groupby(["comparison", "severity"]).size().reset_index(name="exceptions")
    show_chart(px.bar(g, y="comparison", x="exceptions", color="severity", orientation="h", title="Exceptions by comparison and severity",
                           category_orders={"severity": config.SEVERITIES}))

with t2:
    f1, f2, f3, f4 = st.columns(4)
    s_type = f1.multiselect("Exception type", sorted(ex["exception_type"].unique()))
    s_sev = f2.multiselect("Severity", [x for x in config.SEVERITIES if x in set(ex["severity"])])
    s_rev = f3.multiselect("Review status", sorted(ex["review_status"].unique()))
    q = f4.text_input("Search TAG / text")
    view = ex
    if s_type:
        view = view[view["exception_type"].isin(s_type)]
    if s_sev:
        view = view[view["severity"].isin(s_sev)]
    if s_rev:
        view = view[view["review_status"].isin(s_rev)]
    if q:
        view = view[view.astype(str).apply(lambda col: col.str.contains(q, case=False, na=False, regex=False)).any(axis=1)]
    st.caption(f"{len(view)} exception(s) shown")
    show = view[["comparison", "exception_type", "severity", "tag", "attribute", "left_value", "right_value", "review_status", "detail"]].rename(
        columns={"left_value": "register_value", "right_value": "source_value"})
    st.dataframe(show, width="stretch", hide_index=True, height=320)

    st.subheader("Review an exception")
    if view.empty:
        st.info("No exceptions match the filters.")
    else:
        opts = view.head(1000)
        label = {r.exception_key: f"{r.tag} - {r.exception_type} - {r.attribute} ({r.comparison})" for r in opts.itertuples()}
        pick = st.selectbox("Select exception", list(label), format_func=label.get, key="rec_pick")
        e = opts[opts["exception_key"] == pick].iloc[0]
        st.markdown(f"**{e['exception_type']}** on **{e['tag']}** - severity **{e['severity']}** - {e['comparison']}")
        side = pd.DataFrame({"": ["Source", "Record ID", "Attribute", "Value"], "Register (left)": [e["left_source"], e["left_record_id"] or "-", e["attribute"], e["left_value"]],
                             "Source document / other register (right)": [e["right_source"], e["right_record_id"] or "-", e["attribute"], e["right_value"]]}).astype(str)
        st.table(side.set_index(""))
        st.markdown(f"**What differs:** {e['detail']}  \n**Recommended action:** {e['recommended_action']}")
        if pd.notna(e["decision"]):
            st.info(f"Current review: **{e['review_status']}** by {e['reviewed_by']} - approved value: {e['approved_value'] or '-'} - comment: {e['comment'] or '-'}")
        with st.form("review_form"):
            decision = st.selectbox("Decision", config.RECON_DECISIONS, index=config.RECON_DECISIONS.index(e["decision"]) if pd.notna(e["decision"]) else 0)
            approved = st.text_input("Approved correction (needed for 'Custom correction'; filled automatically for the other value choices)", value=e["approved_value"] if pd.notna(e["approved_value"]) else "")
            comment = st.text_area("Comment / evidence (needed to waive)", value=e["comment"] if pd.notna(e["comment"]) else "", height=70)
            reviewer = auth_ui.actor("Reviewed by", "rec_reviewer", "reviewer")
            save = st.form_submit_button("Save review", type="primary", disabled=not auth_ui.can("reconcile"))
        if save:
            try:
                with session_scope(engine) as s:
                    rc.save_review(s, e.to_dict(), decision, reviewer, approved, comment)
                st.success("Review saved. The registers were not changed - the approved correction is recorded here and can be raised as an issue.")
                st.rerun()
            except ValueError as err:
                st.error(str(err))
        i1, i2 = st.columns(2)
        who = auth_ui.actor("Raise as", "rec_issue_user", container=i1)
        if i2.button("Create issue for this exception", disabled=not auth_ui.can("issues_manage")):
            with session_scope(engine) as s:
                out = im.issues_from_exceptions(s, pd.DataFrame([e]), who or "data.steward")
            st.cache_data.clear()
            st.success(f"Issue {out['codes'][0]} " + ("created." if out["created"] else "already exists and is still open."))
        st.divider()
        n = len(view)
        st.markdown(f"**Bulk:** create issues for all {n} exception(s) currently shown (exceptions that already have an open issue are skipped).")
        ok = st.checkbox(f"I confirm creating up to {n} issue(s)", key="rec_bulk_ok")
        if st.button("Create issues for all shown", disabled=not ok or not auth_ui.can("issues_manage")):
            with session_scope(engine) as s:
                out = im.issues_from_exceptions(s, view, who or "data.steward")
            st.cache_data.clear()
            st.success(f"Created {out['created']} issue(s); {out['already_open']} already had an open issue. See Issue Management.")

with t3:
    st.caption("Side-by-side exception report for the exceptions and filters above (all comparisons selected in the header).")
    rep = rc.exception_report(ex)
    d1, d2 = st.columns(2)
    d1.download_button("Download Excel exception report", df_to_xlsx(rep, "Exceptions"), "reconciliation_exceptions.xlsx",
                       "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    d2.download_button("Download CSV", rep.to_csv(index=False).encode("utf-8-sig"), "reconciliation_exceptions.csv", "text/csv")
    st.dataframe(rep, width="stretch", hide_index=True, height=360)

with t4:
    st.markdown("""
**Comparisons**
| Comparison | Left (register) | Right (other source) |
|---|---|---|
| Equipment Register vs Equipment Datasheets | equipment | datasheet extracts |
| Pipeline Register vs Line List | pipelines | line-list extracts |
| Equipment Register vs P&ID | equipment | P&ID tag-list extracts (equipment) |
| Instrument Index vs P&ID | instruments | P&ID tag-list extracts (instruments) |
| Asset Register vs 3D Model Objects | assets (equipment, valves, instruments) | simulated 3D model object register |
| Asset Register vs Detailed Registers | assets | wells, pipelines, equipment, valves, instruments |

**Exception types:** missing record, unmatched TAG, duplicate TAG (ambiguous), TAG spelling differs, conflicting description / pressure rating / temperature rating / unit / attribute / location / status,
different equipment type, missing value, missing or incorrect document reference, incorrect revision reference, missing 3D object reference, conflicting 3D reference.

**Rules of the road**
- Records are matched on the normalized TAG. If a TAG occurs more than once on either side it is reported once as *ambiguous* and not compared further.
- Numbers are compared after unit conversion with a small tolerance; different units are reported as a unit exception (Low if the values are equivalent, High if not).
- Nothing is overwritten. A review records *your* decision and approved correction; raising an issue carries that correction into the issue.
- The reference data (datasheets, line list, P&ID tag lists) are **document extracts** you import under Data Import (target: Document Extracts). Here they are fictional sample data.
- Wells and pipelines are not expected to have 3D objects in this demonstration, so they are not reported as missing a model object.
""")
