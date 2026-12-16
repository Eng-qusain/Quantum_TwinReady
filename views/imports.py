from pathlib import Path

import pandas as pd
import streamlit as st

from services import auth_ui

import config
from database.connection import get_engine, session_scope
from modules import import_manager as im
from modules.column_mapper import DATASET_LABELS, NO_MAP, suggest_dataset, suggest_mapping, target_fields, validate_mapping
from services.ui_helpers import banner, page_header

page_header("Data Import", "Upload legacy CSV / Excel data, map columns, check it in a dry run, then import. Nothing is imported until you confirm.")
banner()
auth_ui.require("import", "Data Import")
engine = get_engine()


@st.cache_data(show_spinner=False, max_entries=4)
def _parse(name: str, content: bytes, sheet: str | None, encoding: str | None) -> im.ParsedFile:
    return im.read_upload(name, content, sheet=sheet, encoding=encoding)


@st.cache_data(show_spinner=False, max_entries=4)
def _sheets(content: bytes, ext: str) -> list[str]:
    return im.list_sheets(content, ext)


def _plan_table(plan: im.ImportPlan) -> pd.DataFrame:
    return pd.DataFrame([{"source_row": a["row_number"], **a["mapped"], "warnings": "; ".join(a["warnings"])} for a in plan.accepted])


def new_import() -> None:
    last = st.session_state.get("last_import")
    if last:
        st.success(f"Import **{last['batch_code']}** finished: {last['accepted']} record(s) imported, {last['rejected']} rejected. "
                   "All source rows (including rejected ones) are stored with their original values.")
        if last["rejected"]:
            rep = im.rejected_df_from_batch(engine, last["batch_id"])
            c1, c2 = st.columns(2)
            c1.download_button("Rejected-record report (Excel)", im.rejected_report_xlsx(rep), f"{last['batch_code']}_rejected.xlsx",
                               "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
            c2.download_button("Rejected-record report (CSV)", im.rejected_csv_bytes(rep), f"{last['batch_code']}_rejected.csv", "text/csv")
        if st.button("Start another import"):
            st.session_state.pop("last_import", None)
            st.session_state.pop("plan", None)
            st.rerun()
        return

    up = st.file_uploader("Drag and drop a CSV or Excel file here", type=["csv", "xlsx", "xls"],
                          help=f"Maximum {config.MAX_UPLOAD_MB} MB. Files are validated and never executed.")
    with st.expander("Try the demo legacy files"):
        for f in ("legacy_equipment_export.csv", "legacy_documents.xlsx"):
            p = Path(config.SAMPLE_DIR) / f
            if p.exists():
                st.download_button(f"Download {f}", p.read_bytes(), f, key=f"dl_{f}")
        st.caption("Equipment file: `;` delimiter, Windows-1256 Arabic text, renamed columns, blank/duplicate/invalid rows. Documents file: dd/mm/yyyy dates and one impossible date.")
    if up is None:
        st.info("Choose a file to begin.")
        return

    content = up.getvalue()
    try:
        safe = im.validate_upload(up.name, content)
    except im.ImportValidationError as exc:
        st.error(str(exc))
        return
    ext = Path(safe).suffix.lower()

    c1, c2, c3 = st.columns(3)
    sheet = enc = None
    try:
        if ext == ".csv":
            choice = c2.selectbox("Encoding", ["Auto-detect", "utf-8-sig", "cp1256", "cp1252", "latin-1"])
            enc = None if choice == "Auto-detect" else choice
        else:
            sheet = c2.selectbox("Worksheet", _sheets(content, ext))
        parsed = _parse(up.name, content, sheet, enc)
    except im.ImportValidationError as exc:
        st.error(str(exc))
        return
    ds_list = list(DATASET_LABELS)
    guess = suggest_dataset(list(parsed.df.columns))
    dataset = c1.selectbox("Target dataset", ds_list, index=ds_list.index(guess), format_func=DATASET_LABELS.get,
                           key=f"ds|{parsed.file_hash}", help="Preselected from the column names - change it if it is wrong.")

    df = parsed.df
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Rows", f"{len(df):,}"); m2.metric("Columns", len(df.columns))
    m3.metric("Encoding / delimiter", f"{parsed.encoding or 'xlsx'} {repr(parsed.delimiter) if parsed.delimiter else ''}")
    m4.metric("File SHA-256", parsed.file_hash[:10])
    for n in parsed.notes:
        st.warning(n)

    st.subheader("1. Preview")
    st.dataframe(df.head(20), width="stretch", hide_index=True)
    with st.expander("Column profile (types, empty values)"):
        st.dataframe(im.profile_columns(df), width="stretch", hide_index=True)

    st.subheader("2. Map columns")
    st.caption("Source columns are matched to standard fields automatically. Review and adjust. Unmapped columns are still kept in the stored source record.")
    targets = target_fields(dataset)
    suggestion = suggest_mapping(list(df.columns), dataset)
    options = [NO_MAP] + targets
    mapping: dict[str, str | None] = {}
    hdr = st.columns([2, 3, 3])
    hdr[0].markdown("**Source column**"); hdr[1].markdown("**Target field**"); hdr[2].markdown("**Sample values**")
    for col in df.columns:
        r = st.columns([2, 3, 3])
        r[0].write(col)
        default = options.index(suggestion[col]) if suggestion.get(col) in options else 0
        pick = r[1].selectbox(col, options, index=default, key=f"map|{parsed.file_hash}|{dataset}|{col}", label_visibility="collapsed")
        mapping[col] = None if pick == NO_MAP else pick
        r[2].caption(", ".join(df[col].astype(str).head(3).tolist())[:80])
    errors, warns = validate_mapping(mapping, dataset)
    for e in errors:
        st.error(e)
    for w in warns:
        st.info(w)

    st.subheader("3. Check (dry run)")
    key = (parsed.file_hash, dataset, sheet, enc, tuple(sorted((k, v or "") for k, v in mapping.items())))
    if st.button("Run dry-run check", disabled=bool(errors), type="primary"):
        with st.spinner("Checking rows..."):
            hier = None
            with session_scope(engine) as s:
                hier = im.load_hierarchy(s)
            st.session_state["plan"] = (key, im.build_plan(df, dataset, mapping, im.existing_tag_keys(engine, dataset), hier))
    stored = st.session_state.get("plan")
    if not stored or stored[0] != key:
        st.caption("Run the dry-run check to see what would be imported. (Changing the mapping resets the check.)")
        return
    plan: im.ImportPlan = stored[1]
    s = plan.stats
    k = st.columns(5)
    k[0].metric("Rows in file", s["total_rows"]); k[1].metric("Will be imported", s["accepted"]); k[2].metric("Rejected", s["rejected"])
    k[3].metric("Imported with warnings", s["accepted_with_warnings"]); k[4].metric("Missing TAGs", s["missing_tags"])
    k = st.columns(2)
    k[0].metric("Duplicate TAGs in file", s["duplicate_tags_in_file"]); k[1].metric("TAGs already in database", s["tags_already_in_database"])
    st.caption("Warnings do not block the import: the records are loaded as-is so the TAG validation engine can report them. "
               "Rejected rows cannot be stored in typed fields; they are kept in the source record and in the rejected-record report.")
    t1, t2, t3 = st.tabs([f"Rejected ({s['rejected']})", f"Warnings ({s['accepted_with_warnings']})", "Normalized preview"])
    with t1:
        rej = im.rejected_df_from_plan(plan)
        st.dataframe(rej, width="stretch", hide_index=True) if len(rej) else st.success("No rejected rows.")
    with t2:
        tbl = _plan_table(plan)
        w = tbl[tbl["warnings"] != ""] if len(tbl) else tbl
        st.dataframe(w, width="stretch", hide_index=True) if len(w) else st.success("No warnings.")
    with t3:
        st.dataframe(_plan_table(plan).head(100), width="stretch", hide_index=True)

    st.subheader("4. Import")
    by = st.text_input("Imported by", "data.steward")
    fict = st.checkbox("Mark these records as fictional / demo data", value=True,
                       help="Leave ticked for demonstration files. Untick only for genuine, authorised data.")
    dup_file = im.file_already_imported(engine, parsed.file_hash)
    ok_dup = True
    if dup_file:
        st.warning("This exact file has already been imported.")
        ok_dup = st.checkbox("Import it again anyway")
    confirm = st.checkbox(f"I confirm: import {s['accepted']} record(s) into {DATASET_LABELS[dataset]}")
    if st.button(f"Import {s['accepted']} record(s)", disabled=not (confirm and ok_dup and s["accepted"] > 0)):
        try:
            res = im.run_import(engine, plan, file_name=parsed.file_name, content=content, encoding=parsed.encoding or parsed.sheet,
                                imported_by=by or "data.steward", is_fictional=fict)
        except im.ImportFailed as exc:
            st.error(str(exc))
            return
        st.cache_data.clear()
        st.session_state["last_import"] = res
        st.session_state.pop("plan", None)
        st.rerun()


def history() -> None:
    df = im.list_batches(engine)
    if df.empty:
        st.info("No imports yet.")
        return
    st.dataframe(df, width="stretch", hide_index=True)
    sel = st.selectbox("Inspect batch", df["batch_code"].tolist())
    row = df[df["batch_code"] == sel].iloc[0]
    if row["status"] == "Failed":
        st.error(f"Failed import (rolled back). Reason: {row['notes']}")
    c = st.columns(3)
    c[0].metric("Rows", int(row["row_count"])); c[1].metric("Imported", int(row["accepted_count"])); c[2].metric("Rejected", int(row["rejected_count"]))
    if int(row["rejected_count"]):
        rep = im.rejected_df_from_batch(engine, int(row["id"]))
        st.dataframe(rep, width="stretch", hide_index=True)
        st.download_button("Download rejected-record report (Excel)", im.rejected_report_xlsx(rep), f"{sel}_rejected.xlsx",
                           "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key=f"x_{sel}")


tab_new, tab_hist = st.tabs(["New import", "Import history"])
with tab_new:
    new_import()
with tab_hist:
    history()
