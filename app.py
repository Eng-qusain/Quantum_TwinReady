"""Quantum TwinReady - Streamlit entry point.  Run:  streamlit run app.py"""
import streamlit as st

import config

st.set_page_config(page_title=config.APP_NAME, page_icon="🛢️", layout="wide")
config.setup_logging()


from services import env_check  # noqa: E402

_env_problems = env_check.check_environment()
if _env_problems:                       # a typo in a TWINREADY_* setting gives a clear message instead of a traceback
    st.error("The environment settings need fixing before the application can start:\n\n" + "\n".join(f"- {p}" for p in _env_problems))
    st.stop()


@st.cache_resource(show_spinner=False)
def _boot() -> bool:
    from services.bootstrap import bootstrap
    bootstrap()
    return True


# Deliberately renders nothing: an element that exists on the first run but not on later ones (e.g. a spinner) makes
# Streamlit 1.50 rebuild the page's tab containers once, so the active tab jumps back to the first tab.
_boot()

from services import auth_ui  # noqa: E402

auth_ui.gate()          # login form (only when TWINREADY_AUTH is on); nothing below renders until a user is signed in

# NOTE: the page scripts live in views/, deliberately NOT pages/. Streamlit auto-detects a pages/ folder and would run
# those files on their own for deep links (e.g. /equipment), bypassing this entry point, the DB bootstrap and the navigation.
nav = st.navigation({
    "Overview": [st.Page("views/dashboard.py", title="Executive Dashboard", icon="📊", default=True)],
    "Registers": [
        st.Page("views/assets.py", title="Asset Register", icon="🗂️"),
        st.Page("views/wells.py", title="Wells", icon="🛢️"),
        st.Page("views/pipelines.py", title="Pipelines and Flowlines", icon="🧵"),
        st.Page("views/equipment.py", title="Mechanical Equipment", icon="⚙️"),
        st.Page("views/valves.py", title="Valves", icon="🚰"),
        st.Page("views/instruments.py", title="Instrumentation", icon="🎚️"),
        st.Page("views/documents.py", title="Engineering Documents", icon="📄"),
    ],
    "Data Quality": [
        st.Page("views/imports.py", title="Data Import", icon="📥"),
        st.Page("views/validation.py", title="TAG Validation", icon="✅"),
        st.Page("views/reconciliation.py", title="Data Reconciliation", icon="🔁"),
        st.Page("views/twin_readiness.py", title="Digital Twin Readiness", icon="🧬"),
    ],
    "Management": [
        st.Page("views/issues.py", title="Issue Management", icon="🎫"),
        st.Page("views/reports.py", title="Reports", icon="📑"),
        st.Page("views/settings.py", title="Configuration", icon="🔧"),
    ],
}, expanded=True)
st.sidebar.markdown(f"**{config.APP_NAME}**  \n`v{config.APP_VERSION}`")
st.sidebar.caption("Fictional sample data only. Independent portfolio project - not an official Waha Oil Company application.")
nav.run()
