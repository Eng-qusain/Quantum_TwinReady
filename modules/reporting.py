"""Engineering reports (Phase 6): eight reports, each built once as a neutral ``Report`` and rendered to Excel and PDF (see report_render.py).

Every report carries: title, generation date, dataset / import batch and scope, the validation rules and settings applied, summary KPIs,
detailed exceptions with record identifiers (record table, record ID, TAG) and recommended actions.
Reports only read data. Scope filters (field, facility, import batch, date range) are applied wherever the underlying data supports them and
the scope line of every report says exactly what was applied.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Callable

import pandas as pd
from sqlalchemy import Engine, text

import config
from database.connection import session_scope
from modules import dashboard_data as dd
from modules import digital_twin as dt
from modules import issue_manager as im
from modules import quality_engine as qe
from modules import reconciliation as rc
from modules import report_render as rr
from modules.validation_config import ValidationConfig
from services import data_normalization as dn
from services.audit_service import log_action
from services.settings_service import get_kpi_weights

log = logging.getLogger(__name__)
SEV_RANK = {s: i for i, s in enumerate(config.SEVERITIES)}


# ------------------------------------------------------------------ model
@dataclass
class Kpi:
    name: str
    value: object
    detail: str = ""
    fmt: str | None = None            # Excel number format; "0.0" marks a percentage-like value


@dataclass
class Section:
    name: str
    data: pd.DataFrame
    description: str = ""
    pdf_columns: list[str] | None = None
    pdf_max_rows: int | None = None
    sheet: bool = True                # Excel sheet?
    pdf: bool = True                  # PDF table?


@dataclass
class Report:
    key: str
    title: str
    subtitle: str
    generated_at: datetime
    generated_by: str
    dataset: str
    scope_text: str
    kpis: list[Kpi]
    rules: list[tuple[str, str, str]]          # (rule / setting, level, what it does)
    sections: list[Section]
    actions: pd.DataFrame                      # priority, records, action


@dataclass
class ReportScope:
    fields: list[str] = field(default_factory=list)
    facilities: list[str] = field(default_factory=list)
    batch_ids: list[int] = field(default_factory=list)
    date_from: date | None = None
    date_to: date | None = None
    week_ending: date | None = None            # weekly summary only

    @property
    def active(self) -> bool:
        return any([self.fields, self.facilities, self.batch_ids, self.date_from, self.date_to])


@dataclass
class ReportData:
    engine: Engine
    scope: ReportScope
    frames: dict[str, pd.DataFrame]
    cfg: ValidationConfig
    weights: dict[str, float]
    res: qe.EngineResult                       # full engine result
    fres: qe.EngineResult                      # scoped
    kr: object                                 # scoped KpiResult
    recon: pd.DataFrame                        # scoped exceptions incl. review columns
    recon_comparisons: list[str]
    twin: dt.TwinResult                        # scoped
    issues: pd.DataFrame                       # scoped
    batch_labels: dict[int, str]
    generated_at: datetime
    user: str
    as_of: date


def _in(df: pd.DataFrame, col: str, vals: list) -> pd.DataFrame:
    return df[df[col].isin(vals)] if vals and col in df else df


def load_report_data(engine: Engine, scope: ReportScope | None = None, user: str = "report.user", now: datetime | None = None) -> ReportData:
    scope = scope or ReportScope()
    now = now or datetime.now()
    frames = qe.load_frames(engine)
    with session_scope(engine) as s:
        cfg, weights, tws = ValidationConfig.from_session(s), get_kpi_weights(s), dt.TwinSettings.from_session(s)
    res = qe.run_engine(frames, cfg)
    fres = qe.apply_filters(res, qe.QualityFilters(fields=scope.fields, facilities=scope.facilities, batch_ids=scope.batch_ids, date_from=scope.date_from, date_to=scope.date_to))
    rcr = rc.reconcile(frames)
    ex = rc.review_status(rcr.exceptions, rc.load_reviews(engine))
    ex = _in(_in(ex, "field", scope.fields), "facility", scope.facilities).reset_index(drop=True)
    twin = dt.apply_filters(dt.assess(frames, tws, now.date()), scope.fields or None, scope.facilities or None)
    iss = im.issues_frame(engine)
    iss = _in(_in(iss, "field", scope.fields), "facility", scope.facilities)
    if scope.date_from is not None:
        iss = iss[iss["date_identified"] >= pd.Timestamp(scope.date_from)]
    if scope.date_to is not None:
        iss = iss[iss["date_identified"] <= pd.Timestamp(scope.date_to)]
    with engine.connect() as c:
        batches = pd.read_sql(text("SELECT id, batch_code FROM import_batches"), c)
    return ReportData(engine, scope, frames, cfg, weights, res, fres, qe.summarize(fres, weights), ex, rcr.comparisons_run, twin, iss.reset_index(drop=True),
                      dict(zip(batches["id"], batches["batch_code"])), now, user, now.date())


# ------------------------------------------------------------------ helpers
def _dataset_text(d: ReportData) -> str:
    n = len(d.fres.records)
    if d.scope.batch_ids:
        return f"Import batch(es): {', '.join(d.batch_labels.get(b, str(b)) for b in d.scope.batch_ids)} - {n:,} records"
    return f"All current records (all import batches) - {n:,} records across {d.res.records['dataset'].nunique()} registers (fictional sample data unless imported)"


def _scope_text(d: ReportData, honoured: str) -> str:
    s, parts = d.scope, []
    if s.fields: parts.append("Field: " + ", ".join(s.fields))
    if s.facilities: parts.append("Facility: " + ", ".join(s.facilities))
    if s.batch_ids: parts.append("Import batch: " + ", ".join(d.batch_labels.get(b, str(b)) for b in s.batch_ids))
    if s.date_from or s.date_to: parts.append(f"Dates: {s.date_from or 'start'} to {s.date_to or 'today'}")
    head = "; ".join(parts) if parts else "No filters (everything)"
    if s.batch_ids:
        head += " (an import batch limits each register to the records it loaded; the asset master list only contains records imported into it)"
    return f"{head}. Applied to this report: {honoured}."


def _rule_rows(cfg: ValidationConfig, prefixes: tuple[str, ...] | None = None) -> list[tuple[str, str, str]]:
    out = []
    for code, r in cfg.rules.items():
        if prefixes and not code.startswith(prefixes):
            continue
        out.append((f"{code} {r.name}", r.severity if r.enabled else "Disabled", f"[{r.category}] {r.description}"))
    return out


def _actions(rows: list[tuple[str, int, str]]) -> pd.DataFrame:
    df = pd.DataFrame(rows, columns=["priority", "records", "action"])
    return df.sort_values(["priority", "records"], ascending=[True, False]).reset_index(drop=True) if len(df) else df


def _top_actions(findings: pd.DataFrame, n: int = 8) -> pd.DataFrame:
    """One action per rule, worst severity first, with the number of distinct records affected."""
    if findings.empty:
        return _actions([])
    g = findings.assign(_k=findings["record_table"].astype(str) + "|" + findings["record_id"].astype(str)).groupby("rule_code")
    rows = []
    for code, f in g:
        sev = min(f["severity"], key=lambda s: SEV_RANK.get(s, 9))
        rows.append((SEV_RANK.get(sev, 9), config.PRIORITY_BY_SEVERITY.get(sev, "P4"), int(f["_k"].nunique()), f"{code} {f['issue_type'].iloc[0]}: {f['recommended_correction'].iloc[0]}"))
    rows.sort(key=lambda r: (r[0], -r[2]))
    return _actions([(p, c, a) for _, p, c, a in rows[:n]])


def _worst(sev: pd.Series) -> str | None:
    return min(sev, key=lambda s: SEV_RANK.get(s, 9)) if len(sev) else None


def _kpi_rows(kr) -> list[Kpi]:
    rows = [Kpi("Overall data quality score (%)", kr.overall, "Weighted mean of the five KPIs; weights: " + ", ".join(f"{k} {v:g}" for k, v in kr.weights_used.items()), "0.0")]
    for k in kr.kpis:
        rows.append(Kpi(f"{k.name} (%)", k.score, f"{k.numerator:,} of {k.denominator:,} OK, {k.failing:,} failing. {k.formula}", "0.0"))
    rows.append(Kpi("Records with a Critical or High finding", kr.records_with_critical_or_high, "Shown beside the score so a high percentage cannot hide serious problems"))
    return rows


def _findings_view(f: pd.DataFrame) -> pd.DataFrame:
    cols = ["record_table", "record_id", "tag", "rule_code", "issue_type", "category", "severity", "description", "recommended_correction", "validated_at"]
    return f[cols].rename(columns={"validated_at": "validated_at_utc"}).reset_index(drop=True)


def _rule_summary(d: ReportData, prefixes: tuple[str, ...]) -> pd.DataFrame:
    ev, f = d.fres.evaluated, d.fres.findings
    rows = []
    for code, r in d.cfg.rules.items():
        if not code.startswith(prefixes):
            continue
        checked = ev[ev["rule_code"] == code][["dataset", "record_id"]].drop_duplicates().shape[0]
        sub = f[f["rule_code"] == code]
        rows.append({"rule_code": code, "rule": r.name, "category": r.category, "severity": r.severity, "enabled": bool(r.enabled), "records_checked": checked,
                     "failing_records": int(sub[["record_table", "record_id"]].drop_duplicates().shape[0]), "findings": len(sub)})
    return pd.DataFrame(rows)


def _registers(d: ReportData) -> dict[str, pd.DataFrame]:
    """The detailed registers restricted to the scope (field, facility, import batch, created date)."""
    out = {}
    for ds, df in d.frames.items():
        if ds in ("doc_extracts", "_hierarchy") or df is None:
            continue
        x = _in(_in(df, "field", d.scope.fields), "facility", d.scope.facilities)
        x = _in(x, "import_batch_id", d.scope.batch_ids)
        if "created_at" in x and (d.scope.date_from or d.scope.date_to):
            dates = pd.to_datetime(x["created_at"], errors="coerce").dt.date
            if d.scope.date_from: x = x[dates >= d.scope.date_from]
            if d.scope.date_to: x = x[pd.to_datetime(x["created_at"], errors="coerce").dt.date <= d.scope.date_to]
        out[ds] = x
    return out


_ID_COLS = ("field_id", "facility_id", "area_id", "source_record_id", "import_batch_id", "is_fictional", "created_at", "updated_at")


# ------------------------------------------------------------------ 1. engineering asset register
def build_asset_register(d: ReportData) -> Report:
    regs = _registers(d)
    a = regs.get("assets", pd.DataFrame()).copy()
    f = d.fres.findings[d.fres.findings["record_table"] == "assets"]
    per = f.groupby("record_id").agg(findings=("rule_code", "size"), worst_severity=("severity", _worst))
    a = a.merge(per, left_on="id", right_index=True, how="left")
    a["findings"] = a["findings"].fillna(0).astype(int)
    a.insert(0, "record_table", "assets")
    a = a.rename(columns={"id": "record_id"})
    reg_cols = ["record_table", "record_id", "asset_tag", "asset_name", "category", "system", "discipline", "status", "field", "facility", "area", "findings", "worst_severity"]
    reg = a[[c for c in reg_cols if c in a]].sort_values(["category", "asset_tag"], na_position="last").reset_index(drop=True)
    bad = reg[reg["findings"] > 0].assign(_s=lambda x: x["worst_severity"].map(SEV_RANK)).sort_values(["_s", "asset_tag"]).drop(columns="_s")
    by_cat = reg.groupby("category", dropna=False).agg(assets=("record_id", "size"), with_findings=("findings", lambda s: int((s > 0).sum())),
                                                       critical_or_high=("worst_severity", lambda s: int(s.isin(["Critical", "High"]).sum()))).reset_index()
    kp = [Kpi("Assets in register", len(reg), "Records of the asset master list in scope"),
          Kpi("Assets with a TAG", sum(1 for t in reg["asset_tag"] if not dn.is_empty(t)), "Non-blank TAG")]
    kp += [Kpi(f"{c}", int(n), "Assets in this category") for c, n in reg["category"].fillna("Unspecified").value_counts().items()]
    kp += [Kpi("Assets with at least one finding", len(bad), "Any severity (validation engine)"), Kpi("Assets with a Critical or High finding", int(reg["worst_severity"].isin(["Critical", "High"]).sum()), "Priority for correction")]
    secs = [Section("Summary by category", by_cat, "Assets per category and how many carry findings."),
            Section("Asset register", reg, "Asset master list with the number and worst severity of validation findings.",
                    ["asset_tag", "asset_name", "category", "discipline", "status", "field", "facility", "findings", "worst_severity"], 400),
            Section("Assets with findings", bad, "Exceptions: assets with at least one finding, worst first.", ["record_id", "asset_tag", "category", "field", "facility", "findings", "worst_severity"], 120)]
    labels = {"wells": "Wells", "pipelines": "Pipelines", "equipment": "Equipment", "valves": "Valves", "instruments": "Instruments", "documents": "Documents", "model_objects": "Model objects"}
    for ds, name in labels.items():
        if ds in regs and len(regs[ds]):
            x = regs[ds].drop(columns=[c for c in _ID_COLS if c in regs[ds]]).rename(columns={"id": "record_id"})
            secs.append(Section(name, x, f"{name} register ({len(x):,} records); full detail in Excel only.", sheet=True, pdf=False))
    return Report("asset_register", "Engineering Asset Register", "Asset master list with data-quality status, and every detailed register (wells to model objects)", d.generated_at, d.user,
                  _dataset_text(d), _scope_text(d, "field, facility, import batch and date range to every register; findings are those of the scoped validation run"),
                  kp, _rule_rows(d.cfg), secs, _top_actions(f))


# ------------------------------------------------------------------ 2. TAG validation
def build_tag_validation(d: ReportData) -> Report:
    f = d.fres.findings
    tf = f[f["rule_code"].str.startswith("TAG-")]
    ts = qe.tag_summary(d.fres)
    summ = _rule_summary(d, ("TAG-",))
    dup = tf[tf["rule_code"] == "TAG-002"].copy()
    groups = pd.DataFrame(columns=["normalized_tag", "occurrences", "spellings", "records"])
    if len(dup):
        dup["_k"] = dup["tag"].map(dn.normalize_tag_key)
        groups = (dup.groupby("_k").agg(occurrences=("record_id", "size"), spellings=("tag", lambda s: ", ".join(sorted(set(map(str, s))))),
                                        records=("record_id", lambda s: ", ".join(map(str, sorted(set(s)))))).reset_index().rename(columns={"_k": "normalized_tag"})
                  .sort_values(["occurrences", "normalized_tag"], ascending=[False, True]))
    kp = [Kpi("Assets in scope", ts["total_assets"], "Asset records checked"), Kpi("Assets with a TAG", ts["total_tags"], "Non-blank TAG"),
          Kpi("Valid TAGs", ts["valid_tags"], "Assets with no TAG-001 to TAG-007 finding"), Kpi("Records with a duplicate TAG", ts["duplicate_tag_records"], "TAG-002 (after normalization)"),
          Kpi("TAG findings (all registers)", len(tf), "All TAG-xxx rules"), Kpi("Records with a TAG finding", int(tf[["record_table", "record_id"]].drop_duplicates().shape[0]), "Distinct records")]
    kp += [Kpi(f"{r.rule_code} {r.rule}: failing records", int(r.failing_records), f"of {int(r.records_checked):,} checked ({r.severity})") for r in summ.itertuples() if r.failing_records]
    rules = _rule_rows(d.cfg, ("TAG-",)) + [("TAG naming pattern", "Setting", d.cfg.tag_pattern), ("Accepted TAG prefixes", "Setting", ", ".join(f"{p} ({t})" for p, t in sorted(d.cfg.prefixes.items())))]
    return Report("tag_validation", "TAG Validation Report", "Engineering TAG validation against the configured naming rules (demonstration conventions, not an approved Waha standard)", d.generated_at, d.user,
                  _dataset_text(d), _scope_text(d, "field, facility, import batch and date range"), kp, rules,
                  [Section("Rule summary", summ, "Every TAG rule with records checked and failing (rules that find nothing are listed with 0).", ["rule_code", "rule", "severity", "enabled", "records_checked", "failing_records"]),
                   Section("TAG findings", _findings_view(tf), "Exceptions: one row per finding with record identifiers and the recommended correction.", ["record_table", "record_id", "tag", "rule_code", "severity", "description", "recommended_correction"], 200),
                   Section("Duplicate TAGs", groups, "TAGs used by more than one record (after normalization).")], _top_actions(tf))


# ------------------------------------------------------------------ 3. data quality assessment
def build_data_quality(d: ReportData) -> Report:
    kr, f = d.kr, d.fres.findings
    kpi_tbl = pd.DataFrame([{"kpi": k.name, "score_pct": k.score, "passed": k.numerator, "checked": k.denominator, "failing": k.failing, "weight": k.weight, "formula": k.formula} for k in kr.kpis])
    by = lambda col: dd.quality_by(d.fres, d.weights, col).rename(columns={"quality_score": "quality_score_pct"})
    fr = f.groupby(["rule_code", "issue_type", "category"]).agg(severity=("severity", _worst), findings=("record_id", "size"),
                                                                    records=("record_id", lambda s: s.nunique())).reset_index().assign(_s=lambda x: x["severity"].map(SEV_RANK)).sort_values(["_s", "findings"], ascending=[True, False]).drop(columns="_s")
    kp = _kpi_rows(kr) + [Kpi("Records assessed", len(d.fres.records), "Records in scope"), Kpi("Records with any finding", kr.records_with_any_finding, f"{len(f):,} findings in total")]
    return Report("data_quality", "Data Quality Assessment", "Five transparent KPIs (completeness, validity, uniqueness, consistency, referential integrity) and the findings behind them", d.generated_at, d.user,
                  _dataset_text(d), _scope_text(d, "field, facility, import batch and date range to every KPI"), kp, _rule_rows(d.cfg),
                  [Section("KPI summary", kpi_tbl, "KPI = records passing / records checked x 100. An empty denominator shows n/a, never 100 %.", ["kpi", "score_pct", "passed", "checked", "failing", "weight"]),
                   Section("Quality by field", by("field"), "Weighted overall score per field with the number of records carrying Critical/High findings."),
                   Section("Quality by discipline", by("discipline")), Section("Quality by register", by("dataset")),
                   Section("Findings by rule", fr, "Failures per rule, worst severity first.", ["rule_code", "issue_type", "category", "severity", "findings", "records"]),
                   Section("Findings", _findings_view(f), "Every finding (exceptions) with record identifiers.", ["record_table", "record_id", "tag", "rule_code", "severity", "description", "recommended_correction"], 150)],
                  _top_actions(f))


# ------------------------------------------------------------------ 4. reconciliation
def build_reconciliation(d: ReportData) -> Report:
    ex = d.recon
    cols = {"comparison": "comparison", "exception_type": "exception_type", "severity": "severity", "tag": "tag", "attribute": "attribute", "left_source": "register_source",
            "left_record_id": "register_record_id", "left_value": "register_value", "right_source": "source_document", "right_record_id": "source_record_id", "right_value": "source_value",
            "detail": "detail", "recommended_action": "recommended_action", "field": "field", "facility": "facility", "review_status": "review_status", "decision": "decision",
            "approved_value": "approved_value", "reviewed_by": "reviewed_by", "exception_key": "exception_key"}
    v = ex[[c for c in cols if c in ex]].rename(columns=cols).copy()
    rs = v["review_status"].value_counts() if len(v) else pd.Series(dtype=int)
    summ = v.groupby(["comparison", "exception_type"]).agg(exceptions=("tag", "size"), high=("severity", lambda s: int((s == "High").sum()))).reset_index() if len(v) else pd.DataFrame(columns=["comparison", "exception_type", "exceptions", "high"])
    reviewed = v[v["decision"].notna()] if "decision" in v else v.iloc[0:0]
    kp = [Kpi("Reconciliation exceptions", len(v), "Differences between a register and another source; nothing is overwritten"),
          *[Kpi(f"Severity {s}", int((v["severity"] == s).sum()), "Exceptions") for s in config.SEVERITIES if len(v) and (v["severity"] == s).any()],
          *[Kpi(f"Review status: {k}", int(n), "A reviewer records a decision and approved correction; registers are not changed") for k, n in rs.items()],
          Kpi("Comparisons run", len(d.recon_comparisons), "; ".join(d.recon_comparisons))]
    rules = [(name, "Comparison", "Records matched on the normalized TAG; a TAG occurring more than once is reported once as ambiguous and not compared.") for name in d.recon_comparisons]
    rules += [("Numeric tolerance", "Setting", f"Numbers are compared after unit conversion; differences under {config.RECON_TOLERANCE_PCT}% are not conflicts."),
              ("Decisions", "Setting", "Register is right / Source is right / Custom correction / Waived / Deferred; a review is flagged for re-review if the values later change.")]
    act = []
    if len(v):
        for (t, a), g in v.groupby(["exception_type", "recommended_action"]):
            sev = _worst(g["severity"])
            act.append((SEV_RANK.get(sev, 9), config.PRIORITY_BY_SEVERITY.get(sev, "P4"), len(g), f"{t}: {a}"))
    act.sort(key=lambda r: (r[0], -r[2]))
    return Report("reconciliation", "Engineering Reconciliation Report", "Register values and source values side by side; no value has been overwritten", d.generated_at, d.user,
                  f"All current registers and document extracts ({len(d.frames.get('doc_extracts', [])):,} extracts compared)", _scope_text(d, "field and facility; import batch and date range are not applicable to reconciliation"), kp, rules,
                  [Section("Summary", summ, "Exceptions by comparison and type."),
                   Section("Exceptions", v, "Side-by-side exceptions with record identifiers and review status.",
                           ["comparison", "exception_type", "severity", "tag", "attribute", "register_value", "source_value", "recommended_action", "review_status"], 150),
                   Section("Review decisions", reviewed, "Exceptions with a recorded decision and approved correction.", ["tag", "attribute", "decision", "approved_value", "reviewed_by"])],
                  _actions([(p, c, a) for _, p, c, a in act[:8]]))


# ------------------------------------------------------------------ 5. missing and duplicate data
def build_missing_duplicate(d: ReportData) -> Report:
    cells, rec, f = d.fres.cells, d.fres.records, d.fres.findings
    miss = cells[cells["filled"] < cells["required"]].merge(rec[["dataset", "record_id", "tag", "field", "facility"]], on=["dataset", "record_id"], how="left")
    miss = miss.assign(missing_count=miss["required"] - miss["filled"]).rename(columns={"dataset": "record_table"})[
        ["record_table", "record_id", "tag", "field", "facility", "required", "filled", "missing_count", "missing_fields"]].sort_values(["missing_count", "record_table"], ascending=[False, True]).reset_index(drop=True)
    ref = f[f["category"] == "Referential Integrity"]
    dtag = f[f["rule_code"] == "TAG-002"].copy()
    groups = pd.DataFrame(columns=["normalized_tag", "occurrences", "spellings", "records"])
    if len(dtag):
        dtag["_k"] = dtag["tag"].map(dn.normalize_tag_key)
        groups = (dtag.groupby("_k").agg(occurrences=("record_id", "size"), spellings=("tag", lambda s: ", ".join(sorted(set(map(str, s))))),
                                         records=("record_table", lambda s: ", ".join(sorted(set(s))))).reset_index().rename(columns={"_k": "normalized_tag"}).sort_values("occurrences", ascending=False))
    mo = _registers(d).get("model_objects", pd.DataFrame())
    dupid = pd.DataFrame(columns=["model_object_id", "occurrences", "tags"])
    if len(mo):
        g = mo[mo["model_object_id"].notna()].groupby("model_object_id").agg(occurrences=("id", "size"), tags=("equipment_tag", lambda s: ", ".join(map(str, s)))).reset_index()
        dupid = g[g["occurrences"] > 1]
    kp = [Kpi("Records missing a mandatory attribute", len(miss), "Records with at least one mandatory cell blank"), Kpi("Missing mandatory cells", int(miss["missing_count"].sum()) if len(miss) else 0, "Total blank mandatory cells"),
          Kpi("Records with a duplicate TAG", int(dtag[["record_table", "record_id"]].drop_duplicates().shape[0]), "TAG-002"), Kpi("Duplicate TAG groups", len(groups), "Distinct normalized TAGs used more than once"),
          Kpi("Duplicate model object IDs", len(dupid), "Model object IDs used by more than one object"), Kpi("Findings: missing or unmatched references", len(ref), "Documents, datasheets, 3D objects and relationships that do not exist")]
    rules = _rule_rows(d.cfg, ("ATT-", "REF-", "TWN-")) + [r for r in _rule_rows(d.cfg, ("TAG-001", "TAG-002", "TAG-008", "TAG-009"))]
    return Report("missing_duplicate", "Missing and Duplicate Data Report", "Blank mandatory attributes, duplicate TAGs and model IDs, and references that point at nothing", d.generated_at, d.user,
                  _dataset_text(d), _scope_text(d, "field, facility, import batch and date range"), kp, rules,
                  [Section("Missing attributes", miss, "Records with blank mandatory fields (which fields are mandatory is configurable).", ["record_table", "record_id", "tag", "field", "missing_count", "missing_fields"], 150),
                   Section("Missing or unmatched references", _findings_view(ref), "Referential integrity exceptions.", ["record_table", "record_id", "tag", "rule_code", "severity", "description", "recommended_correction"], 120),
                   Section("Duplicate TAGs", groups, "TAGs used by more than one record."), Section("Duplicate model IDs", dupid, "Model object IDs used more than once.")],
                  _top_actions(pd.concat([f[f["rule_code"].str.startswith(("ATT-", "REF-", "TWN-"))], dtag])))


# ------------------------------------------------------------------ 6. Digital Twin readiness
def build_twin_readiness(d: ReportData) -> Report:
    t = d.twin
    sm = t.summary
    a = t.assets.rename(columns={"asset_id": "record_id", "status": "readiness_status"}).assign(record_table="assets")
    acols = ["record_table", "record_id", "tag", "category", "field", "facility", "readiness_status", "score", "model_object_id", "model_object_status", "last_validation_date", "blockers", "warnings"]
    a = a[acols]
    o = t.objects[t.objects["state"].ne("Linked") | t.objects["duplicate_id"]].rename(columns={"id": "record_id"}).assign(record_table="model_objects")[
        ["record_table", "record_id", "model_object_id", "tag", "object_type", "state", "duplicate_id", "field", "facility"]]
    ck = t.checks[["subject", "record_table", "record_id", "tag", "model_object_id", "check_code", "check", "level", "description", "recommended_correction", "field", "facility"]]
    cs = dt.check_summary(t).drop(columns=["description"])
    kp = [Kpi("Overall readiness", sm["overall_status"], sm["reason"]), Kpi("Readiness score (0-100)", sm["score"], sm["formula"], "0.0"), Kpi("Assets assessed", sm["in_scope"], f"Categories in scope: {', '.join(t.settings.scope)}; {t.out_of_scope} asset(s) in other categories not assessed"),
          *[Kpi(s, sm["counts"][s], f"{sm['percent'][s]:.1f}% of assessed assets" if sm["percent"][s] is not None else "") for s in config.READINESS_STATUSES],
          Kpi("3D coverage (%)", sm["coverage_pct"], "Assessed assets with at least one model object carrying their TAG", "0.0"), Kpi("Model objects", sm["model_objects"], "Simulated 3D model object register"),
          Kpi("Model objects without asset record", sm["orphan_objects"], "TWN-002"), Kpi("Model objects with duplicate ID", sm["duplicate_id_objects"], "TWN-003")]
    rules = [(f"{c[0]} {c[1]}", t.settings.level(c[0]) if t.settings.enabled(c[0]) else "Disabled", c[4]) for c in dt.CHECKS]
    rules += [("Points per status", "Setting", ", ".join(f"{k} {v:g}" for k, v in t.settings.points.items())), ("Overall-status thresholds", "Setting", ", ".join(f"{k} {v:g}" for k, v in t.settings.thresholds.items())),
              ("Stale validation limit", "Setting", f"{t.settings.stale_days} days (assessed as of {t.as_of.isoformat()})"), ("Status precedence", "Rule", "Not Ready > Not Reviewed > Ready with Warnings > Ready")]
    act = []
    for code, g in ck.groupby("check_code"):
        lvl = g["level"].iloc[0]
        act.append(({"Blocker": 0, "Warning": 1}.get(lvl, 2), {"Blocker": "P2", "Warning": "P3"}.get(lvl, "P4"), int(g["record_id"].nunique()), f"{code} {g['check'].iloc[0]}: {g['recommended_correction'].iloc[0]}"))
    act.sort(key=lambda r: (r[0], -r[2]))
    return Report("twin_readiness", "Digital Twin Readiness Report", "DATA readiness only - not 3D visualization and not live operational integration; the 3D model object register is simulated", d.generated_at, d.user,
                  "Current asset register and simulated 3D model object register", _scope_text(d, "field and facility; import batch and date range are not applicable to readiness"), kp, rules,
                  [Section("Readiness by field", dt.breakdown(t, "field"), "Status counts and score per field."), Section("Readiness by category", dt.breakdown(t, "category")),
                   Section("Asset readiness", a, "One row per assessed asset with the blockers and warnings in words.", ["tag", "category", "field", "facility", "readiness_status", "score", "model_object_id", "blockers", "warnings"], 150),
                   Section("Findings", ck, "Every failed check with identifiers and recommended correction.", ["subject", "tag", "model_object_id", "check_code", "check", "level", "description", "recommended_correction"], 150),
                   Section("Model object link problems", o, "Objects without an asset record, without a TAG, or sharing an ID."),
                   Section("Check summary", cs, "Every check with its failing records (0 when nothing fails).", ["check_code", "check", "level", "enabled", "failing_records"])],
                  _actions([(p, c, a_) for _, p, c, a_ in act[:8]]))


# ------------------------------------------------------------------ 7. issue register
def build_issue_register(d: ReportData) -> Report:
    iss = d.issues
    stats = im.statistics(iss) if len(iss) else None
    cols = ["issue_code", "related_tag", "field", "facility", "discipline", "category", "description", "severity", "priority", "responsible_party", "date_identified", "target_date", "status",
            "proposed_correction", "approved_correction", "evidence", "closure_date", "reviewed_by", "overdue", "age_days", "source_type"]
    reg = iss[[c for c in cols if c in iss]].assign(record_table="data_quality_issues", record_id=iss["id"]) if len(iss) else pd.DataFrame(columns=cols)
    if len(iss):
        reg = reg[["record_table", "record_id", *cols]]
    summ = pd.concat([iss[c].fillna("Unassigned").value_counts().rename_axis("value").reset_index(name="issues").assign(dimension=n) for c, n in
                      (("status", "Status"), ("severity", "Severity"), ("category", "Category"), ("responsible_party", "Responsible party"))], ignore_index=True)[["dimension", "value", "issues"]] if len(iss) else pd.DataFrame(columns=["dimension", "value", "issues"])
    overdue = reg[reg["overdue"]] if len(reg) else reg
    with d.engine.connect() as c:
        h = pd.read_sql(text("SELECT i.issue_code, h.changed_at, h.changed_by, h.action, h.old_status, h.new_status, h.old_value, h.new_value, h.comment FROM issue_history h JOIN data_quality_issues i ON i.id = h.issue_id ORDER BY h.id"), c)
    h["changed_at"] = pd.to_datetime(h["changed_at"])
    h = h[h["issue_code"].isin(set(iss["issue_code"]))] if len(iss) else h.iloc[0:0]
    kp = [Kpi("Issues in scope", len(iss), "All statuses; issues and their history are never deleted")]
    if stats:
        kp += [Kpi("Open", stats["open"], "Not Closed or Rejected"), Kpi("Closed", stats["closed"], "Verified and closed"), Kpi("Rejected", stats["rejected"], "Rejected with a reason"), Kpi("Overdue", stats["overdue"], "Open and past the target correction date"),
               Kpi("Correction closure rate (%)", stats["closure_rate"], "Closed / (all issues - rejected) x 100", "0.0"), Kpi("Average days to close", stats["avg_days_to_close"], "Identified to closure date, closed issues", "0.0")]
    rules = [("Status workflow", "Rule", "; ".join(f"{a} -> {', '.join(b)}" for a, b in config.ISSUE_TRANSITIONS.items())),
             ("Assigning", "Rule", "Needs a responsible party."), ("Closing", "Rule", "Needs an approved correction, evidence and a verifier who is a different person from the assignee."),
             ("Rejecting / re-opening", "Rule", "Needs a reason."), ("Target correction time", "Setting", ", ".join(f"{p}: {n} days" for p, n in config.SLA_DAYS.items())),
             ("Priority from severity", "Setting", ", ".join(f"{s} -> {p}" for s, p in config.PRIORITY_BY_SEVERITY.items()))]
    act = []
    if stats:
        o = iss[~iss["status"].isin(config.CLOSED_STATUSES)]
        for p, n, txt in ((("P1", int(((o["priority"] == "P1")).sum()), "Resolve open P1 issues first (target 7 days)."), ("P2", int(o["overdue"].sum()), "Chase overdue issues: confirm owner and a new target date."),
                            ("P2", int((o["responsible_party"].isna()).sum()), "Assign a responsible party to unassigned open issues."), ("P3", int((o["status"] == "Pending Verification").sum()), "Verify issues awaiting verification so they can be closed."))):
            if n:
                act.append((p, n, txt))
    return Report("issue_register", "Data Issue Register", "Auditable data-quality issues with proposed and approved corrections, evidence and full history", d.generated_at, d.user,
                  "Issue register (all issues in scope)", _scope_text(d, "field, facility and date identified; import batch is not applicable to issues"), kp, rules,
                  [Section("Issue register", reg, "One row per issue.", ["issue_code", "related_tag", "field", "category", "severity", "priority", "responsible_party", "status", "target_date", "overdue", "approved_correction"], 150),
                   Section("Summary", summ, "Issues by status, severity, category and responsible party."), Section("Overdue issues", overdue, "Open issues past their target date.", ["issue_code", "related_tag", "severity", "responsible_party", "target_date", "age_days"], 100),
                   Section("Issue history", h, "Complete audit trail (Excel only).", sheet=True, pdf=False)], _actions(act))


# ------------------------------------------------------------------ 8. weekly summary
def build_weekly_summary(d: ReportData) -> Report:
    end = d.scope.week_ending or d.as_of
    start = end - timedelta(days=6)
    t0, t1 = pd.Timestamp(start), pd.Timestamp(end) + pd.Timedelta(days=1)
    iss, kr, f = d.issues, d.kr, d.fres.findings
    opened = iss[(iss["date_identified"] >= t0) & (iss["date_identified"] < t1)] if len(iss) else iss
    closed = iss[(iss["status"] == "Closed") & (iss["closure_date"] >= t0) & (iss["closure_date"] < t1)] if len(iss) else iss
    runs = qe.list_runs(d.engine)
    runs["started_at"] = dd.to_local(runs["started_at"])
    prev = runs[runs["started_at"] < t0].head(1)
    delta = None if prev.empty or kr.overall is None else round(kr.overall - float(prev["overall_score"].iloc[0]), 2)
    stats = im.statistics(iss) if len(iss) else {"open": 0, "overdue": 0, "closure_rate": None}
    ex = d.recon
    tw = d.twin.summary
    twruns = dd.readiness_trend(d.engine)
    kp = [Kpi("Week", f"{start.isoformat()} to {end.isoformat()}", "Seven local days ending on the chosen date"),
          Kpi("Overall data quality score (%)", kr.overall, "Current weighted score of the scoped data", "0.0"),
          Kpi("Change vs last saved run before this week (points)", delta, "n/a when no validation run was saved before the week started" if delta is None else f"Compared with run {prev['run_code'].iloc[0]}", "0.0"),
          Kpi("Records with a Critical or High finding", kr.records_with_critical_or_high, "Current"), Kpi("Findings (current)", len(f), f"{kr.records_with_any_finding:,} records affected"),
          Kpi("Issues opened this week", len(opened), "Date identified within the week"), Kpi("Issues closed this week", len(closed), "Closure date within the week"),
          Kpi("Open issues now", stats["open"], f"{stats['overdue']} overdue"), Kpi("Correction closure rate (%)", stats["closure_rate"], "Cumulative, all issues in scope", "0.0"),
          Kpi("Reconciliation exceptions", len(ex), f"{int((ex['review_status'] == 'Not reviewed').sum()) if len(ex) and 'review_status' in ex else 0} not yet reviewed"),
          Kpi("Digital Twin readiness", tw["overall_status"], f"Score {tw['score']:.1f}; {tw['counts']['Not Ready']} assets Not Ready" if tw["score"] is not None else tw["reason"]),
          Kpi("Validation runs saved this week", int(((runs["started_at"] >= t0) & (runs["started_at"] < t1)).sum()), "Saved runs feed the dashboard trend"),
          Kpi("Readiness runs saved this week", int(((twruns["started_at"] >= t0) & (twruns["started_at"] < t1)).sum()) if len(twruns) else 0, "")]
    top = f.groupby(["rule_code", "issue_type"]).agg(severity=("severity", _worst), findings=("record_id", "size")).reset_index().sort_values("findings", ascending=False).head(10)
    iv = lambda x: x[["issue_code", "related_tag", "category", "severity", "priority", "responsible_party", "status", "date_identified", "closure_date"]].assign(record_table="data_quality_issues", record_id=x["id"]) if len(x) else pd.DataFrame(columns=["issue_code"])
    kpi_tbl = pd.DataFrame([{"kpi": k.name, "score_pct": k.score, "failing": k.failing} for k in kr.kpis])
    acts = _top_actions(f, 5)
    if stats["overdue"]:
        acts = _actions([*acts.itertuples(index=False, name=None), ("P2", int(stats["overdue"]), "Chase overdue issues: confirm owner and a new target date.")])
    rules = [("KPI weights", "Setting", ", ".join(f"{k} {v:g}" for k, v in d.weights.items())), ("Week", "Setting", f"{start.isoformat()} to {end.isoformat()}"),
             ("Validation rules", "Setting", f"{sum(r.enabled for r in d.cfg.rules.values())} of {len(d.cfg.rules)} rules enabled (see the Data Quality Assessment report for each rule)")]
    return Report("weekly_summary", "Weekly Data Quality Summary", f"Week {start.isoformat()} to {end.isoformat()}: where quality stands, what changed and what needs attention", d.generated_at, d.user,
                  _dataset_text(d), _scope_text(d, "field, facility, import batch (quality figures) and issue dates"), kp, rules,
                  [Section("KPI snapshot", kpi_tbl, "Current KPI scores of the scoped data."), Section("Top findings", top, "Ten most frequent rules.", ["rule_code", "issue_type", "severity", "findings"]),
                   Section("Issues opened", iv(opened), "Issues identified this week."), Section("Issues closed", iv(closed), "Issues closed this week."),
                   Section("Validation runs", runs.head(12).rename(columns={"id": "record_id", "started_at": "started_at_local"}), "Most recent saved validation runs, in local time (the dashboard trend is drawn from these).", ["run_code", "started_at_local", "triggered_by", "record_count", "finding_count", "overall_score"])], acts)


# ------------------------------------------------------------------ registry and entry points
REPORTS: dict[str, tuple[str, Callable[[ReportData], Report], str]] = {
    "asset_register": ("Engineering Asset Register", build_asset_register, "Asset master list with findings, plus every detailed register"),
    "tag_validation": ("TAG Validation Report", build_tag_validation, "TAG rules, findings and duplicate TAG groups"),
    "data_quality": ("Data Quality Assessment", build_data_quality, "Five KPIs, quality by field / discipline / register, all findings"),
    "reconciliation": ("Engineering Reconciliation Report", build_reconciliation, "Side-by-side exceptions and review decisions"),
    "missing_duplicate": ("Missing and Duplicate Data Report", build_missing_duplicate, "Blank mandatory attributes, duplicates, broken references"),
    "twin_readiness": ("Digital Twin Readiness Report", build_twin_readiness, "Readiness statuses, score, findings and model-object link problems"),
    "issue_register": ("Data Issue Register", build_issue_register, "All issues with corrections, evidence and history"),
    "weekly_summary": ("Weekly Data Quality Summary", build_weekly_summary, "This week's quality, issues and readiness at a glance"),
}


def build_report(key: str, data: ReportData) -> Report:
    if key not in REPORTS:
        raise ValueError(f"Unknown report '{key}'. Choose one of: {', '.join(REPORTS)}")
    return REPORTS[key][1](data)


def file_stem(report: Report) -> str:
    return f"TwinReady_{report.key}_{report.generated_at:%Y%m%d_%H%M}"


def render(report: Report, fmt: str) -> bytes:
    if fmt == "xlsx":
        return rr.to_xlsx(report)
    if fmt == "pdf":
        return rr.to_pdf(report)
    raise ValueError("Format must be 'xlsx' or 'pdf'")


def log_generated(engine: Engine, report: Report, fmt: str, size: int, user: str) -> None:
    with session_scope(engine) as s:
        log_action(s, "report_generated", "report", report.key, {"format": fmt, "bytes": size, "scope": report.scope_text, "dataset": report.dataset}, username=user)


def generate(engine: Engine, key: str, fmt: str, scope: ReportScope | None = None, user: str = "report.user", data: ReportData | None = None) -> tuple[Report, bytes]:
    """Build one report and render it; the generation is written to the audit log. Pass ``data`` to reuse one load for several reports."""
    d = data or load_report_data(engine, scope, user)
    rep = build_report(key, d)
    blob = render(rep, fmt)
    log_generated(engine, rep, fmt, len(blob), user)
    return rep, blob
