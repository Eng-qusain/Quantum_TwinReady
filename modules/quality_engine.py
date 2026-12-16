"""Engineering data quality engine: runs all rules, builds KPI inputs, supports filters, and persists validation runs.

Rules implemented here: ATT-001..005, REF-001..004, CON-001..002, TWN-001..003 (TAG-xxx live in tag_validator).
TWN-001 (asset without model object) is checked only when a model object register exists; the full Digital Twin readiness
assessment (statuses, score) lives in ``modules/digital_twin.py``.
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime

import pandas as pd
from sqlalchemy import Engine, select

import config
from database import models as m
from database.connection import session_scope
from modules.column_mapper import DATASET_MODELS, NAME_FIELD, TAG_FIELD, TYPE_FIELD
from modules import digital_twin as dt
from modules.tag_validator import TAG_RULES
from modules.validation_config import ALL_DATASETS, DOMAIN_DATASETS, RELATIONS, Context, ValidationConfig
from services import data_normalization as dn
from services import scoring
from services import unit_conversion as uc
from services.audit_service import log_action
from services.settings_service import get_kpi_weights

log = logging.getLogger(__name__)

IMPLEMENTED_RULES = {"TAG-001", "TAG-002", "TAG-003", "TAG-004", "TAG-005", "TAG-006", "TAG-007", "TAG-008", "TAG-009", "TAG-010", "TAG-011",
                     "TAG-012", "TAG-013", "ATT-001", "ATT-002", "ATT-003", "ATT-004", "ATT-005", "REF-001", "REF-002", "REF-003", "REF-004",
                     "CON-001", "CON-002", "TWN-001", "TWN-002", "TWN-003"}
DATASET_DISCIPLINE = {"wells": "Wells", "pipelines": "Piping", "equipment": "Mechanical", "valves": "Piping", "instruments": "Instrumentation"}
FINDING_COLS = ["record_table", "record_id", "tag", "rule_code", "issue_type", "category", "severity", "description", "recommended_correction", "validated_at"]
SEVERITY_ORDER = {s: i for i, s in enumerate(config.SEVERITIES)}


# ------------------------------------------------------------------ attribute rules
_PAIRS = {"pipelines": [(["design_pressure", "operating_pressure"], "pressure_unit"), (["design_temperature", "operating_temperature"], "temperature_unit")],
          "equipment": [(["design_pressure", "operating_pressure"], "pressure_unit"), (["design_temperature", "operating_temperature"], "temperature_unit")],
          "valves": [(["pressure_rating"], "pressure_unit")], "instruments": [(["range_min", "range_max"], "unit")]}
SERVICE_UNITS = {"Pressure": {"bar", "barg", "bara", "psi", "psig", "psia", "kPa", "MPa", "kg/cm2", "atm"},
                 "Pressure Protection": {"bar", "barg", "bara", "psi", "psig", "psia", "kPa", "MPa", "kg/cm2", "atm"},
                 "Temperature": {"degC", "degF", "K"}, "Flow": {"m3/h", "m3/d", "bbl/d"}, "Level": {"%", "m", "mm"}, "Flow Control": {"%"}}


def _present(v) -> bool:
    return not dn.is_empty(v)


def rule_att_001(ctx: Context):
    ev, out = set(), []
    for ds, pairs in _PAIRS.items():
        for r in ctx.records(ds):
            for vals, ucol in pairs:
                if any(_present(r.get(v)) for v in vals):
                    ev.add((ds, r["id"]))
                    if dn.is_empty(r.get(ucol)):
                        out.append(ctx.finding("ATT-001", ds, r, f"Value(s) {', '.join(vals)} are present but {ucol} is blank.", f"Add the engineering unit for {ucol} from the datasheet."))
    return ev, out


def rule_att_002(ctx: Context):
    ev, out = set(), []
    for ds in ("pipelines", "equipment", "valves"):
        for r in ctx.records(ds):
            probs = []
            dp, op, rating = r.get("design_pressure"), r.get("operating_pressure"), r.get("pressure_rating")
            dt, ot = r.get("design_temperature"), r.get("operating_temperature")
            if not any(_present(v) for v in (dp, op, rating, dt, ot)):
                continue
            ev.add((ds, r["id"]))
            if _present(dp) and float(dp) <= 0:
                probs.append(f"design pressure {dp} is not positive")
            if _present(op) and float(op) < 0:
                probs.append(f"operating pressure {op} is negative")
            if _present(rating) and float(rating) <= 0:
                probs.append(f"pressure rating {rating} is not positive")
            if _present(dp) and _present(op) and float(dp) > 0 and float(op) >= 0:
                a, b = float(op), float(dp)   # both values share the same unit column, so they compare directly
                if a > b * 1.0000001:
                    probs.append(f"operating pressure {op} exceeds design pressure {dp}")
            if _present(dt) and _present(ot) and float(ot) > float(dt):
                probs.append(f"operating temperature {ot} exceeds design temperature {dt}")
            if probs:
                out.append(ctx.finding("ATT-002", ds, r, "; ".join(probs).capitalize() + ".", "Check the datasheet/line list and correct the value or unit."))
    return ev, out


def rule_att_003(ctx: Context):
    ev, out = set(), []
    for r in ctx.records("instruments"):
        lo, hi = r.get("range_min"), r.get("range_max")
        if _present(lo) and _present(hi):
            ev.add(("instruments", r["id"]))
            if float(lo) >= float(hi):
                out.append(ctx.finding("ATT-003", "instruments", r, f"Range minimum {lo} is not below range maximum {hi}.", "Correct the range from the instrument datasheet."))
    return ev, out


def _mandatory_missing(ctx: Context, ds: str, r: dict) -> list[str]:
    fields = list(ctx.cfg.mandatory.get(ds, []))
    for col, cond in (ctx.cfg.conditional.get(ds) or {}).items():
        if all(str(r.get(k)) in vals for k, vals in cond.items()) and col not in fields:
            fields.append(col)
    return [f for f in fields if dn.is_empty(r.get(f))]


def _covered_elsewhere(ds: str, r: dict) -> set[str]:
    """Blank mandatory fields already reported by a more specific rule (avoids duplicate findings for the same blank cell)."""
    cov = {TAG_FIELD.get(ds), NAME_FIELD.get(ds), TYPE_FIELD.get(ds), "datasheet_reference" if ds in ("equipment", "valves", "instruments") else None}
    for vals, ucol in _PAIRS.get(ds, []):
        if any(_present(r.get(v)) for v in vals):
            cov.add(ucol)
    return {c for c in cov if c}


def rule_att_004(ctx: Context):
    ev, out = set(), []
    for ds in ALL_DATASETS:
        for r in ctx.records(ds):
            ev.add((ds, r["id"]))
            missing = [f for f in _mandatory_missing(ctx, ds, r) if f not in _covered_elsewhere(ds, r)]
            if missing:
                out.append(ctx.finding("ATT-004", ds, r, f"Mandatory attribute(s) blank: {', '.join(missing)}.", "Populate the missing attribute(s) from the source documents."))
    return ev, out


def rule_att_005(ctx: Context):
    ev, out = set(), []
    for ds, pairs in _PAIRS.items():
        for r in ctx.records(ds):
            for vals, ucol in pairs:
                u = r.get(ucol)
                if dn.is_empty(u):
                    continue
                ev.add((ds, r["id"]))
                kind = "pressure" if "pressure" in ucol else "temperature" if "temperature" in ucol else "any"
                canon = uc.normalize_unit(u, kind)
                if canon is None or canon != str(u).strip():
                    out.append(ctx.finding("ATT-005", ds, r, f"Unit '{u}' in {ucol} is not a recognised standard {kind if kind != 'any' else ''} unit spelling.".replace("  ", " "),
                                           "Use a standard unit (e.g. bar, psi, kPa, degC)."))
                elif ds == "instruments" and r.get("measurement_service") in SERVICE_UNITS and canon not in SERVICE_UNITS[r["measurement_service"]]:
                    out.append(ctx.finding("ATT-005", ds, r, f"Unit '{u}' does not suit the measurement service '{r['measurement_service']}'.",
                                           f"Use a unit valid for {r['measurement_service']} measurements."))
    return ev, out


# ------------------------------------------------------------------ reference rules
def rule_ref_001(ctx: Context):
    ev, out = set(), []
    for ds in DOMAIN_DATASETS:
        for r in ctx.records(ds):
            ref = r.get("pid_reference")
            if dn.is_empty(ref):
                continue
            ev.add((ds, r["id"]))
            key = str(ref).strip().upper()
            if key not in ctx.doc_types:
                out.append(ctx.finding("REF-001", ds, r, f"P&ID reference '{ref}' does not exist in the document register.", "Correct the reference or register the missing P&ID."))
            elif ctx.doc_types[key] != "P&ID":
                out.append(ctx.finding("REF-001", ds, r, f"Reference '{ref}' exists but is a '{ctx.doc_types[key]}', not a P&ID.", "Point the reference to the correct P&ID."))
    return ev, out


def rule_ref_002(ctx: Context):
    ev, out = set(), []
    for ds in ("equipment", "valves", "instruments"):
        for r in ctx.records(ds):
            ev.add((ds, r["id"]))
            if dn.is_empty(r.get("datasheet_reference")):
                out.append(ctx.finding("REF-002", ds, r, "Datasheet reference is blank.", "Link the datasheet document number."))
    return ev, out


def rule_ref_003(ctx: Context):
    ev, out = set(), []
    for ds in ("equipment", "valves", "instruments"):
        for r in ctx.records(ds):
            ref = r.get("datasheet_reference")
            if dn.is_empty(ref):
                continue
            ev.add((ds, r["id"]))
            if str(ref).strip().upper() not in ctx.doc_types:
                out.append(ctx.finding("REF-003", ds, r, f"Datasheet reference '{ref}' does not exist in the document register.", "Correct the reference or register the datasheet."))
    return ev, out


def rule_ref_004(ctx: Context):
    ev, out = set(), []
    for r in ctx.records("equipment"):
        ref = r.get("model_3d_reference")
        if dn.is_empty(ref):
            continue
        ev.add(("equipment", r["id"]))
        if str(ref).strip().upper() not in ctx.model_ids:
            out.append(ctx.finding("REF-004", "equipment", r, f"3D model reference '{ref}' does not exist in the model object register.", "Correct the reference or register the model object."))
    return ev, out


# ------------------------------------------------------------------ consistency rules
def _resolve(ctx: Context, cache: dict, tgt: str, ref):
    if tgt not in cache:
        keys: dict[str, list[dict]] = {}
        for r in ctx.records(tgt):
            k = dn.normalize_tag_key(r.get(TAG_FIELD[tgt]))
            if k:
                keys.setdefault(k, []).append(r)
        cache[tgt] = keys
    return cache[tgt].get(dn.normalize_tag_key(ref), [])


def rule_con_001(ctx: Context):
    ev, out, cache = set(), [], {}
    for src, col, tgt in RELATIONS:
        for r in ctx.records(src):
            ref = r.get(col)
            if dn.is_empty(ref):
                continue
            hits = _resolve(ctx, cache, tgt, ref)
            if not hits:
                continue  # broken references are TAG-012
            ev.add((src, r["id"]))
            if not any(str(h.get(TAG_FIELD[tgt])) == str(ref) for h in hits):
                out.append(ctx.finding("CON-001", src, r, f"{col} '{ref}' matches '{hits[0].get(TAG_FIELD[tgt])}' only after normalization.", "Use the identical TAG spelling in both records."))
    return ev, out


def rule_con_002(ctx: Context):
    ev, out, cache = set(), [], {}
    for src, col, tgt in RELATIONS:
        for r in ctx.records(src):
            ref = r.get(col)
            hits = _resolve(ctx, cache, tgt, ref) if not dn.is_empty(ref) else []
            if len(hits) != 1 or r.get("field_id") is None or hits[0].get("field_id") is None:
                continue  # unresolved or ambiguous (duplicate TAG) - reported by other rules
            ev.add((src, r["id"]))
            if hits[0]["field_id"] != r["field_id"]:
                out.append(ctx.finding("CON-002", src, r, f"{col} '{ref}' belongs to {hits[0].get('field')} but this record is in {r.get('field')}.", "Confirm the association; one of the two records has the wrong field."))
    return ev, out


# ------------------------------------------------------------------ model object rules (the readiness module in digital_twin.py builds on these)
def rule_twn_001(ctx: Context):
    """Asset without model object. Not evaluated at all while no model object register exists (nothing to compare with)."""
    ev, out = set(), []
    keys = dt.model_tag_keys(ctx.frames)
    if not keys and not ctx.records("model_objects"):
        return ev, out
    scope = ctx.cfg.rules["TWN-001"].params.get("categories") or config.MODELED_CATEGORIES
    for r in ctx.records("assets"):
        k = dn.normalize_tag_key(r.get("asset_tag"))
        if r.get("category") not in scope or not k:
            continue
        ev.add(("assets", r["id"]))
        if k not in keys:
            out.append(ctx.finding("TWN-001", "assets", r, f"No 3D model object carries the TAG '{r['asset_tag']}' ({r.get('category')}).", "Create the model object or record why the asset is not modelled."))
    return ev, out


def rule_twn_002(ctx: Context):
    ev, out = set(), []
    for r in ctx.records("model_objects"):
        k = dn.normalize_tag_key(r.get("equipment_tag"))
        if not k:
            continue
        ev.add(("model_objects", r["id"]))
        if k not in ctx.asset_keys:
            out.append(ctx.finding("TWN-002", "model_objects", r, f"Model object TAG '{r['equipment_tag']}' is not in the asset register.", "Add the asset record or correct the model object's TAG."))
    return ev, out


def rule_twn_003(ctx: Context):
    ev, out = set(), []
    counts: dict[str, int] = {}
    for r in ctx.records("model_objects"):
        if _present(r.get("model_object_id")):
            k = str(r["model_object_id"]).strip().upper()
            counts[k] = counts.get(k, 0) + 1
    for r in ctx.records("model_objects"):
        if _present(r.get("model_object_id")):
            ev.add(("model_objects", r["id"]))
            if counts[str(r["model_object_id"]).strip().upper()] > 1:
                out.append(ctx.finding("TWN-003", "model_objects", r, f"Model object ID '{r['model_object_id']}' is used by {counts[str(r['model_object_id']).strip().upper()]} objects.",
                                       "Assign unique model object IDs.", tag=r.get("equipment_tag")))
    return ev, out


QUALITY_RULES = {"TWN-001": rule_twn_001, "ATT-001": rule_att_001, "ATT-002": rule_att_002, "ATT-003": rule_att_003, "ATT-004": rule_att_004, "ATT-005": rule_att_005,
                 "REF-001": rule_ref_001, "REF-002": rule_ref_002, "REF-003": rule_ref_003, "REF-004": rule_ref_004,
                 "CON-001": rule_con_001, "CON-002": rule_con_002, "TWN-002": rule_twn_002, "TWN-003": rule_twn_003}
RULE_FUNCS = {**TAG_RULES, **QUALITY_RULES}


# ------------------------------------------------------------------ results
@dataclass
class EngineResult:
    records: pd.DataFrame
    findings: pd.DataFrame
    evaluated: pd.DataFrame
    cells: pd.DataFrame
    ran_at: datetime
    config_snapshot: dict = field(default_factory=dict)


@dataclass
class QualityFilters:
    datasets: list[str] = field(default_factory=list)
    fields: list[str] = field(default_factory=list)
    facilities: list[str] = field(default_factory=list)
    areas: list[str] = field(default_factory=list)
    disciplines: list[str] = field(default_factory=list)
    record_types: list[str] = field(default_factory=list)
    batch_ids: list[int] = field(default_factory=list)
    date_from: date | None = None
    date_to: date | None = None

    @property
    def active(self) -> bool:
        return any([self.datasets, self.fields, self.facilities, self.areas, self.disciplines, self.record_types, self.batch_ids, self.date_from, self.date_to])


def load_frames(engine: Engine) -> dict[str, pd.DataFrame]:
    frames: dict[str, pd.DataFrame] = {}
    with engine.connect() as c:
        for ds, model in DATASET_MODELS.items():
            t = model.__tablename__
            frames[ds] = pd.read_sql(f"SELECT t.*, f.name AS field, fa.name AS facility, a.name AS area FROM {t} t "
                                     "LEFT JOIN fields f ON f.id = t.field_id LEFT JOIN facilities fa ON fa.id = t.facility_id LEFT JOIN areas a ON a.id = t.area_id", c)
        frames["_hierarchy"] = pd.read_sql("SELECT f.id AS field_id, fa.id AS facility_id, a.id AS area_id FROM fields f "
                                           "JOIN facilities fa ON fa.field_id = f.id JOIN areas a ON a.facility_id = fa.id", c)
    return frames


def _records_table(frames: dict[str, pd.DataFrame]) -> pd.DataFrame:
    parts = []
    for ds in ALL_DATASETS:
        df = frames.get(ds)
        if df is None or df.empty:
            continue
        tf, yf = TAG_FIELD[ds], {"pipelines": "pipe_material", "model_objects": "object_type"}.get(ds) or TYPE_FIELD.get(ds)
        disc = df["discipline"] if "discipline" in df else (df["model_discipline"] if "model_discipline" in df else DATASET_DISCIPLINE.get(ds))
        created = pd.to_datetime(df["created_at"], errors="coerce").dt.date if "created_at" in df else None
        parts.append(pd.DataFrame({"dataset": ds, "record_id": df["id"], "tag": df[tf] if tf in df else None, "field": df.get("field"), "facility": df.get("facility"),
                                   "area": df.get("area"), "discipline": disc, "record_type": df[yf] if yf in df else None,
                                   "import_batch_id": df.get("import_batch_id"), "created_date": created}))
    out = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=["dataset", "record_id", "tag", "field", "facility", "area", "discipline", "record_type", "import_batch_id", "created_date"])
    out["discipline"] = out["discipline"].fillna("Unspecified")
    return out


def _cells_table(ctx: Context) -> pd.DataFrame:
    rows = []
    for ds in ALL_DATASETS:
        for r in ctx.records(ds):
            fields = list(ctx.cfg.mandatory.get(ds, []))
            for col, cond in (ctx.cfg.conditional.get(ds) or {}).items():
                if all(str(r.get(k)) in vals for k, vals in cond.items()) and col not in fields:
                    fields.append(col)
            miss = [f for f in fields if dn.is_empty(r.get(f))]
            rows.append({"dataset": ds, "record_id": r["id"], "required": len(fields), "filled": len(fields) - len(miss), "missing_fields": ", ".join(miss)})
    return pd.DataFrame(rows, columns=["dataset", "record_id", "required", "filled", "missing_fields"])


def run_engine(frames: dict[str, pd.DataFrame], cfg: ValidationConfig | None = None) -> EngineResult:
    cfg = cfg or ValidationConfig.default()
    ctx = Context(frames, cfg)
    ran_at = m.utcnow()
    findings: list[dict] = []
    evaluated: list[dict] = []
    for code, fn in RULE_FUNCS.items():
        if not cfg.enabled(code):
            continue
        ev, out = fn(ctx)
        cat = cfg.category(code)
        evaluated.extend({"dataset": d, "record_id": i, "rule_code": code, "category": cat} for d, i in ev)
        findings.extend(out)
    fdf = pd.DataFrame(findings, columns=[c for c in FINDING_COLS if c != "validated_at"])
    fdf["validated_at"] = ran_at
    fdf["_sev"] = fdf["severity"].map(SEVERITY_ORDER)
    fdf = fdf.sort_values(["_sev", "rule_code", "record_table", "record_id"]).drop(columns="_sev").reset_index(drop=True)
    return EngineResult(_records_table(frames), fdf, pd.DataFrame(evaluated, columns=["dataset", "record_id", "rule_code", "category"]), _cells_table(ctx), ran_at, cfg.snapshot())


def apply_filters(res: EngineResult, f: QualityFilters) -> EngineResult:
    rec = res.records
    mask = pd.Series(True, index=rec.index)
    for col, vals in (("dataset", f.datasets), ("field", f.fields), ("facility", f.facilities), ("area", f.areas), ("discipline", f.disciplines), ("record_type", f.record_types)):
        if vals:
            mask &= rec[col].isin(vals)
    if f.batch_ids:
        mask &= rec["import_batch_id"].isin(f.batch_ids)
    if f.date_from or f.date_to:   # records without a load date are excluded when a date range is set
        cd = pd.to_datetime(rec["created_date"], errors="coerce")
        if f.date_from:
            mask &= cd >= pd.Timestamp(f.date_from)
        if f.date_to:
            mask &= cd <= pd.Timestamp(f.date_to)
    keep = rec[mask]
    key = pd.MultiIndex.from_frame(keep[["dataset", "record_id"]])

    def sub(df, a="dataset", b="record_id"):
        if df.empty:
            return df
        return df[pd.MultiIndex.from_frame(df[[a, b]]).isin(key)]
    return EngineResult(keep, sub(res.findings, "record_table", "record_id"), sub(res.evaluated), sub(res.cells), res.ran_at, res.config_snapshot)


def summarize(res: EngineResult, weights: dict[str, float]) -> scoring.KpiResult:
    return scoring.compute_kpis(res.evaluated, res.findings, res.cells, weights, total_records=len(res.records))


def tag_summary(res: EngineResult) -> dict[str, int]:
    """Dashboard-style TAG counts for the register datasets (assets mirror the domain registers in the sample data)."""
    reg = res.records[res.records["dataset"].isin(["assets"])]
    f = res.findings
    fmt = f[(f["record_table"] == "assets") & f["rule_code"].isin([f"TAG-00{i}" for i in range(1, 8)])]
    bad = set(fmt["record_id"])
    total_tags = sum(1 for t in reg["tag"] if not dn.is_empty(t))
    dup = f[(f["record_table"] == "assets") & (f["rule_code"] == "TAG-002")]["record_id"].nunique()
    miss_attr = res.cells[res.cells["filled"] < res.cells["required"]]
    return {"total_assets": len(reg), "total_tags": total_tags, "valid_tags": int(len(reg) - len(bad)), "duplicate_tag_records": int(dup),
            "records_missing_attributes": int(len(miss_attr)), "missing_attribute_cells": int((miss_attr["required"] - miss_attr["filled"]).sum())}


# ------------------------------------------------------------------ persistence
def run_validation(engine: Engine, triggered_by: str = "system", weights: dict[str, float] | None = None) -> dict:
    """Run the engine on current data and save the run + all findings in one transaction."""
    frames = load_frames(engine)
    with session_scope(engine) as s:
        cfg = ValidationConfig.from_session(s)
        weights = weights or get_kpi_weights(s)
        res = run_engine(frames, cfg)
        kr = summarize(res, weights)
        run = m.ValidationRun(run_code=f"VAL-{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:4].upper()}", started_at=res.ran_at, completed_at=m.utcnow(),
                              triggered_by=triggered_by, status="Completed", record_count=len(res.records), finding_count=len(res.findings),
                              overall_score=kr.overall, kpis=kr.as_dict()["kpis"], weights=kr.weights_used, config_snapshot=res.config_snapshot)
        s.add(run)
        s.flush()
        rule_ids = {r.rule_code: r.id for r in s.scalars(select(m.ValidationRule))}
        s.add_all([m.ValidationResult(run_id=run.id, rule_id=rule_ids.get(r.rule_code), rule_code=r.rule_code, record_table=r.record_table, record_id=int(r.record_id),
                                      tag=None if dn.is_empty(r.tag) else str(r.tag)[:60], issue_type=r.issue_type, severity=r.severity, description=r.description,
                                      recommended_correction=r.recommended_correction, validated_at=res.ran_at)
                   for r in res.findings.itertuples(index=False)])
        log_action(s, "validation_run", "validation_run", run.run_code, {"findings": len(res.findings), "overall": kr.overall}, username=triggered_by)
        return {"run_id": run.id, "run_code": run.run_code, "findings": len(res.findings), "records": len(res.records), "overall": kr.overall}


def list_runs(engine: Engine) -> pd.DataFrame:
    with engine.connect() as c:
        return pd.read_sql("SELECT id, run_code, started_at, triggered_by, status, record_count, finding_count, overall_score FROM validation_runs ORDER BY id DESC", c)
