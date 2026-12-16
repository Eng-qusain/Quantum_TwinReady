"""Streamlit side of access control: the login gate, the current user, permission checks and the 'acting as' identity.

With TWINREADY_AUTH off (the default for the local demo) everybody is the local Administrator and the identity boxes stay free text, as before.
With it on, nothing renders until a user has logged in, pages call ``require``, and every 'by' name in the audit trail is the logged-in user.
"""
from __future__ import annotations

import streamlit as st

import config
from database.connection import get_engine, session_scope
from services import auth

SESSION_KEY = "auth_user"
LOCAL = {"username": "local.user", "full_name": "Local user (authentication off)", "role": "Administrator"}


def enabled() -> bool:
    return config.auth_enabled()


def current_user() -> dict | None:
    return LOCAL if not enabled() else st.session_state.get(SESSION_KEY)


def username() -> str | None:
    u = current_user()
    return u["username"] if u else None


def can(permission: str) -> bool:
    u = current_user()
    return bool(u) and auth.can(u["role"], permission)


def require(permission: str, what: str = "this page") -> None:
    """Stop the page with a clear message unless the current user holds ``permission``."""
    if can(permission):
        return
    u = current_user()
    holders = ", ".join(config.PERMISSIONS[permission]) if permission != "view" else "any signed-in user"
    st.error(f"Your role ({u['role'] if u else 'not signed in'}) does not allow access to {what}. Required: {permission} ({holders}).")
    st.stop()


def actor(label: str, key: str, default: str = "data.steward", container=None, **kw) -> str:
    """The name recorded in the audit trail. Free text when authentication is off; the logged-in user (not editable) when it is on."""
    box = container or st
    if not enabled():
        return box.text_input(label, default, key=key, **kw)
    box.text_input(label, value=username() or "", key=f"{key}__fixed", disabled=True, help="Taken from your login; it cannot be typed.", **kw)
    return username() or ""


def gate() -> None:
    """Called once from app.py: show the login form and stop until a user is signed in (no-op when authentication is off)."""
    if not enabled():
        return
    engine = get_engine()
    if "auth_checked" not in st.session_state:
        try:
            with session_scope(engine) as s:
                auth.ensure_admin_password(s)
        except auth.AuthConfigError as exc:
            st.error(str(exc))
            st.stop()
        st.session_state["auth_checked"] = True
    if st.session_state.get(SESSION_KEY):
        _sidebar_account()
        return
    # While signed out the navigation is replaced by one hidden "Sign in" page, so a menu left over from a previous session never shows.
    st.navigation([st.Page(_login_page, title="Sign in", url_path="sign-in", default=True)], position="hidden").run()
    st.stop()


def _login_page() -> None:
    engine = get_engine()
    st.title(f"{config.APP_NAME}")
    st.caption("Sign in to continue. Fictional demonstration data - independent portfolio project, not an official Waha Oil Company application.")
    with st.form("login"):
        u = st.text_input("User name")
        p = st.text_input("Password", type="password")
        go = st.form_submit_button("Sign in", type="primary")
    if go:
        with session_scope(engine) as s:
            res = auth.authenticate(s, u, p)
            if res.user is not None:
                st.session_state[SESSION_KEY] = {"username": res.user.username, "full_name": res.user.full_name, "role": res.user.role}
        if res.user is None:
            st.error(res.error)
        else:
            st.rerun()


def _sidebar_account() -> None:
    u = st.session_state[SESSION_KEY]
    with st.sidebar:
        st.markdown(f"Signed in as **{u['username']}**  \n{u['role']}")
        with st.expander("Account"):
            with st.form("pw_change", clear_on_submit=True):
                old = st.text_input("Current password", type="password")
                new = st.text_input("New password", type="password")
                if st.form_submit_button("Change password"):
                    try:
                        with session_scope(get_engine()) as s:
                            auth.set_password(s, u["username"], new, by=u["username"], old_password=old)
                        st.success("Password changed.")
                    except auth.AuthError as exc:
                        st.error(str(exc))
        if st.button("Sign out"):
            with session_scope(get_engine()) as s:
                auth.log_action(s, "logout", "user", u["username"], {}, username=u["username"])
            for k in (SESSION_KEY, "auth_checked"):
                st.session_state.pop(k, None)
            st.rerun()
