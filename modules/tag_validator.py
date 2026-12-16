"""Configurable engineering TAG validation (rules TAG-001 .. TAG-013).

Every rule function takes a ``Context`` and returns ``(evaluated, findings)`` where *evaluated* is the set of
``(dataset, record_id)`` pairs the rule actually checked (the denominator for KPIs) and *findings* are the failures.
Rules never modify data; they only report.
"""
from __future__ import annotations

import re

from modules.column_mapper import TAG_FIELD
from modules.validation_config import DOMAIN_DATASETS, RELATIONS, REGISTER_DATASETS, Context, name_field, type_field
from services import data_normalization as dn

TAG_DS = REGISTER_DATASETS + ["model_objects"]
_OK_CHARS = re.compile(r"[^A-Za-z0-9\-]")


def canonical_tag(tag) -> str | None:
    """Canonical spelling used for comparison/recommendations: trimmed, upper-case, single hyphen between letters and digits."""
    if dn.is_empty(tag):
        return None
    s = re.sub(r"[\s_./]+", "-", str(tag).strip().upper())
    s = re.sub(r"-{2,}", "-", s).strip("-")
    m = re.match(r"^([A-Z]{1,5})-?(\d+[A-Z]?)$", s)
    return f"{m.group(1)}-{m.group(2)}" if m else s


def tag_prefix(canon: str | None) -> str | None:
    m = re.match(r"^([A-Z]+)-\d", canon or "")
    return m.group(1) if m else None


def _tag(ds: str, r: dict):
    return r.get(TAG_FIELD[ds])


def _loop(ctx: Context, datasets):
    for ds in datasets:
        for r in ctx.records(ds):
            yield ds, r


# ---------------------------------------------------------------- rules
def rule_tag_001(ctx: Context):
    ev, out = set(), []
    for ds, r in _loop(ctx, TAG_DS):
        ev.add((ds, r["id"]))
        if dn.is_empty(_tag(ds, r)):
            out.append(ctx.finding("TAG-001", ds, r, "TAG is missing.", "Obtain the TAG from the P&ID / equipment list and populate it."))
    return ev, out


def rule_tag_002(ctx: Context):
    ev, out = set(), []
    groups: dict[str, list[int]] = {}
    for r in ctx.records("assets"):
        k = dn.normalize_tag_key(r.get("asset_tag"))
        if k:
            groups.setdefault(k, []).append(r["id"])
    for r in ctx.records("assets"):
        k = dn.normalize_tag_key(r.get("asset_tag"))
        if not k:
            continue
        ev.add(("assets", r["id"]))
        if len(groups[k]) > 1:
            out.append(ctx.finding("TAG-002", "assets", r, f"TAG '{r['asset_tag']}' appears {len(groups[k])} times in the asset register (compared after normalization).",
                                   "Keep one record per physical asset; assign a unique TAG or merge the duplicate after checking the P&ID."))
    for ds in DOMAIN_DATASETS:
        for r in ctx.records(ds):
            k = dn.normalize_tag_key(_tag(ds, r))
            if not k:
                continue
            ev.add((ds, r["id"]))
            where = ctx.domain_index.get(k, [])
            if len(where) > 1:
                others = ", ".join(f"{d} #{i}" for d, i in where if (d, i) != (ds, r["id"]))[:160]
                out.append(ctx.finding("TAG-002", ds, r, f"TAG '{_tag(ds, r)}' is used by {len(where)} records (also: {others}); compared after normalization.",
                                       "Verify against the P&ID which record owns this TAG and assign a unique TAG to the other(s)."))
    return ev, out


def rule_tag_003(ctx: Context):
    ev, out = set(), []
    for ds, r in _loop(ctx, TAG_DS):
        t = _tag(ds, r)
        if dn.is_empty(t):
            continue
        ev.add((ds, r["id"]))
        bad = sorted(set(_OK_CHARS.findall(str(t).strip())))
        if bad:
            out.append(ctx.finding("TAG-003", ds, r, f"TAG '{t}' contains invalid character(s): {' '.join(repr(c) for c in bad)}.",
                                   f"Remove or replace the invalid characters (suggested: '{canonical_tag(t)}')."))
    return ev, out


def rule_tag_004(ctx: Context):
    ev, out = set(), []
    for ds, r in _loop(ctx, TAG_DS):
        t = _tag(ds, r)
        if dn.is_empty(t):
            continue
        ev.add((ds, r["id"]))
        if str(t) != str(t).strip():
            out.append(ctx.finding("TAG-004", ds, r, f"TAG {t!r} has leading or trailing whitespace.", f"Trim the TAG to '{str(t).strip()}'."))
    return ev, out


def rule_tag_005(ctx: Context):
    import re as _re
    pat = _re.compile(ctx.cfg.tag_pattern)
    ev, out = set(), []
    for ds, r in _loop(ctx, TAG_DS):
        t = _tag(ds, r)
        if dn.is_empty(t):
            continue
        ev.add((ds, r["id"]))
        c = canonical_tag(t)
        if not pat.match(c):
            out.append(ctx.finding("TAG-005", ds, r, f"TAG '{str(t).strip()}' does not match the naming pattern {ctx.cfg.tag_pattern}.",
                                   "Rename the TAG to follow PREFIX-NNN (see Configuration > Validation rules)."))
    return ev, out


def rule_tag_006(ctx: Context):
    ev, out = set(), []
    for ds, r in _loop(ctx, TAG_DS):
        p = tag_prefix(canonical_tag(_tag(ds, r)))
        if not p:
            continue
        ev.add((ds, r["id"]))
        if p not in ctx.cfg.prefixes:
            out.append(ctx.finding("TAG-006", ds, r, f"TAG prefix '{p}' is not in the configured prefix list.",
                                   "Correct the prefix, or add it under Configuration if it is a valid class."))
    return ev, out


def rule_tag_007(ctx: Context):
    import re as _re
    pat = _re.compile(ctx.cfg.tag_pattern)
    ev, out = set(), []
    for ds, r in _loop(ctx, TAG_DS):
        t = _tag(ds, r)
        if dn.is_empty(t):
            continue
        c = canonical_tag(t)
        if not pat.match(c):
            continue
        ev.add((ds, r["id"]))
        if str(t).strip() != c:
            out.append(ctx.finding("TAG-007", ds, r, f"TAG is written as '{str(t).strip()}' but the canonical form is '{c}'.", f"Rename to '{c}' for a consistent convention."))
    return ev, out


def rule_tag_008(ctx: Context):
    ev, out = set(), []
    for ds in ["assets", "wells", "equipment", "valves", "instruments", "documents", "model_objects"]:
        f = type_field(ds)
        for r in ctx.records(ds):
            ev.add((ds, r["id"]))
            if dn.is_empty(r.get(f)):
                out.append(ctx.finding("TAG-008", ds, r, f"Functional class / type ({f}) is missing.", "Populate the type from the datasheet or P&ID."))
    return ev, out


def rule_tag_009(ctx: Context):
    ev, out = set(), []
    for ds in ["assets", "wells", "equipment", "documents", "model_objects"]:
        f = name_field(ds)
        for r in ctx.records(ds):
            ev.add((ds, r["id"]))
            if dn.is_empty(r.get(f)):
                out.append(ctx.finding("TAG-009", ds, r, f"Description / name ({f}) is missing.", "Add the equipment description from the datasheet or equipment list."))
    return ev, out


def rule_tag_010(ctx: Context):
    ev, out = set(), []
    for ds, allowed in ctx.cfg.type_lists.items():
        f = type_field(ds)
        if not f:
            continue
        for r in ctx.records(ds):
            v = r.get(f)
            if dn.is_empty(v):
                continue
            ev.add((ds, r["id"]))
            if str(v).strip() not in allowed:
                out.append(ctx.finding("TAG-010", ds, r, f"{f} '{v}' is not in the configured list.", f"Use one of: {', '.join(allowed)}."))
    return ev, out


def rule_tag_011(ctx: Context):
    ev, out = set(), []
    need_full = set(REGISTER_DATASETS)
    for ds in REGISTER_DATASETS + ["documents", "model_objects"]:
        for r in ctx.records(ds):
            ev.add((ds, r["id"]))
            probs = []
            if r.get("field_id") is None:
                probs.append("field is missing or not in the hierarchy")
            elif ds in need_full:
                if r.get("facility_id") is None:
                    probs.append("facility is missing or not in the hierarchy")
                elif ctx.fac_ok is not None and (r["field_id"], r["facility_id"]) not in ctx.fac_ok:
                    probs.append("facility does not belong to the stated field")
                if r.get("area_id") is None:
                    probs.append("area is missing or not in the hierarchy")
                elif ctx.area_ok is not None and r.get("facility_id") is not None and (r["facility_id"], r["area_id"]) not in ctx.area_ok:
                    probs.append("area does not belong to the stated facility")
            if probs:
                out.append(ctx.finding("TAG-011", ds, r, "Invalid location assignment: " + "; ".join(probs) + ".", "Assign a valid field / facility / area from the configured hierarchy."))
    return ev, out


def _target_keys(ctx: Context, target: str):
    keys: dict[str, list[dict]] = {}
    exact = set()
    for r in ctx.records(target):
        t = _tag(target, r)
        k = dn.normalize_tag_key(t)
        if k:
            keys.setdefault(k, []).append(r)
            exact.add(str(t))
    return keys, exact


def rule_tag_012(ctx: Context):
    ev, out = set(), []
    cache: dict[str, tuple] = {}
    for src, col, tgt in RELATIONS:
        keys, _ = cache.setdefault(tgt, _target_keys(ctx, tgt))
        for r in ctx.records(src):
            ref = r.get(col)
            if dn.is_empty(ref):
                continue
            ev.add((src, r["id"]))
            if dn.normalize_tag_key(ref) not in keys:
                out.append(ctx.finding("TAG-012", src, r, f"{col} '{ref}' does not exist in the {tgt} register.",
                                       f"Correct the reference to an existing {tgt} TAG or create the missing record."))
    return ev, out


def rule_tag_013(ctx: Context):
    ev, out = set(), []
    for ds, mapping in ctx.cfg.prefix_types.items():
        f = type_field(ds)
        for r in ctx.records(ds):
            p = tag_prefix(canonical_tag(_tag(ds, r)))
            v = r.get(f)
            if p not in mapping or dn.is_empty(v):
                continue
            ev.add((ds, r["id"]))
            if str(v).strip() not in mapping[p]:
                out.append(ctx.finding("TAG-013", ds, r, f"TAG prefix '{p}' implies {' / '.join(mapping[p])} but the record type is '{v}'.",
                                       "Check the P&ID: either the TAG or the recorded type is wrong."))
    return ev, out


TAG_RULES = {"TAG-001": rule_tag_001, "TAG-002": rule_tag_002, "TAG-003": rule_tag_003, "TAG-004": rule_tag_004, "TAG-005": rule_tag_005,
             "TAG-006": rule_tag_006, "TAG-007": rule_tag_007, "TAG-008": rule_tag_008, "TAG-009": rule_tag_009, "TAG-010": rule_tag_010,
             "TAG-011": rule_tag_011, "TAG-012": rule_tag_012, "TAG-013": rule_tag_013}
