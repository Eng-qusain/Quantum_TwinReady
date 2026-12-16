"""Validated, audit-logged changes to validation configuration (rules, TAG pattern, prefixes, mandatory fields, KPI weights)."""
from __future__ import annotations

import re

import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

import config
from database.models import ValidationRule
from modules.column_mapper import DATASET_MODELS, target_fields
from services import scoring
from services.audit_service import log_action
from services.settings_service import set_setting


def _rule(session: Session, code: str) -> ValidationRule:
    r = session.scalar(select(ValidationRule).where(ValidationRule.rule_code == code))
    if r is None:
        raise ValueError(f"Unknown rule {code}")
    return r


def set_rule_flags(session: Session, code: str, enabled: bool | None = None, severity: str | None = None, user: str = "admin") -> None:
    r = _rule(session, code)
    old = {"enabled": r.enabled, "severity": r.severity}
    if severity is not None:
        if severity not in config.SEVERITIES:
            raise ValueError(f"Severity must be one of {config.SEVERITIES}")
        r.severity = severity
    if enabled is not None:
        r.enabled = bool(enabled)
    if old != {"enabled": r.enabled, "severity": r.severity}:
        log_action(session, "rule_changed", "validation_rule", code, {"old": old, "new": {"enabled": r.enabled, "severity": r.severity}}, username=user)


def set_tag_pattern(session: Session, pattern: str, user: str = "admin") -> None:
    pattern = (pattern or "").strip()
    if not pattern:
        raise ValueError("The TAG pattern must not be empty")
    try:
        re.compile(pattern)
    except re.error as exc:
        raise ValueError(f"Invalid regular expression: {exc}") from exc
    r = _rule(session, "TAG-005")
    old = (r.params or {}).get("pattern")
    r.params = {**(r.params or {}), "pattern": pattern}
    log_action(session, "tag_pattern_changed", "validation_rule", "TAG-005", {"old": old, "new": pattern}, username=user)


def set_prefixes(session: Session, prefixes: dict[str, str], user: str = "admin") -> None:
    clean: dict[str, str] = {}
    for k, v in prefixes.items():
        k = str(k).strip().upper()
        if not re.fullmatch(r"[A-Z]{1,5}", k):
            raise ValueError(f"Prefix '{k}' must be 1-5 letters A-Z")
        if k in clean:
            raise ValueError(f"Prefix '{k}' is listed twice")
        clean[k] = str(v or "").strip()
    if not clean:
        raise ValueError("At least one TAG prefix is required")
    r = _rule(session, "TAG-006")
    old = sorted((r.params or {}).get("prefixes", {}))
    r.params = {**(r.params or {}), "prefixes": clean}
    log_action(session, "tag_prefixes_changed", "validation_rule", "TAG-006", {"old": old, "new": sorted(clean)}, username=user)


def set_mandatory(session: Session, dataset: str, fields: list[str], user: str = "admin") -> None:
    if dataset not in DATASET_MODELS:
        raise ValueError(f"Unknown dataset {dataset}")
    allowed = set(target_fields(dataset))
    bad = [f for f in fields if f not in allowed]
    if bad:
        raise ValueError(f"Unknown field(s) for {dataset}: {', '.join(bad)}")
    r = _rule(session, "ATT-004")
    params = dict(r.params or {})
    mandatory = dict(params.get("mandatory") or config.MANDATORY_FIELDS)
    old = mandatory.get(dataset, [])
    mandatory[dataset] = list(dict.fromkeys(fields))
    r.params = {**params, "mandatory": mandatory}
    log_action(session, "mandatory_fields_changed", "validation_rule", "ATT-004", {"dataset": dataset, "old": old, "new": mandatory[dataset]}, username=user)


def save_kpi_weights(session: Session, weights: dict[str, float], user: str = "admin") -> dict[str, float]:
    clean = scoring.validate_weights(weights)
    set_setting(session, "kpi_weights", clean, user)
    return clean


def apply_rule_edits(session: Session, original: pd.DataFrame, edited: pd.DataFrame, user: str = "admin") -> int:
    """Apply changes between the rules table as shown and as edited (matched by rule_code). Returns the number of rules changed."""
    before = original.set_index("rule_code")[["enabled", "severity"]]
    changed = 0
    for row in edited.itertuples(index=False):
        if row.rule_code not in before.index:
            continue
        old = before.loc[row.rule_code]
        if bool(old["enabled"]) != bool(row.enabled) or old["severity"] != row.severity:
            set_rule_flags(session, row.rule_code, enabled=bool(row.enabled), severity=row.severity, user=user)
            changed += 1
    return changed


def apply_prefix_edits(session: Session, frame: pd.DataFrame, user: str = "admin") -> int:
    """Save the prefix table (columns prefix, meaning). Blank rows added by the editor are ignored."""
    prefixes: dict[str, str] = {}
    pairs = []
    for r in frame.itertuples(index=False):
        if r.prefix is None or (isinstance(r.prefix, float) and r.prefix != r.prefix) or not str(r.prefix).strip():
            continue
        pairs.append((r.prefix, r.meaning))
    keys = [str(k).strip().upper() for k, _ in pairs]
    dup = {k for k in keys if keys.count(k) > 1}
    if dup:
        raise ValueError(f"Prefix '{sorted(dup)[0]}' is listed twice")
    for (k, v), key in zip(pairs, keys):
        prefixes[key] = "" if v is None or (isinstance(v, float) and v != v) else str(v)
    set_prefixes(session, prefixes, user)
    return len(prefixes)
