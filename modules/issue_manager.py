"""Auditable data-quality issue management.

* Issues come from validation findings, reconciliation exceptions, Digital Twin readiness findings, or are raised manually.
* Status workflow is enforced (``config.ISSUE_TRANSITIONS``) with required fields per step:
    Assigned / In Progress    -> responsible party
    Pending Verification      -> proposed correction
    Closed                    -> approved correction + evidence + reviewed by (a different person than the responsible party)
    Rejected / re-open        -> a comment explaining why
* Every change writes an ``issue_history`` row (who, when, what, old -> new). Issues and history are never deleted
  (a session guard in ``database.models`` raises if anything tries); a closed issue can only be re-opened, with a comment.
"""
from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import Any

import pandas as pd
from sqlalchemy import Engine, func, select, text
from sqlalchemy.orm import Session

import config
from database import models as m
from modules.import_manager import load_hierarchy
from services.audit_service import log_action

log = logging.getLogger(__name__)

EDITABLE = ["related_tag", "discipline", "category", "description", "severity", "priority", "responsible_party", "target_date", "proposed_correction",
            "approved_correction", "evidence", "reviewed_by"]
OPEN_STATUSES = [s for s in config.ISSUE_STATUSES if s not in config.CLOSED_STATUSES]


# ------------------------------------------------------------------ helpers
def priority_for(severity: str) -> str:
    return config.PRIORITY_BY_SEVERITY.get(severity, "P3")


def target_for(priority: str, identified: date | None = None) -> date:
    return (identified or date.today()) + timedelta(days=config.SLA_DAYS.get(priority, 30))


def next_issue_code(session: Session) -> str:
    return f"DQI-{(session.scalar(select(func.max(m.DataQualityIssue.id))) or 0) + 1:04d}"


def _clean(v: Any) -> Any:
    if isinstance(v, str):
        v = v.strip()
        return v or None
    if isinstance(v, float) and v != v:
        return None
    return v


def _get(session: Session, issue_id: int) -> m.DataQualityIssue:
    issue = session.get(m.DataQualityIssue, issue_id)
    if issue is None:
        raise ValueError(f"Issue {issue_id} does not exist")
    return issue


def _hist(session: Session, issue_id: int, user: str, action: str, old_status=None, new_status=None, old_value=None, new_value=None, comment=None) -> None:
    session.add(m.IssueHistory(issue_id=issue_id, changed_by=user, action=action, old_status=old_status, new_status=new_status,
                               old_value=None if old_value is None else str(old_value), new_value=None if new_value is None else str(new_value), comment=comment))


def _validate_field(name: str, value: Any) -> Any:
    value = _clean(value)
    if name == "severity" and value not in config.SEVERITIES:
        raise ValueError(f"Severity must be one of: {', '.join(config.SEVERITIES)}")
    if name == "priority" and value not in config.PRIORITIES:
        raise ValueError(f"Priority must be one of: {', '.join(config.PRIORITIES)}")
    if name in ("description", "category") and not value:
        raise ValueError(f"{name.capitalize()} must not be empty")
    if name == "target_date" and value is not None and not isinstance(value, date):
        raise ValueError("Target date must be a date")
    return value


def _apply(session: Session, issue: m.DataQualityIssue, changes: dict, user: str) -> list[str]:
    changed = []
    for name, raw in changes.items():
        if name not in EDITABLE:
            raise ValueError(f"'{name}' cannot be edited")
        new = _validate_field(name, raw)
        old = getattr(issue, name)
        if old != new:
            setattr(issue, name, new)
            _hist(session, issue.id, user, f"update:{name}", old_value=old, new_value=new)
            changed.append(name)
    if changed:
        issue.updated_at = m.utcnow()
    return changed


# ------------------------------------------------------------------ create
def create_issue(session: Session, *, category: str, description: str, severity: str, created_by: str = "system", related_tag: str | None = None,
                 field_id: int | None = None, facility_id: int | None = None, area_id: int | None = None, discipline: str | None = None, priority: str | None = None,
                 responsible_party: str | None = None, target_date: date | None = None, proposed_correction: str | None = None, evidence: str | None = None,
                 source_type: str = "Manual", source_key: str | None = None, validation_result_id: int | None = None,
                 date_identified: date | None = None) -> tuple[m.DataQualityIssue, bool]:
    """Create an issue. Returns (issue, created). If an open issue with the same source_key exists, it is returned and nothing is created."""
    if source_key:
        existing = session.scalar(select(m.DataQualityIssue).where(m.DataQualityIssue.source_key == source_key, m.DataQualityIssue.status.in_(OPEN_STATUSES)))
        if existing is not None:
            return existing, False
    category, description = _validate_field("category", category), _validate_field("description", description)
    severity = _validate_field("severity", severity)
    priority = _validate_field("priority", priority) if priority else priority_for(severity)
    identified = date_identified or date.today()
    issue = m.DataQualityIssue(issue_code=next_issue_code(session), validation_result_id=validation_result_id, related_tag=_clean(related_tag), field_id=field_id,
                               facility_id=facility_id, area_id=area_id, discipline=_clean(discipline), category=category, description=description, severity=severity,
                               priority=priority, responsible_party=_clean(responsible_party), date_identified=identified,
                               target_date=target_date or target_for(priority, identified), status="Open", proposed_correction=_clean(proposed_correction),
                               evidence=_clean(evidence), source_type=source_type, source_key=source_key, created_by=created_by)
    session.add(issue)
    session.flush()
    _hist(session, issue.id, created_by, "created", new_status="Open", comment=f"Source: {source_type}" + (f" ({source_key})" if source_key else ""))
    log_action(session, "issue_created", "data_quality_issue", issue.issue_code, {"source": source_type, "severity": severity, "tag": related_tag}, username=created_by)
    return issue, True


# ------------------------------------------------------------------ edit / workflow
def update_issue(session: Session, issue_id: int, changes: dict, user: str) -> list[str]:
    issue = _get(session, issue_id)
    if issue.status in config.CLOSED_STATUSES:
        raise ValueError(f"{issue.issue_code} is {issue.status}; re-open it before editing")
    return _apply(session, issue, changes, user)


def add_comment(session: Session, issue_id: int, user: str, text: str) -> None:
    if not (text or "").strip():
        raise ValueError("Comment must not be empty")
    issue = _get(session, issue_id)
    _hist(session, issue.id, user, "comment", comment=text.strip())


def allowed_transitions(status: str) -> list[str]:
    return list(config.ISSUE_TRANSITIONS.get(status, []))


def transition(session: Session, issue_id: int, new_status: str, user: str, comment: str | None = None, **fields) -> m.DataQualityIssue:
    """Move an issue to ``new_status``; ``fields`` may set/update editable fields in the same step (e.g. responsible_party, approved_correction)."""
    issue = _get(session, issue_id)
    old = issue.status
    if new_status not in config.ISSUE_STATUSES:
        raise ValueError(f"Unknown status '{new_status}'")
    if new_status not in allowed_transitions(old):
        raise ValueError(f"{issue.issue_code}: cannot move from {old} to {new_status}. Allowed: {', '.join(allowed_transitions(old)) or 'none'}")
    comment = _clean(comment)
    reopening = old in config.CLOSED_STATUSES
    if reopening and fields:
        raise ValueError("Re-open first, then edit")
    # validate EVERYTHING before changing anything, so a refused step leaves the issue exactly as it was
    prospective = {}
    for name, raw in fields.items():
        if name not in EDITABLE:
            raise ValueError(f"'{name}' cannot be edited")
        prospective[name] = _validate_field(name, raw)
    pv = lambda n: prospective[n] if n in prospective else getattr(issue, n)
    if new_status in ("Assigned", "In Progress") and not pv("responsible_party"):
        raise ValueError("A responsible party is required before an issue can be assigned")
    if new_status == "Pending Verification" and not pv("proposed_correction"):
        raise ValueError("Enter the proposed correction before sending the issue for verification")
    if new_status == "Closed":
        missing = [n for n, k in (("approved correction", "approved_correction"), ("evidence", "evidence"), ("reviewed by", "reviewed_by")) if not pv(k)]
        if missing:
            raise ValueError("To close an issue enter: " + ", ".join(missing))
        if pv("responsible_party") and pv("reviewed_by").strip().lower() == pv("responsible_party").strip().lower():
            raise ValueError("The verifier (reviewed by) must be a different person than the responsible party")
    if new_status == "Rejected" and not comment:
        raise ValueError("Enter the reason for rejecting this issue")
    if reopening and new_status == "Open" and not comment:
        raise ValueError("Enter the reason for re-opening this issue")
    _apply(session, issue, prospective, user)
    if new_status == "Closed":
        issue.closure_date = date.today()
    if reopening and new_status == "Open":
        issue.closure_date = None
    issue.status = new_status
    issue.updated_at = m.utcnow()
    _hist(session, issue.id, user, "status_change", old_status=old, new_status=new_status, comment=comment)
    log_action(session, "issue_status_changed", "data_quality_issue", issue.issue_code, {"from": old, "to": new_status}, username=user)
    return issue


# ------------------------------------------------------------------ bulk creation from findings / exceptions
def _location_ids(hier: dict, field, facility, area) -> dict:
    f = None if pd.isna(field) or field is None else field
    fa = None if pd.isna(facility) or facility is None else facility
    a = None if pd.isna(area) or area is None else area
    return {"field_id": hier["fields"].get(f), "facility_id": hier["facilities"].get((f, fa)), "area_id": hier["areas"].get((f, fa, a))}


def _open_keys(session: Session, prefix: str) -> set[str]:
    return set(session.scalars(select(m.DataQualityIssue.source_key).where(m.DataQualityIssue.source_key.like(f"{prefix}%"), m.DataQualityIssue.status.in_(OPEN_STATUSES))))


def finding_key(rule_code: str, record_table: str, record_id: int) -> str:
    return f"VAL|{rule_code}|{record_table}|{int(record_id)}"


def issues_from_findings(session: Session, findings: pd.DataFrame, records: pd.DataFrame, created_by: str, severities: list[str] | None = None) -> dict:
    """Raise one issue per validation finding (skipping findings that already have an open issue)."""
    hier = load_hierarchy(session)
    f = findings if not severities else findings[findings["severity"].isin(severities)]
    rec = records.set_index(["dataset", "record_id"])[["field", "facility", "area", "discipline"]].to_dict("index") if len(records) else {}
    latest = session.scalar(select(func.max(m.ValidationRun.id)))
    saved = {}
    if latest:
        saved = {(r.rule_code, r.record_table, r.record_id): r.id for r in session.execute(
            select(m.ValidationResult.id, m.ValidationResult.rule_code, m.ValidationResult.record_table, m.ValidationResult.record_id).where(m.ValidationResult.run_id == latest))}
    open_keys = _open_keys(session, "VAL|") | {f"VAL|{t}|{tb}|{i}" for k in _open_keys(session, "TWN|") for (c, tb), t in READINESS_TWINS.items()
                                                for i in [k.rsplit("|", 1)[-1]] if k.startswith(f"TWN|{c}|")}
    created, existing, codes = 0, 0, []
    for r in f.itertuples(index=False):
        key = finding_key(r.rule_code, r.record_table, r.record_id)
        if key in open_keys:
            existing += 1
            continue
        loc = rec.get((r.record_table, r.record_id), {})
        issue, made = create_issue(session, category=r.issue_type, description=f"[{r.rule_code}] {r.description}", severity=r.severity, created_by=created_by,
                                   related_tag=None if pd.isna(r.tag) else r.tag, discipline=loc.get("discipline"), proposed_correction=r.recommended_correction,
                                   source_type="Validation", source_key=key, validation_result_id=saved.get((r.rule_code, r.record_table, int(r.record_id))),
                                   **_location_ids(hier, loc.get("field"), loc.get("facility"), loc.get("area")))
        open_keys.add(key)
        created += made
        existing += not made
        codes.append(issue.issue_code)
    return {"created": created, "already_open": existing, "codes": codes}


def exception_key(key: str) -> str:
    return f"REC|{key}"


def issues_from_exceptions(session: Session, exceptions: pd.DataFrame, created_by: str) -> dict:
    """Raise one issue per reconciliation exception. If a reviewer already recorded an approved correction it becomes the proposed correction."""
    hier = load_hierarchy(session)
    reviews = {r.exception_key: r for r in session.scalars(select(m.ReconciliationReview))}
    open_keys = _open_keys(session, "REC|")
    created, existing, codes, by_key = 0, 0, [], {}
    for r in exceptions.itertuples(index=False):
        key = exception_key(r.exception_key)
        if key in open_keys:
            existing += 1
            continue
        rv = reviews.get(r.exception_key)
        desc = f"[{r.comparison}] {r.attribute}: {r.left_source} '{r.left_value}' vs {r.right_source} '{r.right_value}'. {r.detail}".strip()
        issue, made = create_issue(session, category=r.exception_type, description=desc, severity=r.severity, created_by=created_by, related_tag=r.tag, discipline=r.discipline,
                                   proposed_correction=(rv.approved_value if rv is not None and rv.approved_value else r.recommended_action),
                                   source_type="Reconciliation", source_key=key, **_location_ids(hier, r.field, r.facility, None))
        open_keys.add(key)
        if rv is not None and rv.issue_id is None:
            rv.issue_id = issue.id
        created += made
        existing += not made
        codes.append(issue.issue_code)
        by_key[r.exception_key] = issue.issue_code
    return {"created": created, "already_open": existing, "codes": codes, "by_exception": by_key}


def readiness_key(code: str, subject: str, record_id: int) -> str:
    return f"TWN|{code}|{subject}|{int(record_id)}"


# readiness findings that restate a validation rule on the same record: (check code, record table) -> rule code
READINESS_TWINS = {("RDY-B01", "assets"): "TWN-001", ("RDY-M01", "model_objects"): "TWN-002", ("RDY-M02", "model_objects"): "TWN-003"}


def issues_from_readiness(session: Session, checks: pd.DataFrame, assets: pd.DataFrame, created_by: str, levels: list[str] | None = None) -> dict:
    """Raise one issue per failed Digital Twin readiness check (skipping any that already has an open issue).
    ``levels`` limits which check levels are raised (Blocker / Warning / Review); severity comes from ``config.TWIN_SEVERITY``."""
    hier = load_hierarchy(session)
    f = checks if not levels else checks[checks["level"].isin(levels)]
    disc = assets.set_index("asset_id")["discipline"].to_dict() if len(assets) else {}
    open_keys = _open_keys(session, "TWN|") | _open_keys(session, "VAL|TWN-")
    created, existing, codes = 0, 0, []
    for r in f.itertuples(index=False):
        key = readiness_key(r.check_code, r.subject, r.record_id)
        twin = READINESS_TWINS.get((r.check_code, r.record_table))
        if key in open_keys or (twin and finding_key(twin, r.record_table, r.record_id) in open_keys):   # same fact already tracked as a validation issue
            existing += 1
            continue
        d = disc.get(r.record_id) if r.subject == "asset" else None
        issue, made = create_issue(session, category=r.check, description=f"[{r.check_code}] {r.description}", severity=config.TWIN_SEVERITY.get(r.level, "Low"), created_by=created_by,
                                   related_tag=None if pd.isna(r.tag) else r.tag, discipline=None if d is None or pd.isna(d) else d, proposed_correction=r.recommended_correction,
                                   source_type="Readiness", source_key=key, **_location_ids(hier, r.field, r.facility, None))
        open_keys.add(key)
        created += made
        existing += not made
        codes.append(issue.issue_code)
    return {"created": created, "already_open": existing, "codes": codes}


# ------------------------------------------------------------------ reading / statistics
def issues_frame(engine: Engine) -> pd.DataFrame:
    sql = ("SELECT i.id, i.issue_code, i.related_tag, f.name AS field, fa.name AS facility, i.discipline, i.category, i.description, i.severity, i.priority, "
           "i.responsible_party, i.date_identified, i.target_date, i.status, i.proposed_correction, i.approved_correction, i.evidence, i.closure_date, i.reviewed_by, "
           "i.source_type, i.source_key, i.created_by, i.validation_result_id FROM data_quality_issues i "
           "LEFT JOIN fields f ON f.id = i.field_id LEFT JOIN facilities fa ON fa.id = i.facility_id ORDER BY i.id DESC")
    with engine.connect() as c:
        df = pd.read_sql(sql, c)
    for col in ("date_identified", "target_date", "closure_date"):
        df[col] = pd.to_datetime(df[col], errors="coerce")
    today = pd.Timestamp(date.today())
    is_open = ~df["status"].isin(config.CLOSED_STATUSES)
    df["overdue"] = is_open & df["target_date"].notna() & (df["target_date"] < today)
    df["age_days"] = ((df["closure_date"].where(~is_open, today) if len(df) else today) - df["date_identified"]).dt.days
    return df


def history_frame(engine: Engine, issue_id: int) -> pd.DataFrame:
    with engine.connect() as c:
        return pd.read_sql(text("SELECT changed_at, changed_by, action, old_status, new_status, old_value, new_value, comment FROM issue_history WHERE issue_id = :i ORDER BY id"),
                           c, params={"i": int(issue_id)})


def statistics(df: pd.DataFrame) -> dict:
    total = len(df)
    closed = int((df["status"] == "Closed").sum())
    rejected = int((df["status"] == "Rejected").sum())
    open_ = int((~df["status"].isin(config.CLOSED_STATUSES)).sum())
    valid_total = total - rejected
    closed_df = df[df["status"] == "Closed"]
    days = (closed_df["closure_date"] - closed_df["date_identified"]).dt.days if len(closed_df) else pd.Series(dtype=float)
    return {"total": total, "open": open_, "closed": closed, "rejected": rejected, "overdue": int(df["overdue"].sum()) if total else 0,
            "closure_rate": (100 * closed / valid_total) if valid_total else None, "avg_days_to_close": float(days.mean()) if len(days) else None,
            "by_status": df["status"].value_counts().reindex(config.ISSUE_STATUSES, fill_value=0), "by_severity": df["severity"].value_counts().reindex(config.SEVERITIES, fill_value=0),
            "by_priority": df["priority"].value_counts().reindex(config.PRIORITIES, fill_value=0), "by_category": df["category"].value_counts(),
            "by_responsible": df[~df["status"].isin(config.CLOSED_STATUSES)]["responsible_party"].fillna("Unassigned").value_counts()}
