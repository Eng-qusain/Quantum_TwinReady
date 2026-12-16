import streamlit as st

from services.ui_helpers import banner, page_header, render_register

page_header("Engineering Documents", "Document register and the reference data extracted from documents (used by Data Reconciliation).")
banner()
t1, t2 = st.tabs(["Document register", "Document extracts (reference data)"])
with t1:
    render_register("documents", "Engineering Documents", "", ("document_type", "discipline", "document_status"), header=False)
with t2:
    st.caption("Values read from datasheets, line lists and P&ID tag lists. Reconciliation compares them with the registers; they are never merged automatically.")
    render_register("document_extracts", "Document extracts", "", ("source_type", "item_class", "item_type"), header=False)
