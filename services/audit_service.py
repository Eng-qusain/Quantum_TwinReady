"""Append-only audit logging."""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from database.models import AuditLog


def log_action(session: Session, action: str, entity_type: str | None = None,
               entity_id: str | int | None = None, details: dict[str, Any] | None = None,
               username: str = "system") -> AuditLog:
    entry = AuditLog(username=username, action=action, entity_type=entity_type,
                     entity_id=None if entity_id is None else str(entity_id), details=details or {})
    session.add(entry)
    return entry
