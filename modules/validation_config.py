"""Validation configuration (rule settings loaded from the database) and the shared evaluation context."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

import config
from database.models import ValidationRule
from database.schema import DEFAULT_RULES
from modules.column_mapper import NAME_FIELD, TAG_FIELD, TYPE_FIELD
from services import data_normalization as dn

DOMAIN_DATASETS = ["wells", "pipelines", "equipment", "valves", "instruments"]
REGISTER_DATASETS = ["assets"] + DOMAIN_DATASETS
ALL_DATASETS = REGISTER_DATASETS + ["documents", "model_objects"]
# (source dataset, reference column, target dataset)
RELATIONS = [("wells", "associated_flowline", "pipelines"), ("pipelines", "from_equipment", "equipment"),
             ("pipelines", "to_equipment", "equipment"), ("valves", "associated_line_tag", "pipelines"),
             ("instruments", "associated_equipment_tag", "equipment"), ("instruments", "associated_line_tag", "pipelines")]


@dataclass
class RuleSetting:
    code: str
    name: str
    category: str
    severity: str
    enabled: bool = True
    params: dict[str, Any] = field(default_factory=dict)
    description: str = ""


@dataclass
class ValidationConfig:
    rules: dict[str, RuleSetting]

    @classmethod
    def default(cls) -> "ValidationConfig":
        return cls({c: RuleSetting(c, n, cat, sev, True, dict(p), d) for c, n, cat, sev, d, p in DEFAULT_RULES})

    @classmethod
    def from_session(cls, session: Session) -> "ValidationConfig":
        cfg = cls.default()
        for r in session.scalars(select(ValidationRule)):
            base = cfg.rules.get(r.rule_code)
            params = dict(r.params or {})
            if base:
                params = {**base.params, **params}
            cfg.rules[r.rule_code] = RuleSetting(r.rule_code, r.name, r.category, r.severity, bool(r.enabled), params, r.description or "")
        return cfg

    def enabled(self, code: str) -> bool:
        return code in self.rules and self.rules[code].enabled

    def severity(self, code: str) -> str:
        return self.rules[code].severity

    def category(self, code: str) -> str:
        return self.rules[code].category

    @property
    def tag_pattern(self) -> str:
        return self.rules["TAG-005"].params.get("pattern") or config.DEFAULT_TAG_PATTERN

    @property
    def prefixes(self) -> dict[str, str]:
        return self.rules["TAG-006"].params.get("prefixes") or config.DEFAULT_TAG_PREFIXES

    @property
    def mandatory(self) -> dict[str, list[str]]:
        return self.rules["ATT-004"].params.get("mandatory") or config.MANDATORY_FIELDS

    @property
    def conditional(self) -> dict:
        p = self.rules["ATT-004"].params
        return p["conditional"] if "conditional" in p else config.CONDITIONAL_MANDATORY

    @property
    def prefix_types(self) -> dict[str, dict[str, list[str]]]:
        return self.rules["TAG-013"].params.get("map") or config.PREFIX_TYPE_MAP

    @property
    def type_lists(self) -> dict[str, list[str]]:
        return self.rules["TAG-010"].params.get("types") or config.TYPE_LISTS

    def snapshot(self) -> dict:
        return {"rules": {c: {"enabled": r.enabled, "severity": r.severity} for c, r in self.rules.items()},
                "tag_pattern": self.tag_pattern, "prefixes": sorted(self.prefixes)}


class Context:
    """Frames + indexes shared by all rules (built once per run)."""

    def __init__(self, frames: dict[str, pd.DataFrame], cfg: ValidationConfig):
        self.cfg = cfg
        self.frames = frames
        self._records: dict[str, list[dict]] = {}
        self.domain_index: dict[str, list[tuple[str, int]]] = {}
        for ds in DOMAIN_DATASETS:
            for r in self.records(ds):
                k = dn.normalize_tag_key(r.get(TAG_FIELD[ds]))
                if k:
                    self.domain_index.setdefault(k, []).append((ds, r["id"]))
        self.asset_keys = {k for k in (dn.normalize_tag_key(r.get("asset_tag")) for r in self.records("assets")) if k}
        self.doc_types: dict[str, str | None] = {}
        for r in self.records("documents"):
            n = r.get("document_number")
            if not dn.is_empty(n):
                self.doc_types[str(n).strip().upper()] = r.get("document_type")
        self.model_ids = {str(r["model_object_id"]).strip().upper() for r in self.records("model_objects") if not dn.is_empty(r.get("model_object_id"))}
        h = frames.get("_hierarchy")
        self.fac_ok = set(zip(h["field_id"], h["facility_id"])) if h is not None and len(h) else None
        self.area_ok = set(zip(h["facility_id"], h["area_id"])) if h is not None and len(h) else None

    def records(self, ds: str) -> list[dict]:
        if ds not in self._records:
            df = self.frames.get(ds)
            if df is None or df.empty:
                self._records[ds] = []
            else:
                self._records[ds] = df.astype(object).where(df.notna(), None).to_dict("records")
        return self._records[ds]

    def finding(self, code: str, ds: str, rec: dict, description: str, recommendation: str, tag: str | None = None) -> dict:
        r = self.cfg.rules[code]
        tf = TAG_FIELD.get(ds)
        return {"record_table": ds, "record_id": rec["id"], "tag": tag if tag is not None else (rec.get(tf) if tf else None),
                "rule_code": code, "issue_type": r.name, "category": r.category, "severity": r.severity,
                "description": description, "recommended_correction": recommendation}


def type_field(ds: str) -> str | None:
    return {**TYPE_FIELD, "pipelines": None}.get(ds)


def name_field(ds: str) -> str | None:
    return NAME_FIELD.get(ds)
