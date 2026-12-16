"""Persisted application settings (e.g. KPI weights) with audit logging."""
from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

import config
from database.models import AppSetting
from services.audit_service import log_action


def get_setting(session: Session, key: str, default: Any = None) -> Any:
    row = session.scalar(select(AppSetting).where(AppSetting.key == key))
    return default if row is None or row.value is None else row.value


def set_setting(session: Session, key: str, value: Any, user: str = "system") -> None:
    row = session.scalar(select(AppSetting).where(AppSetting.key == key))
    old = None if row is None else row.value
    if row is None:
        session.add(AppSetting(key=key, value=value, updated_by=user))
    else:
        row.value, row.updated_by = value, user
    log_action(session, "setting_changed", "app_setting", key, {"old": old, "new": value}, username=user)


def get_kpi_weights(session: Session) -> dict[str, float]:
    saved = get_setting(session, "kpi_weights", None) or {}
    return {k: float(saved.get(k, v)) for k, v in config.DEFAULT_KPI_WEIGHTS.items()}
