"""Shared Streamlit helpers: data loading, register rendering, placeholders."""
from __future__ import annotations

import pandas as pd
import streamlit as st

import inspect
import io

import config
from database.connection import get_engine, session_scope
from database.models import DOMAIN_TABLES
from modules import quality_engine as qe
from modules import digital_twin as dt
from modules import reconciliation as rc
from modules.validation_config import ValidationConfig
from services.settings_service import get_kpi_weights

CSS = """
<style>
.block-container {padding-top: 1.4rem;}
h1 {color:#0B3C6E; border-bottom: 3px solid #0B5394; padding-bottom:.3rem;}
div[data-testid="stMetric"] {background:#EEF3F8; border-left:4px solid #0B5394; padding:.6rem .8rem; border-radius:4px;}
.fictional-banner {background:#FFF4E5; border:1px solid #F0B429; padding:.4rem .8rem; border-radius:4px; font-size:.85rem;}
</style>
"""


def apply_theme() -> None:
    st.markdown(CSS, unsafe_allow_html=True)


def banner() -> None:
    st.markdown(f"<div class='fictional-banner'>⚠️ {config.DISCLAIMER}</div>", unsafe_allow_html=True)


@st.cache_data(ttl=30, show_spinner=False)
def load_table(table: str) -> pd.DataFrame:
    if table not in DOMAIN_TABLES + ["document_extracts"]:  # whitelist - table name is interpolated into SQL
        raise ValueError(f"Unknown table: {table}")
    sql = (f"SELECT t.*, f.name AS field, fa.name AS facility, a.name AS area FROM {table} t "
           "LEFT JOIN fields f ON f.id = t.field_id LEFT JOIN facilities fa ON fa.id = t.facility_id "
           "LEFT JOIN areas a ON a.id = t.area_id")
    with get_engine().connect() as conn:
        df = pd.read_sql(sql, conn)
    return df.drop(columns=["field_id", "facility_id", "area_id", "source_record_id", "created_at", "updated_at"], errors="ignore")


@st.cache_data(ttl=30, show_spinner=False)
def load_sql(sql: str) -> pd.DataFrame:
    with get_engine().connect() as conn:
        return pd.read_sql(sql, conn)


def page_header(title: str, caption: str = "") -> None:
    apply_theme()
    st.title(title)
    if caption:
        st.caption(caption)


def render_register(table: str, title: str, intro: str, filter_cols: tuple[str, ...] = (), header: bool = True) -> None:
    if header:
        page_header(title, intro)
        banner()
    df = load_table(table)
    cols = st.columns([2, 1, 1])
    query = cols[0].text_input("Search all columns", key=f"q_{table}", placeholder="TAG, name, reference...")
    flt = ["field", "facility", *filter_cols]
    selected: dict[str, list] = {}
    fcols = st.columns(min(len(flt), 4))
    for i, c in enumerate(flt):
        if c in df.columns:
            opts = sorted(df[c].dropna().astype(str).unique())
            selected[c] = fcols[i % len(fcols)].multiselect(c.replace("_", " ").title(), opts, key=f"f_{table}_{c}")
    view = df
    for c, vals in selected.items():
        if vals:
            view = view[view[c].astype(str).isin(vals)]
    if query:
        mask = view.astype(str).apply(lambda s: s.str.contains(query, case=False, na=False, regex=False)).any(axis=1)
        view = view[mask]
    m1, m2, m3 = st.columns(3)
    m1.metric("Records shown", len(view)); m2.metric("Total records", len(df))
    m3.metric("Records with blank values", int(view.isna().any(axis=1).sum()))
    st.dataframe(view, width="stretch", hide_index=True, height=420)
    st.download_button("Download filtered CSV", view.to_csv(index=False).encode("utf-8"), f"{table}_filtered.csv", "text/csv")
    with st.expander("Record details"):
        if len(view):
            rid = st.selectbox("Record ID", view["id"].tolist(), key=f"rid_{table}")
            rec = view[view["id"] == rid].iloc[0]
            st.table(rec.astype(str).rename("value").to_frame())
    st.caption("Phase 1: read-only register. Inline editing with audit trail arrives with the validation/issue phases.")


def phase_placeholder(title: str, phase: int, summary: str, features: list[str]) -> None:
    page_header(title, summary)
    banner()
    st.info(f"This module is scheduled for **Phase {phase}** of the development plan and is not implemented yet.")
    st.subheader("Planned capabilities")
    for f in features:
        st.markdown(f"- {f}")


@st.cache_data(ttl=60, show_spinner=False)
def get_engine_result() -> qe.EngineResult:
    """Live validation of the current data with the stored rule configuration (read-only)."""
    engine = get_engine()
    frames = qe.load_frames(engine)
    with session_scope(engine) as s:
        cfg = ValidationConfig.from_session(s)
    return qe.run_engine(frames, cfg)


@st.cache_data(ttl=60, show_spinner=False)
def get_weights() -> dict[str, float]:
    with session_scope(get_engine()) as s:
        return get_kpi_weights(s)


def df_to_xlsx(df: pd.DataFrame, sheet: str = "Data") -> bytes:
    """Excel export: header styling, frozen header row, auto-filter; strings never evaluated as formulas."""
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="xlsxwriter", engine_kwargs={"options": {"strings_to_formulas": False, "strings_to_urls": False}}) as xw:
        out = df.copy()
        for c in out.columns:
            if str(out[c].dtype).startswith("datetime"):
                out[c] = out[c].dt.strftime("%Y-%m-%d %H:%M:%S")
        out = out.astype(object).where(out.notna(), "")
        out.to_excel(xw, sheet_name=sheet[:31], index=False)
        ws, wb = xw.sheets[sheet[:31]], xw.book
        hdr = wb.add_format({"bold": True, "bg_color": "#0B5394", "font_color": "#FFFFFF", "border": 1})
        for j, c in enumerate(out.columns):
            ws.write(0, j, str(c), hdr)
            width = min(max(len(str(c)) + 2, int(out[c].astype(str).str.len().quantile(0.9)) + 2 if len(out) else 12), 60)
            ws.set_column(j, j, width)
        ws.freeze_panes(1, 0)
        if len(out):
            ws.autofilter(0, 0, len(out), len(out.columns) - 1)
    return buf.getvalue()


@st.cache_data(ttl=60, show_spinner=False)
def get_recon_result() -> rc.ReconResult:
    """All reconciliation comparisons on the current data (read-only; reviews are overlaid separately so they show immediately)."""
    return rc.reconcile(qe.load_frames(get_engine()))


_PLOTLY_WIDTH = {"width": "stretch"} if "width" in inspect.signature(st.plotly_chart).parameters else {"use_container_width": True}


def show_chart(fig, container=st) -> None:
    """Full-width Plotly chart that works on older Streamlit (use_container_width) and newer (width='stretch') releases without a deprecation warning."""
    container.plotly_chart(fig, **_PLOTLY_WIDTH)


@st.cache_data(ttl=60, show_spinner=False)
def get_twin_result() -> dt.TwinResult:
    """Live Digital Twin readiness assessment of the current data with the stored settings (read-only)."""
    engine = get_engine()
    frames = qe.load_frames(engine)
    with session_scope(engine) as s:
        settings = dt.TwinSettings.from_session(s)
    return dt.assess(frames, settings)
