"""Authentication and role-based access (optional; enable with TWINREADY_AUTH=1).

* Passwords are never stored or logged: salted PBKDF2-HMAC-SHA256 (``pbkdf2_sha256$iterations$salt$hash``), compared in constant time.
* Account lockout after ``MAX_FAILED_LOGINS`` wrong passwords for ``LOCKOUT_MINUTES``; unknown users cost the same time as known ones and get the same message.
* Every login, failure, lockout, user and role change is written to the audit log (never the password).
* Roles and permissions are defined in ``config.PERMISSIONS``. The first Administrator password comes from ``TWINREADY_ADMIN_PASSWORD`` (never a built-in default).
* Enforcement is in the user interface layer (``require`` / ``can``); the data modules themselves do not check roles. Put the app behind HTTPS.
This is application-level access control for a demonstration platform, not single sign-on.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import re
import secrets
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

import config
from database import models as m
from services.audit_service import log_action

log = logging.getLogger(__name__)
USERNAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{1,58}[A-Za-z0-9]$")
_DUMMY = None


class AuthError(ValueError):
    """A user-correctable problem (bad input, weak password, last administrator ...)."""


class AuthConfigError(RuntimeError):
    """Authentication is switched on but not configured safely (for example no administrator password)."""


# ------------------------------------------------------------------ passwords
def hash_password(password: str, iterations: int | None = None) -> str:
    it = iterations or config.PBKDF2_ITERATIONS
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, it)
    return f"pbkdf2_sha256${it}${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"


def verify_password(password: str, stored: str | None) -> bool:
    global _DUMMY
    if not stored:
        _DUMMY = _DUMMY or hash_password("dummy-password-for-timing")      # same work for unknown / password-less accounts
        verify_password(password, _DUMMY)
        return False
    try:
        algo, it, salt, digest = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), base64.b64decode(salt), int(it))
        return hmac.compare_digest(dk, base64.b64decode(digest))
    except (ValueError, TypeError):
        return False


def validate_password(password: str, username: str = "") -> None:
    if not isinstance(password, str) or len(password) < config.MIN_PASSWORD_LEN:
        raise AuthError(f"The password must be at least {config.MIN_PASSWORD_LEN} characters.")
    if len(password) > 200:
        raise AuthError("The password must be at most 200 characters.")
    if username and username.lower() in password.lower():
        raise AuthError("The password must not contain the user name.")
    if len(set(password)) < 5:
        raise AuthError("The password is too repetitive; use more different characters.")


# ------------------------------------------------------------------ login
def _now():
    return m.utcnow()


@dataclass
class LoginResult:
    user: m.User | None
    error: str | None = None


def authenticate(session: Session, username: str, password: str) -> LoginResult:
    """Check a login. Failures are counted, locked out and audited (a result is returned, not an exception, so the audit entry is committed);
    the message never reveals whether the user name or the password was wrong."""
    uname = (username or "").strip()
    user = session.scalar(select(m.User).where(func.lower(m.User.username) == uname.lower())) if uname else None
    now = _now()
    if user is not None and user.locked_until and user.locked_until > now:
        verify_password(password, None)
        log_action(session, "login_blocked", "user", user.username, {"reason": "locked"}, username=user.username)
        return LoginResult(None, f"Too many failed attempts. Try again in {max(1, int((user.locked_until - now).total_seconds() // 60) + 1)} minute(s).")
    ok = verify_password(password, user.password_hash if user else None) and user is not None and user.is_active
    if ok:
        user.failed_logins, user.locked_until, user.last_login = 0, None, now
        log_action(session, "login_success", "user", user.username, {}, username=user.username)
        return LoginResult(user)
    if user is not None:
        user.failed_logins = (user.failed_logins or 0) + 1
        if user.failed_logins >= config.MAX_FAILED_LOGINS:
            user.locked_until, user.failed_logins = now + timedelta(minutes=config.LOCKOUT_MINUTES), 0
            log_action(session, "login_locked", "user", user.username, {"minutes": config.LOCKOUT_MINUTES}, username=user.username)
    log_action(session, "login_failed", "user", (uname or "?")[:60], {"known_user": user is not None}, username=(uname or "unknown")[:60])
    return LoginResult(None, "Invalid user name or password." if not (user and user.locked_until and user.locked_until > now) else f"Too many failed attempts. Try again in {config.LOCKOUT_MINUTES} minute(s).")


# ------------------------------------------------------------------ user administration
def _admins(session: Session) -> int:
    return session.scalar(select(func.count()).select_from(m.User).where(m.User.role == "Administrator", m.User.is_active.is_(True), m.User.password_hash.is_not(None))) or 0


def create_user(session: Session, username: str, full_name: str, role: str, password: str, by: str) -> m.User:
    username = (username or "").strip()
    if not USERNAME_RE.match(username):
        raise AuthError("User name: 3-60 characters, letters, digits, '.', '_' or '-' (not at the ends).")
    if role not in config.ROLES:
        raise AuthError(f"Role must be one of {config.ROLES}.")
    if session.scalar(select(m.User).where(func.lower(m.User.username) == username.lower())):
        raise AuthError(f"User '{username}' already exists.")
    validate_password(password, username)
    u = m.User(username=username, full_name=(full_name or "").strip() or None, role=role, is_active=True, password_hash=hash_password(password))
    session.add(u)
    log_action(session, "user_created", "user", username, {"role": role}, username=by)
    return u


def _get(session: Session, username: str) -> m.User:
    u = session.scalar(select(m.User).where(m.User.username == username))
    if u is None:
        raise AuthError(f"User '{username}' not found.")
    return u


def set_password(session: Session, username: str, new_password: str, by: str, old_password: str | None = None) -> None:
    """Change a password. A user changing their own password must supply the old one; an administrator resetting another user's must not."""
    u = _get(session, username)
    if old_password is not None and not verify_password(old_password, u.password_hash):
        raise AuthError("The current password is not correct.")
    validate_password(new_password, username)
    u.password_hash, u.failed_logins, u.locked_until = hash_password(new_password), 0, None
    log_action(session, "password_changed" if by == username else "password_reset", "user", username, {}, username=by)


def set_role(session: Session, username: str, role: str, by: str) -> None:
    if role not in config.ROLES:
        raise AuthError(f"Role must be one of {config.ROLES}.")
    u = _get(session, username)
    if u.role == "Administrator" and role != "Administrator" and u.is_active and u.password_hash and _admins(session) <= 1:
        raise AuthError("This is the last active administrator; another administrator must exist first.")
    old, u.role = u.role, role
    log_action(session, "user_role_changed", "user", username, {"old": old, "new": role}, username=by)


def set_active(session: Session, username: str, active: bool, by: str) -> None:
    u = _get(session, username)
    if not active and u.role == "Administrator" and u.is_active and u.password_hash and _admins(session) <= 1:
        raise AuthError("This is the last active administrator and cannot be deactivated.")
    u.is_active = active
    log_action(session, "user_activated" if active else "user_deactivated", "user", username, {}, username=by)


def ensure_admin_password(session: Session) -> None:
    """When authentication is on, make sure an administrator can log in. The password comes from TWINREADY_ADMIN_PASSWORD (only used while no
    administrator has a password; it never overwrites an existing one). Without it the app refuses to start rather than run unprotected."""
    if _admins(session) > 0:
        return
    pw = os.environ.get("TWINREADY_ADMIN_PASSWORD", "")
    if not pw:
        raise AuthConfigError("Authentication is on (TWINREADY_AUTH=1) but no administrator can log in. Set TWINREADY_ADMIN_PASSWORD (at least "
                              f"{config.MIN_PASSWORD_LEN} characters) and restart.")
    try:
        validate_password(pw, "admin")
    except AuthError as exc:
        raise AuthConfigError(f"TWINREADY_ADMIN_PASSWORD is not acceptable: {exc}") from exc
    u = session.scalar(select(m.User).where(m.User.username == "admin")) or m.User(username="admin", full_name="Administrator", role="Administrator")
    u.role, u.is_active, u.password_hash = "Administrator", True, hash_password(pw)
    session.add(u)
    log_action(session, "admin_password_initialised", "user", "admin", {"source": "environment"}, username="system")


# ------------------------------------------------------------------ permissions
def can(role: str | None, permission: str) -> bool:
    if permission not in config.PERMISSIONS:
        raise KeyError(f"Unknown permission '{permission}'")
    return role == "Administrator" or role in config.PERMISSIONS[permission]


def role_table() -> list[dict]:
    return [{"permission": p, **{r: ("yes" if can(r, p) else "") for r in config.ROLES}} for p in config.PERMISSIONS]
