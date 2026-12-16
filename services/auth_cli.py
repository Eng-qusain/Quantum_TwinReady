"""Command-line account tools for administrators (for example when the only administrator has forgotten their password).

    python -m services.auth_cli list                    # users, roles, state (no password data)
    python -m services.auth_cli set-password USERNAME   # asks for the new password twice; also clears a lockout
    python -m services.auth_cli unlock USERNAME
    python -m services.auth_cli add-admin USERNAME      # create (or promote and re-activate) an administrator

It uses the same database and settings as the app (TWINREADY_DATABASE_URL, .env). Run it on the machine that hosts the app; every action is written to the audit log
as user "cli". Passwords are typed at a hidden prompt, never on the command line.
"""
from __future__ import annotations

import getpass
import sys
from typing import Callable

from sqlalchemy import select

import config  # noqa: F401  (loads the optional .env file before the database is opened)
from database import models as m
from database.connection import get_engine, session_scope
from services import auth
from services.audit_service import log_action


def _ask_password(ask: Callable[[str], str]) -> str:
    a, b = ask("New password: "), ask("Repeat the new password: ")
    if a != b:
        raise auth.AuthError("The two passwords do not match.")
    return a


def main(argv: list[str] | None = None, ask: Callable[[str], str] = getpass.getpass, out=print) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] not in ("list", "set-password", "unlock", "add-admin") or (args[0] != "list" and len(args) != 2) or (args[0] == "list" and len(args) != 1):
        out(__doc__)
        return 2
    cmd = args[0]
    try:
        with session_scope(get_engine()) as s:
            if cmd == "list":
                out(f"{'user':24s} {'role':14s} {'active':7s} {'can log in':10s} {'locked':6s}")
                for u in s.scalars(select(m.User).order_by(m.User.username)):
                    locked = bool(u.locked_until and u.locked_until > m.utcnow())
                    out(f"{u.username:24s} {u.role:14s} {str(u.is_active):7s} {str(bool(u.password_hash) and u.is_active):10s} {str(locked):6s}")
            elif cmd == "set-password":
                auth.set_password(s, args[1], _ask_password(ask), by="cli")
                out(f"Password changed for {args[1]} (any lockout was cleared).")
            elif cmd == "unlock":
                u = s.scalar(select(m.User).where(m.User.username == args[1]))
                if u is None:
                    raise auth.AuthError(f"User '{args[1]}' not found.")
                u.failed_logins, u.locked_until = 0, None
                log_action(s, "user_unlocked", "user", u.username, {}, username="cli")
                out(f"{u.username} unlocked.")
            else:
                u = s.scalar(select(m.User).where(m.User.username == args[1]))
                pw = _ask_password(ask)
                if u is None:
                    auth.create_user(s, args[1], args[1], "Administrator", pw, by="cli")
                else:
                    auth.set_role(s, u.username, "Administrator", by="cli")
                    auth.set_active(s, u.username, True, by="cli")
                    auth.set_password(s, u.username, pw, by="cli")
                out(f"{args[1]} is an active administrator.")
    except auth.AuthError as exc:
        out(f"Error: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
