"""Transparent KPI formulas and weighted overall score.

Completeness  = populated mandatory cells / required mandatory cells                    (cell level)
Validity      = records evaluated by validity rules WITHOUT a failure / records evaluated   (record level)
Uniqueness    = records evaluated by uniqueness rules WITHOUT a failure / records evaluated (record level)
Consistency   = records evaluated by consistency rules WITHOUT a failure / records evaluated (record level)
Referential Integrity = records with references that resolve / records with references   (record level)

A KPI is 'not applicable' (None) when nothing was evaluated. The overall score is the weighted mean of the applicable KPIs
(weights re-normalised over the applicable ones). The failing-record counts are always reported next to the percentages so
that problems are never averaged away.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

import config

FORMULAS = {
    "Completeness": "populated mandatory cells / required mandatory cells x 100",
    "Validity": "(records checked by validity rules - records failing any validity rule) / records checked x 100",
    "Uniqueness": "(records checked for duplicates - records involved in a duplicate) / records checked x 100",
    "Consistency": "(records checked by consistency rules - records failing any) / records checked x 100",
    "Referential Integrity": "(records with references - records with a broken/unknown reference) / records with references x 100",
}
UNITS = {"Completeness": "cells", "Validity": "records", "Uniqueness": "records", "Consistency": "records", "Referential Integrity": "records"}


@dataclass
class KPI:
    name: str
    score: float | None
    numerator: int
    denominator: int
    failing: int
    formula: str
    unit: str
    weight: float = 0.0


@dataclass
class KpiResult:
    kpis: list[KPI]
    overall: float | None
    weights_used: dict[str, float] = field(default_factory=dict)
    records_with_critical_or_high: int = 0
    records_with_any_finding: int = 0
    total_records: int = 0

    def as_dict(self) -> dict:
        return {"overall": self.overall, "kpis": {k.name: {"score": k.score, "numerator": k.numerator, "denominator": k.denominator,
                                                            "failing": k.failing, "weight": k.weight} for k in self.kpis}}


def validate_weights(weights: dict[str, float]) -> dict[str, float]:
    out = {}
    for k in config.KPI_NAMES:
        w = float(weights.get(k, 0))
        if w < 0:
            raise ValueError(f"Weight for {k} must not be negative")
        out[k] = w
    if sum(out.values()) <= 0:
        raise ValueError("At least one KPI weight must be greater than zero")
    return out


def normalize_weights(weights: dict[str, float], applicable: set[str]) -> dict[str, float]:
    """Re-normalise weights over the applicable KPIs so they sum to 1."""
    w = validate_weights(weights)
    sub = {k: v for k, v in w.items() if k in applicable}
    total = sum(sub.values())
    return {k: v / total for k, v in sub.items()} if total > 0 else {}


def _keys(df: pd.DataFrame) -> set[tuple]:
    """(dataset, record_id) pairs; accepts either a 'dataset' or a 'record_table' column."""
    if not len(df):
        return set()
    col = "dataset" if "dataset" in df.columns else "record_table"
    return set(zip(df[col], df["record_id"]))


def compute_kpis(evaluated: pd.DataFrame, findings: pd.DataFrame, cells: pd.DataFrame, weights: dict[str, float],
                 total_records: int = 0) -> KpiResult:
    kpis: list[KPI] = []
    for name in config.KPI_NAMES:
        if name == "Completeness":
            req, filled = int(cells["required"].sum()) if len(cells) else 0, int(cells["filled"].sum()) if len(cells) else 0
            incomplete = int((cells["filled"] < cells["required"]).sum()) if len(cells) else 0
            score = round(100 * filled / req, 4) if req else None
            kpis.append(KPI(name, score, filled, req, incomplete, FORMULAS[name], UNITS[name]))
            continue
        ev = _keys(evaluated[evaluated["category"] == name]) if len(evaluated) else set()
        fl = _keys(findings[findings["category"] == name]) if len(findings) else set()
        ev |= fl
        score = round(100 * (len(ev) - len(fl)) / len(ev), 4) if ev else None
        kpis.append(KPI(name, score, len(ev) - len(fl), len(ev), len(fl), FORMULAS[name], UNITS[name]))
    applicable = {k.name for k in kpis if k.score is not None}
    wn = normalize_weights(weights, applicable)
    overall = round(sum(k.score * wn.get(k.name, 0) for k in kpis if k.score is not None), 4) if wn else None
    for k in kpis:
        k.weight = wn.get(k.name, 0.0)
    high = findings[findings["severity"].isin(["Critical", "High"])] if len(findings) else findings
    return KpiResult(kpis, overall, wn, len(_keys(high)), len(_keys(findings)), total_records)


def status_band(score: float | None) -> str:
    if score is None:
        return "Not assessed"
    return "Good" if score >= 95 else "Acceptable" if score >= 85 else "Needs improvement" if score >= 70 else "Poor"
