"""Digital Twin DATA readiness (Phase 5).

What this measures: whether the asset register and the simulated 3D model object register agree well enough that the
asset data could be loaded into a Digital Twin environment. It is NOT 3D visualization and NOT live operational integration;
no real 3D model is read and no external system is contacted.

How an asset is classified (first matching rule wins, so a serious problem is never hidden by a good result elsewhere):

1. **Not Ready**          - at least one enabled *blocker* check fails (no model object, ambiguous or duplicated link,
                            duplicate model ID, object of the wrong type or in the wrong location, conflicting register reference).
2. **Not Reviewed**       - no blocker, but the linked model object has never been validated (status Draft, or no validation date).
3. **Ready with Warnings** - no blocker and reviewed, but at least one *warning* check fails (missing or wrong document link,
                            TAG spelling differs, review still in progress, validation out of date, discipline differs ...).
4. **Ready**              - every enabled check passes.

Assets whose category is outside the configured scope (default: Equipment, Valve, Instrument) are not assessed and are reported
separately as "out of scope". Model objects are also checked from their own side (orphans, duplicate IDs, missing TAG).

Score = mean of the per-asset points of the statuses (defaults 100 / 75 / 0 / 0, editable). The status counts are always shown beside
the score, so a good average can never hide assets that are Not Ready. The overall status follows the editable thresholds in
``config.TWIN_THRESHOLDS`` and always carries a plain-language reason.

This module only reads data; it never modifies a register.
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

import pandas as pd
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session

import config
from database import models as m
from database.connection import session_scope
from services import data_normalization as dn
from services.audit_service import log_action
from services.settings_service import get_setting, set_setting

log = logging.getLogger(__name__)

STATUS_READY, STATUS_WARN, STATUS_NOT_READY, STATUS_NOT_REVIEWED = config.READINESS_STATUSES
SETTING_KEY = "twin_readiness"
LEVELS = ["Blocker", "Warning"]

# code, name, default level, applies to, description, recommended correction
CHECKS: list[tuple[str, str, str, str, str, str]] = [
    ("RDY-B01", "No model object for asset", "Blocker", "asset", "The asset has no 3D model object carrying its TAG (TWN-001).", "Create the model object or record why the asset is not modelled."),
    ("RDY-B02", "Ambiguous model link", "Blocker", "asset", "The TAG is duplicated in the asset register or carried by more than one model object, so the link cannot be trusted.", "Remove the duplicate so that one asset links to exactly one model object."),
    ("RDY-B03", "Duplicate model object ID", "Blocker", "asset", "The linked model object shares its model object ID with another object (TWN-003).", "Assign a unique model object ID."),
    ("RDY-B04", "Incorrect TAG association (type)", "Blocker", "asset", "The model object type does not suit the asset category.", "Re-associate the model object with the correct asset, or correct the object type."),
    ("RDY-B05", "Incorrect TAG association (location)", "Blocker", "asset", "The model object is recorded in a different field or facility than the asset.", "Confirm which location is right and correct the wrong record."),
    ("RDY-B06", "Register 3D reference conflicts with model", "Blocker", "asset", "The equipment register points at a different model object ID than the object carrying this TAG.", "Point the register at the model object that carries the TAG."),
    ("RDY-B07", "Asset without TAG", "Blocker", "asset", "The asset has no TAG, so no model object can be linked to it.", "Assign the TAG from the engineering documents."),
    ("RDY-W01", "Missing document link", "Warning", "asset", "The model object has no associated document.", "Link the P&ID or drawing the object was built from."),
    ("RDY-W02", "Document link not in register", "Warning", "asset", "The model object's associated document does not exist in the document register.", "Correct the document number or register the document."),
    ("RDY-W03", "Document link differs from register P&ID", "Warning", "asset", "The model object and the engineering register reference different P&IDs.", "Confirm which P&ID is correct and align both records."),
    ("RDY-W04", "TAG spelling differs", "Warning", "asset", "The model object TAG matches the asset only after normalization (case, hyphen or spacing differ).", "Use the identical TAG spelling in both registers."),
    ("RDY-W05", "Model review in progress or status unrecognised", "Warning", "asset", "The model object status is not Validated (for example Under Review) or is not a recognised status.", "Complete the model review and set the status to Validated."),
    ("RDY-W06", "Model validation out of date", "Warning", "asset", "The last model validation is older than the configured number of days.", "Re-validate the model object against the current data."),
    ("RDY-W07", "Model discipline differs", "Warning", "asset", "The model discipline differs from the asset discipline.", "Confirm the discipline and correct the wrong record."),
    ("RDY-W08", "Register has no 3D reference", "Warning", "asset", "A model object exists but the equipment register carries no 3D model reference.", "Add the model object ID to the equipment register."),
    ("RDY-N01", "Model object not yet reviewed", "Review", "asset", "The linked model object is Draft or has never been validated, so readiness cannot be confirmed.", "Validate the model object and record the validation date."),
    ("RDY-M01", "Model object without asset record", "Blocker", "object", "The model object TAG is not in the asset register (TWN-002).", "Add the asset record or correct the model object's TAG."),
    ("RDY-M02", "Duplicate model object ID", "Blocker", "object", "The model object ID is used by more than one object (TWN-003).", "Assign unique model object IDs."),
    ("RDY-M03", "Model object without TAG", "Blocker", "object", "The model object has no TAG, so it cannot be associated with an asset.", "Assign the TAG of the asset the object represents."),
]
CHECK_INFO = {c[0]: {"name": c[1], "level": c[2], "scope": c[3], "description": c[4], "correction": c[5]} for c in CHECKS}
FIXED_LEVEL = {c[0] for c in CHECKS if c[2] == "Review"}     # RDY-N01 is always a review gate, not a blocker or a warning

ASSET_COLS = ["asset_id", "tag", "category", "field", "facility", "area", "discipline", "status", "score", "model_object_id", "model_object_status",
              "last_validation_date", "blockers", "warnings", "n_blockers", "n_warnings"]
CHECK_COLS = ["subject", "record_table", "record_id", "tag", "model_object_id", "field", "facility", "check_code", "check", "level", "description",
              "recommended_correction"]
OBJECT_COLS = ["id", "model_object_id", "tag", "object_type", "model_status", "field", "facility", "last_validation_date", "state", "duplicate_id"]


# ------------------------------------------------------------------ settings
@dataclass
class TwinSettings:
    stale_days: int = config.TWIN_STALE_DAYS
    points: dict[str, float] = field(default_factory=lambda: dict(config.TWIN_POINTS))
    thresholds: dict[str, float] = field(default_factory=lambda: dict(config.TWIN_THRESHOLDS))
    checks: dict[str, dict[str, Any]] = field(default_factory=lambda: {c[0]: {"enabled": True, "level": c[2]} for c in CHECKS})
    scope: list[str] = field(default_factory=lambda: list(config.MODELED_CATEGORIES))
    model_statuses: list[str] = field(default_factory=lambda: list(config.MODEL_STATUSES))

    def enabled(self, code: str) -> bool:
        return bool(self.checks.get(code, {}).get("enabled", True))

    def level(self, code: str) -> str:
        return CHECK_INFO[code]["level"] if code in FIXED_LEVEL else self.checks.get(code, {}).get("level", CHECK_INFO[code]["level"])

    def snapshot(self) -> dict:
        return {"stale_days": self.stale_days, "points": self.points, "thresholds": self.thresholds, "scope": self.scope,
                "checks": {c: {"enabled": self.enabled(c), "level": self.level(c)} for c in CHECK_INFO}}

    @classmethod
    def from_session(cls, session: Session) -> "TwinSettings":
        from modules.validation_config import ValidationConfig
        st = cls()
        saved = get_setting(session, SETTING_KEY, None) or {}
        st.stale_days = int(saved.get("stale_days", st.stale_days))
        st.points = {k: float((saved.get("points") or {}).get(k, v)) for k, v in st.points.items()}
        st.thresholds = {k: float((saved.get("thresholds") or {}).get(k, v)) for k, v in st.thresholds.items()}
        for code, v in (saved.get("checks") or {}).items():
            if code in st.checks:
                st.checks[code] = {"enabled": bool(v.get("enabled", True)), "level": v.get("level", st.checks[code]["level"])}
        cfg = ValidationConfig.from_session(session)       # one source of truth for the scope: the TWN-001 rule parameter
        st.scope = list(cfg.rules["TWN-001"].params.get("categories") or config.MODELED_CATEGORIES)
        return st


def validate_settings(stale_days: Any, points: dict, thresholds: dict, checks: dict) -> dict:
    """Validate editable readiness settings; raises ValueError with a clear message."""
    try:
        sd = int(stale_days)
    except (TypeError, ValueError):
        raise ValueError("The stale-validation limit must be a whole number of days") from None
    if not 1 <= sd <= 3650:
        raise ValueError("The stale-validation limit must be between 1 and 3650 days")
    pts = {}
    for k in config.READINESS_STATUSES:
        v = float(points.get(k, 0))
        if not 0 <= v <= 100:
            raise ValueError(f"Points for '{k}' must be between 0 and 100")
        pts[k] = v
    if not (pts[STATUS_READY] >= pts[STATUS_WARN] >= max(pts[STATUS_NOT_READY], pts[STATUS_NOT_REVIEWED])):
        raise ValueError("Points must not increase as readiness gets worse (Ready >= Ready with Warnings >= Not Reviewed / Not Ready)")
    th = {}
    for k in config.TWIN_THRESHOLDS:
        v = float(thresholds.get(k, config.TWIN_THRESHOLDS[k]))
        if not 0 <= v <= 100:
            raise ValueError(f"Threshold '{k}' must be between 0 and 100 percent")
        th[k] = v
    ck = {}
    for code in CHECK_INFO:
        v = checks.get(code, {})
        level = v.get("level", CHECK_INFO[code]["level"])
        if code not in FIXED_LEVEL and level not in LEVELS:
            raise ValueError(f"Level of {code} must be one of {LEVELS}")
        ck[code] = {"enabled": bool(v.get("enabled", True)), "level": CHECK_INFO[code]["level"] if code in FIXED_LEVEL else level}
    return {"stale_days": sd, "points": pts, "thresholds": th, "checks": ck}


def save_settings(session: Session, stale_days: Any, points: dict, thresholds: dict, checks: dict, user: str = "admin") -> dict:
    clean = validate_settings(stale_days, points, thresholds, checks)
    set_setting(session, SETTING_KEY, clean, user)
    return clean


def save_scope(session: Session, categories: list[str], user: str = "admin") -> list[str]:
    """The asset categories expected to have a model object. Stored in the TWN-001 rule so the validation engine and readiness agree."""
    cats = list(dict.fromkeys(categories))
    if not cats or any(c not in config.ASSET_CATEGORIES for c in cats):
        raise ValueError(f"Scope must be a non-empty subset of {config.ASSET_CATEGORIES}")
    rule = session.scalar(select(m.ValidationRule).where(m.ValidationRule.rule_code == "TWN-001"))
    if rule is None:
        raise ValueError("Rule TWN-001 not found")
    old = (rule.params or {}).get("categories")
    rule.params = {**(rule.params or {}), "categories": cats}
    log_action(session, "twin_scope_changed", "validation_rule", "TWN-001", {"old": old, "new": cats}, username=user)
    return cats


# ------------------------------------------------------------------ helpers
def _blank(v: Any) -> bool:
    return dn.is_empty(v)


def _norm(v: Any) -> str:
    return "" if _blank(v) else str(v).strip().lower()


def _up(v: Any) -> str:
    return str(v).strip().upper()


def _records(frames: dict[str, pd.DataFrame], ds: str) -> list[dict]:
    df = frames.get(ds)
    if df is None or df.empty:
        return []
    return df.astype(object).where(df.notna(), None).to_dict("records")


def model_tag_keys(frames: dict[str, pd.DataFrame]) -> set[str]:
    """Normalized TAG keys of all model objects (shared with validation rule TWN-001)."""
    return {k for k in (dn.normalize_tag_key(r.get("equipment_tag")) for r in _records(frames, "model_objects")) if k}


def _as_date(v: Any) -> date | None:
    if _blank(v):
        return None
    t = pd.to_datetime(v, errors="coerce")
    return None if pd.isna(t) else t.date()


class _Out:
    def __init__(self, settings: "TwinSettings"):
        self.settings, self.rows = settings, []

    def add(self, code: str, subject: str, table: str, rec: dict, tag: Any, description: str, oid: Any = None) -> None:
        if not self.settings.enabled(code):
            return
        info = CHECK_INFO[code]
        self.rows.append({"subject": subject, "record_table": table, "record_id": rec.get("id"), "tag": tag, "model_object_id": oid,
                          "field": rec.get("field"), "facility": rec.get("facility"), "check_code": code, "check": info["name"],
                          "level": self.settings.level(code), "description": description, "recommended_correction": info["correction"]})


@dataclass
class TwinResult:
    assets: pd.DataFrame            # one row per in-scope asset
    checks: pd.DataFrame            # every failed check (asset side and model-object side)
    objects: pd.DataFrame           # one row per model object with its link state
    out_of_scope: int
    settings: TwinSettings
    as_of: date
    ran_at: datetime
    summary: dict = field(default_factory=dict)


# ------------------------------------------------------------------ the engine
def assess(frames: dict[str, pd.DataFrame], settings: TwinSettings | None = None, as_of: date | None = None) -> TwinResult:
    st = settings or TwinSettings()
    as_of = as_of or date.today()
    out = _Out(st)
    assets, objects = _records(frames, "assets"), _records(frames, "model_objects")
    docs = {_up(r["document_number"]) for r in _records(frames, "documents") if not _blank(r.get("document_number"))}
    key = dn.normalize_tag_key

    asset_by_key: dict[str, list[dict]] = {}
    for a in assets:
        k = key(a.get("asset_tag"))
        if k:
            asset_by_key.setdefault(k, []).append(a)
    obj_by_key: dict[str, list[dict]] = {}
    id_count: dict[str, int] = {}
    for o in objects:
        k = key(o.get("equipment_tag"))
        if k:
            obj_by_key.setdefault(k, []).append(o)
        if not _blank(o.get("model_object_id")):
            id_count[_up(o["model_object_id"])] = id_count.get(_up(o["model_object_id"]), 0) + 1
    register: dict[str, list[tuple[str, dict]]] = {}                 # engineering registers, for the P&ID / 3D reference comparisons
    for ds, col in (("equipment", "equipment_tag"), ("valves", "valve_tag"), ("instruments", "instrument_tag")):
        for r in _records(frames, ds):
            k = key(r.get(col))
            if k:
                register.setdefault(k, []).append((ds, r))
    dup_of = lambda oid: 0 if _blank(oid) else id_count[_up(oid)]

    # ---- model-object side
    obj_state: list[dict] = []
    for o in objects:
        k, oid = key(o.get("equipment_tag")), o.get("model_object_id")
        dup = dup_of(oid) > 1
        if k is None:
            state = "No TAG"
            out.add("RDY-M03", "object", "model_objects", o, None, "Model object has no TAG.", oid)
        elif k not in asset_by_key:
            state = "Orphan (no asset)"
            out.add("RDY-M01", "object", "model_objects", o, o.get("equipment_tag"), f"Model object TAG '{o.get('equipment_tag')}' is not in the asset register.", oid)
        else:
            state = "Linked"
        if dup:
            out.add("RDY-M02", "object", "model_objects", o, o.get("equipment_tag"), f"Model object ID '{oid}' is used by {dup_of(oid)} objects.", oid)
        obj_state.append({"id": o.get("id"), "model_object_id": oid, "tag": o.get("equipment_tag"), "object_type": o.get("object_type"),
                          "model_status": o.get("model_status"), "field": o.get("field"), "facility": o.get("facility"),
                          "last_validation_date": o.get("last_validation_date"), "state": state, "duplicate_id": dup})

    # ---- asset side
    rows: list[dict] = []
    out_of_scope = 0
    known = {s.lower() for s in st.model_statuses}
    for a in assets:
        if a.get("category") not in st.scope:
            out_of_scope += 1
            continue
        tag, before, k, obj = a.get("asset_tag"), len(out.rows), key(a.get("asset_tag")), None
        if k is None:
            out.add("RDY-B07", "asset", "assets", a, None, "Asset has no TAG.")
        else:
            cands, same = obj_by_key.get(k, []), asset_by_key.get(k, [])
            if not cands:
                out.add("RDY-B01", "asset", "assets", a, tag, f"No 3D model object carries the TAG '{tag}'.")
            elif len(cands) > 1 or len(same) > 1:
                why = f"the TAG is used by {len(same)} assets" if len(same) > 1 else f"{len(cands)} model objects carry the TAG"
                out.add("RDY-B02", "asset", "assets", a, tag, f"Ambiguous link: {why}.", cands[0].get("model_object_id"))
            else:
                obj = cands[0]
        if obj is not None:
            oid = obj.get("model_object_id")
            if dup_of(oid) > 1:
                out.add("RDY-B03", "asset", "assets", a, tag, f"Model object ID '{oid}' is used by {dup_of(oid)} objects.", oid)
            exp = config.CATEGORY_OBJECT_TYPE.get(a.get("category"))
            if exp and not _blank(obj.get("object_type")) and _norm(obj["object_type"]) != exp.lower():
                out.add("RDY-B04", "asset", "assets", a, tag, f"Model object {oid} is a '{obj['object_type']}' but the asset is a {a.get('category')} (expected object type '{exp}').", oid)
            diffs = [f"{lbl} '{a.get(c)}' vs model '{obj.get(c)}'" for c, lbl in (("field", "field"), ("facility", "facility"))
                     if not _blank(a.get(c)) and not _blank(obj.get(c)) and _norm(a[c]) != _norm(obj[c])]
            if diffs:
                out.add("RDY-B05", "asset", "assets", a, tag, f"Location differs: {'; '.join(diffs)}.", oid)
            recs = register.get(k, [])
            eq = [r for ds, r in recs if ds == "equipment"]
            if len(eq) == 1:
                ref = eq[0].get("model_3d_reference")
                if _blank(ref):
                    out.add("RDY-W08", "asset", "assets", a, tag, f"Equipment register has no 3D model reference (model object {oid} exists).", oid)
                elif not _blank(oid) and _up(ref) != _up(oid):
                    out.add("RDY-B06", "asset", "assets", a, tag, f"Equipment register points at '{ref}' but the model object carrying this TAG is '{oid}'.", oid)
            doc = obj.get("associated_document")
            if _blank(doc):
                out.add("RDY-W01", "asset", "assets", a, tag, f"Model object {oid} has no associated document.", oid)
            elif _up(doc) not in docs:
                out.add("RDY-W02", "asset", "assets", a, tag, f"Associated document '{doc}' does not exist in the document register.", oid)
            elif len(recs) == 1 and not _blank(recs[0][1].get("pid_reference")) and _up(recs[0][1]["pid_reference"]) != _up(doc):
                out.add("RDY-W03", "asset", "assets", a, tag, f"Model object links '{doc}' but the register references P&ID '{recs[0][1]['pid_reference']}'.", oid)
            if str(tag).strip() != str(obj.get("equipment_tag")).strip():
                out.add("RDY-W04", "asset", "assets", a, tag, f"Asset TAG '{tag}' vs model object TAG '{obj.get('equipment_tag')}'.", oid)
            mstat, vdate = _norm(obj.get("model_status")), _as_date(obj.get("last_validation_date"))
            if mstat not in ("validated", "draft"):
                out.add("RDY-W05", "asset", "assets", a, tag, f"Model object status is '{obj.get('model_status') or 'blank'}'" + ("" if mstat in known else " (not a recognised status)") + ".", oid)
            if vdate is not None and (as_of - vdate).days > st.stale_days:
                out.add("RDY-W06", "asset", "assets", a, tag, f"Last model validation {vdate.isoformat()} is {(as_of - vdate).days} days old (limit {st.stale_days}).", oid)
            if not _blank(a.get("discipline")) and not _blank(obj.get("model_discipline")) and _norm(a["discipline"]) != _norm(obj["model_discipline"]):
                out.add("RDY-W07", "asset", "assets", a, tag, f"Asset discipline '{a['discipline']}' vs model discipline '{obj['model_discipline']}'.", oid)
            if mstat == "draft" or vdate is None:
                out.add("RDY-N01", "asset", "assets", a, tag, f"Model object {oid} is " + ("Draft." if mstat == "draft" else "not validated (no validation date)."), oid)
        mine = out.rows[before:]
        blockers = [r for r in mine if r["level"] == "Blocker"]
        warns = [r for r in mine if r["level"] == "Warning"]
        review = [r for r in mine if r["level"] == "Review"]
        status = STATUS_NOT_READY if blockers else STATUS_NOT_REVIEWED if review else STATUS_WARN if warns else STATUS_READY
        txt = lambda rs: "; ".join(f"[{r['check_code']}] {r['description']}" for r in rs)
        rows.append({"asset_id": a.get("id"), "tag": tag, "category": a.get("category"), "field": a.get("field"), "facility": a.get("facility"), "area": a.get("area"),
                     "discipline": a.get("discipline"), "status": status, "score": st.points[status],
                     "model_object_id": None if obj is None else obj.get("model_object_id"), "model_object_status": None if obj is None else obj.get("model_status"),
                     "last_validation_date": None if obj is None else obj.get("last_validation_date"),
                     "blockers": txt(blockers), "warnings": txt(warns + review), "n_blockers": len(blockers), "n_warnings": len(warns) + len(review)})
    res = TwinResult(pd.DataFrame(rows, columns=ASSET_COLS), pd.DataFrame(out.rows, columns=CHECK_COLS), pd.DataFrame(obj_state, columns=OBJECT_COLS),
                     out_of_scope, st, as_of, m.utcnow())
    res.summary = summarize(res.assets, res.objects, st, bool(objects))
    return res


# ------------------------------------------------------------------ scoring
def summarize(assets: pd.DataFrame, objects: pd.DataFrame, st: TwinSettings, register_present: bool = True) -> dict:
    """Transparent roll-up: counts per status, coverage, score and the overall status with the rule that decided it."""
    n = len(assets)
    counts = {s: int((assets["status"] == s).sum()) if n else 0 for s in config.READINESS_STATUSES}
    pct = lambda c: None if n == 0 else round(100 * c / n, 2)
    linked = int(assets["model_object_id"].notna().sum()) if n else 0
    orphan = int((objects["state"] == "Orphan (no asset)").sum()) if len(objects) else 0
    dup = int(objects["duplicate_id"].sum()) if len(objects) else 0
    no_tag = int((objects["state"] == "No TAG").sum()) if len(objects) else 0
    model_side = int(((objects["state"] != "Linked") | objects["duplicate_id"]).sum()) if len(objects) else 0
    score = None if n == 0 else round(float(assets["score"].mean()), 2)
    th = st.thresholds
    if n == 0 or not register_present:
        overall = STATUS_NOT_REVIEWED
        reason = "No model object register is loaded, so readiness cannot be assessed." if not register_present else "There are no in-scope assets to assess."
    elif pct(counts[STATUS_NOT_READY]) > th["max_not_ready_pct"]:
        overall, reason = STATUS_NOT_READY, f"{pct(counts[STATUS_NOT_READY]):.1f}% of assets are Not Ready (limit {th['max_not_ready_pct']:.1f}%)."
    elif pct(counts[STATUS_NOT_REVIEWED]) > th["max_not_reviewed_pct"]:
        overall, reason = STATUS_NOT_REVIEWED, f"{pct(counts[STATUS_NOT_REVIEWED]):.1f}% of assets have not been reviewed (limit {th['max_not_reviewed_pct']:.1f}%)."
    elif pct(counts[STATUS_READY]) >= th["min_ready_pct"] and model_side == 0:
        overall, reason = STATUS_READY, f"{pct(counts[STATUS_READY]):.1f}% of assets are Ready (minimum {th['min_ready_pct']:.1f}%) and no model object has a link problem."
    else:
        overall = STATUS_WARN
        reason = (f"Only {pct(counts[STATUS_READY]):.1f}% of assets are fully Ready (minimum {th['min_ready_pct']:.1f}%)" if pct(counts[STATUS_READY]) < th["min_ready_pct"]
                  else "Asset readiness is high") + (f"; {model_side} model object(s) have link problems." if model_side else ".")
    return {"in_scope": n, "counts": counts, "percent": {s: pct(c) for s, c in counts.items()}, "with_model_object": linked,
            "coverage_pct": pct(linked), "score": score, "overall_status": overall, "reason": reason, "model_objects": int(len(objects)),
            "orphan_objects": orphan, "duplicate_id_objects": dup, "objects_without_tag": no_tag, "model_side_problems": model_side,
            "assets_with_blockers": int((assets["n_blockers"] > 0).sum()) if n else 0,
            "formula": ("Score = mean of the points per in-scope asset (" + ", ".join(f"{s} = {st.points[s]:g}" for s in config.READINESS_STATUSES) +
                        f"). Overall status: Not Ready if Not Ready > {th['max_not_ready_pct']:g}%; otherwise Not Reviewed if Not Reviewed > {th['max_not_reviewed_pct']:g}%; "
                        f"otherwise Ready if Ready >= {th['min_ready_pct']:g}% and no model object has a link problem; otherwise Ready with Warnings.")}


def apply_filters(res: TwinResult, fields: list[str] | None = None, facilities: list[str] | None = None, categories: list[str] | None = None,
                  disciplines: list[str] | None = None, statuses: list[str] | None = None) -> TwinResult:
    """Subset the result (every number is recomputed for the subset; the model-object side is filtered by field and facility)."""
    a = res.assets
    for col, vals in (("field", fields), ("facility", facilities), ("category", categories), ("discipline", disciplines), ("status", statuses)):
        if vals:
            a = a[a[col].isin(vals)]
    o = res.objects
    for col, vals in (("field", fields), ("facility", facilities)):
        if vals:
            o = o[o[col].isin(vals)]
    c = res.checks
    if len(c):
        c = c[((c["subject"] == "asset") & c["record_id"].isin(set(a["asset_id"]))) | ((c["subject"] == "object") & c["record_id"].isin(set(o["id"])))]
    sub = TwinResult(a.reset_index(drop=True), c.reset_index(drop=True), o.reset_index(drop=True), res.out_of_scope, res.settings, res.as_of, res.ran_at)
    sub.summary = summarize(sub.assets, sub.objects, res.settings, len(res.objects) > 0)
    return sub


def breakdown(res: TwinResult, by: str) -> pd.DataFrame:
    """Status counts and score per field / facility / category / discipline."""
    a = res.assets
    if a.empty:
        return pd.DataFrame(columns=[by, "assets", *config.READINESS_STATUSES, "score"])
    g = a.assign(**{by: a[by].fillna("Unspecified")}).groupby(by)
    t = g["status"].value_counts().unstack(fill_value=0).reindex(columns=config.READINESS_STATUSES, fill_value=0)
    t.insert(0, "assets", g.size())
    t["score"] = g["score"].mean().round(1)
    return t.reset_index()


def check_summary(res: TwinResult) -> pd.DataFrame:
    """Every check with how many records fail it (checks that find nothing are shown with 0, never hidden)."""
    c = res.checks
    rows = []
    for code, info in CHECK_INFO.items():
        sub = c[c["check_code"] == code] if len(c) else c
        rows.append({"check_code": code, "check": info["name"], "applies_to": info["scope"], "level": res.settings.level(code), "enabled": res.settings.enabled(code),
                     "failing_records": int(sub["record_id"].nunique()) if len(sub) else 0, "description": info["description"]})
    return pd.DataFrame(rows)


# ------------------------------------------------------------------ persistence
def run_assessment(engine: Engine, triggered_by: str = "system", as_of: date | None = None) -> dict:
    """Assess the current data and save the run and per-asset results in one transaction (registers are never modified)."""
    from modules import quality_engine as qe
    frames = qe.load_frames(engine)
    with session_scope(engine) as s:
        st = TwinSettings.from_session(s)
        res = assess(frames, st, as_of)
        sm = res.summary
        run = m.TwinReadinessRun(run_code=f"TWN-{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:4].upper()}", started_at=res.ran_at, triggered_by=triggered_by,
                                 as_of_date=res.as_of, in_scope=sm["in_scope"], ready=sm["counts"][STATUS_READY], ready_with_warnings=sm["counts"][STATUS_WARN],
                                 not_ready=sm["counts"][STATUS_NOT_READY], not_reviewed=sm["counts"][STATUS_NOT_REVIEWED], model_objects=sm["model_objects"],
                                 orphan_objects=sm["orphan_objects"], duplicate_id_objects=sm["duplicate_id_objects"], score=sm["score"],
                                 overall_status=sm["overall_status"], reason=sm["reason"], settings_snapshot=res.settings.snapshot())
        s.add(run)
        s.flush()
        s.add_all([m.TwinReadinessResult(run_id=run.id, asset_id=None if pd.isna(r.asset_id) else int(r.asset_id), asset_tag=None if _blank(r.tag) else str(r.tag)[:60],
                                         category=r.category, field=None if _blank(r.field) else r.field, facility=None if _blank(r.facility) else r.facility,
                                         status=r.status, score=float(r.score), model_object_id=None if _blank(r.model_object_id) else str(r.model_object_id)[:40],
                                         blockers=r.blockers or None, warnings=r.warnings or None) for r in res.assets.itertuples(index=False)])
        log_action(s, "twin_readiness_run", "twin_readiness_run", run.run_code, {"in_scope": sm["in_scope"], "score": sm["score"], "overall": sm["overall_status"]}, username=triggered_by)
        return {"run_id": run.id, "run_code": run.run_code, "in_scope": sm["in_scope"], "score": sm["score"], "overall_status": sm["overall_status"]}


def list_runs(engine: Engine) -> pd.DataFrame:
    with engine.connect() as c:
        return pd.read_sql("SELECT id, run_code, started_at, triggered_by, as_of_date, in_scope, ready, ready_with_warnings, not_ready, not_reviewed, "
                           "model_objects, orphan_objects, duplicate_id_objects, score, overall_status FROM twin_readiness_runs ORDER BY id DESC", c)


def run_results(engine: Engine, run_id: int) -> pd.DataFrame:
    with engine.connect() as c:
        return pd.read_sql(text("SELECT asset_tag, category, field, facility, status, score, model_object_id, blockers, warnings FROM twin_readiness_results WHERE run_id = :r ORDER BY id"),
                           c, params={"r": int(run_id)})
