"""Engineering data reconciliation: compare the registers with other sources and report exceptions side by side.

Nothing here modifies any register. Differences are reported as *exceptions*; a reviewer records a decision / approved correction
(``save_review``) and an issue can be raised from any exception (``issue_manager.issues_from_exceptions``).

Comparisons
  equipment_datasheet  Equipment Register vs Equipment Datasheets   (document extracts, source 'Equipment Datasheet')
  pipeline_linelist    Pipeline Register vs Line List               (document extracts, source 'Line List')
  equipment_pid        Equipment Register vs P&ID                   (document extracts, source 'P&ID Tag List', class Equipment)
  instrument_pid       Instrument Index vs P&ID                     (document extracts, source 'P&ID Tag List', class Instrument)
  asset_3d             Asset Register vs 3D Model Objects
  asset_registers      Asset Register vs Detailed Registers (wells, pipelines, equipment, valves, instruments)

Records are matched on the normalized TAG (case, spaces, hyphens and underscores ignored). A TAG that occurs more than once on either side is
reported once as 'Duplicate TAG (ambiguous match)' and its attributes are not compared, to avoid guessing which record is meant.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field

import pandas as pd
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

import config
from database import models as m
from services import data_normalization as dn
from services import unit_conversion as uc
from services.audit_service import log_action

COMPARISONS = {
    "equipment_datasheet": "Equipment Register vs Equipment Datasheets",
    "pipeline_linelist": "Pipeline Register vs Line List",
    "equipment_pid": "Equipment Register vs P&ID",
    "instrument_pid": "Instrument Index vs P&ID",
    "asset_3d": "Asset Register vs 3D Model Objects",
    "asset_registers": "Asset Register vs Detailed Registers",
}
COMPARISON_DISCIPLINE = {"equipment_datasheet": "Mechanical", "pipeline_linelist": "Piping", "equipment_pid": "Process", "instrument_pid": "Instrumentation",
                         "asset_3d": "Plant Design", "asset_registers": "Asset Data"}
ACTIONS = {
    "Missing record": "Confirm the item exists (P&ID/field check) and add the missing record, or remove the stale reference.",
    "Unmatched TAG": "Check whether the TAG was renamed or mistyped in one source; align both sources to the approved TAG.",
    "Duplicate TAG (ambiguous match)": "Resolve the duplicate TAG first (see TAG Validation); attributes are not compared until each TAG is unique.",
    "TAG spelling differs": "Use one identical spelling of the TAG in both sources.",
    "Conflicting description": "Confirm the correct description from the datasheet/P&ID and correct the other source.",
    "Missing value": "Populate the blank value from the source that has it, after checking it is correct.",
    "Different equipment type": "Check the P&ID/datasheet for the real type and correct the wrong source.",
    "Conflicting pressure rating": "Check the datasheet/line list against the register; the safety-relevant value must be confirmed by an engineer.",
    "Conflicting temperature rating": "Check the design temperature on the datasheet/line list and correct the wrong source.",
    "Conflicting unit": "Align the engineering unit (and convert the value if needed) so both sources use the same unit.",
    "Conflicting attribute": "Check the line list/P&ID and correct the wrong source.",
    "Conflicting location": "Confirm the field/facility/area and correct the wrong source.",
    "Conflicting status": "Confirm the current status and update the out-of-date source.",
    "Missing document reference": "Add the missing document reference or register the missing document.",
    "Incorrect document reference": "Correct the reference so it points to the document that actually contains the item.",
    "Incorrect revision reference": "Update the cited revision to the current document revision (or confirm the document is superseded).",
    "Missing 3D object reference": "Create/link the 3D model object for this asset or record why none is required.",
    "Conflicting 3D reference": "Point the register at the model object that actually carries this TAG.",
}
_CATEGORY = {"wells": "Well", "pipelines": "Pipeline", "equipment": "Equipment", "valves": "Valve", "instruments": "Instrument"}
_TAGCOL = {"wells": "well_tag", "pipelines": "line_tag", "equipment": "equipment_tag", "valves": "valve_tag", "instruments": "instrument_tag", "assets": "asset_tag"}
_NAMECOL = {"wells": "well_name", "equipment": "equipment_name"}
_STATUSCOL = {"wells": "well_status", "pipelines": "inspection_status", "equipment": "equipment_status", "valves": "operating_status", "instruments": "instrument_status"}
EXCEPTION_COLS = ["exception_key", "comparison", "exception_type", "severity", "tag", "attribute", "left_source", "left_record_id", "left_value", "right_source",
                  "right_record_id", "right_value", "field", "facility", "discipline", "detail", "recommended_action"]


# ------------------------------------------------------------------ value helpers
def _blank(v) -> bool:
    return dn.is_empty(v)


def _num(v):
    return None if _blank(v) else float(v)


def _fmt(v, unit=None) -> str:
    if _blank(v):
        return "(blank)"
    s = f"{float(v):g}" if isinstance(v, (int, float)) and not isinstance(v, bool) else str(v).strip()
    return f"{s} {unit}".strip() if unit and not _blank(unit) else s


def _tn(s) -> str:
    return re.sub(r"\s+", " ", str(s).strip().lower())


def _close(a: float, b: float, tol_pct: float) -> bool:
    return abs(a - b) <= max(abs(a), abs(b)) * tol_pct / 100 + 1e-9


def _to_base(kind: str, v: float, unit):
    """Value in bar (pressure) or degC (temperature); None if the unit is unknown."""
    canon = uc.normalize_unit(unit, kind)
    if canon is None:
        return None
    if kind == "pressure":
        return uc.convert_pressure(v, canon, "bar")
    return v if canon == "degC" else (v - 32) * 5 / 9 if canon == "degF" else v - 273.15


def _index(records: list[dict], tagfn) -> dict[str, list[dict]]:
    d: dict[str, list[dict]] = {}
    for r in records:
        k = dn.normalize_tag_key(tagfn(r))
        if k:
            d.setdefault(k, []).append(r)
    return d


class _Out:
    def __init__(self, comparison_id: str):
        self.cid, self.name, self.rows = comparison_id, COMPARISONS[comparison_id], []

    def add(self, etype, tag, attribute, lsrc, lrec, lval, rsrc, rrec, rval, detail="", loc=(None, None), severity=None):
        key = hashlib.sha1(f"{self.name}|{etype}|{dn.normalize_tag_key(tag) or tag}|{attribute}".encode()).hexdigest()[:20]
        self.rows.append({"exception_key": key, "comparison": self.name, "exception_type": etype, "severity": severity or config.RECON_SEVERITY[etype],
                          "tag": None if _blank(tag) else str(tag).strip(), "attribute": attribute, "left_source": lsrc, "left_record_id": lrec, "left_value": lval,
                          "right_source": rsrc, "right_record_id": rrec, "right_value": rval, "field": loc[0], "facility": loc[1],
                          "discipline": COMPARISON_DISCIPLINE[self.cid], "detail": detail, "recommended_action": ACTIONS[etype]})


def _text(o: _Out, attr, etype, lv, rv, lsrc, lrec, rsrc, rrec, tag, loc, normalize=_tn, label=None):
    a, b = (None if _blank(lv) else lv), (None if _blank(rv) else rv)
    if a is None and b is None:
        return
    if a is None or b is None:
        side = lsrc if a is None else rsrc
        o.add("Missing value", tag, attr, lsrc, lrec, _fmt(lv), rsrc, rrec, _fmt(rv), f"{label or attr} is blank in {side}", loc)
    elif normalize(a) != normalize(b):
        o.add(etype, tag, attr, lsrc, lrec, _fmt(lv), rsrc, rrec, _fmt(rv), f"{label or attr} differs", loc)


def _quantity(o: _Out, kind, attr, unit_attr, lv, lu, rv, ru, lsrc, lrec, rsrc, rrec, tag, loc, tol):
    """Compare a pressure/temperature value together with its unit."""
    etype = "Conflicting pressure rating" if kind == "pressure" else "Conflicting temperature rating"
    a, b = _num(lv), _num(rv)
    if a is None and b is None:
        return
    if a is None or b is None:
        o.add("Missing value", tag, attr, lsrc, lrec, _fmt(lv, lu), rsrc, rrec, _fmt(rv, ru), f"{attr} is blank in {lsrc if a is None else rsrc}", loc)
        return
    lu_c = uc.normalize_unit(lu, kind) or (None if _blank(lu) else str(lu).strip())
    ru_c = uc.normalize_unit(ru, kind) or (None if _blank(ru) else str(ru).strip())
    if lu_c and ru_c and lu_c != ru_c:
        la, rb = _to_base(kind, a, lu_c), _to_base(kind, b, ru_c)
        equivalent = la is not None and rb is not None and _close(la, rb, tol)
        o.add("Conflicting unit", tag, unit_attr, lsrc, lrec, _fmt(lv, lu), rsrc, rrec, _fmt(rv, ru),
              "Units differ but the values are equivalent after conversion" if equivalent else "Units differ and the values are not equivalent", loc,
              severity="Low" if equivalent else None)
        return
    if not _close(a, b, tol):
        o.add(etype, tag, attr, lsrc, lrec, _fmt(lv, lu), rsrc, rrec, _fmt(rv, ru), f"{attr} differs by {abs(a - b):g}", loc)
    if bool(lu_c) != bool(ru_c):
        o.add("Missing value", tag, unit_attr, lsrc, lrec, _fmt(lu), rsrc, rrec, _fmt(ru), f"{unit_attr} is blank in {lsrc if not lu_c else rsrc}", loc)


def _location(o: _Out, l: dict, r: dict, lsrc, rsrc, tag, loc):
    for a in ("field", "facility", "area"):
        if not _blank(l.get(a)) and not _blank(r.get(a)) and _tn(l[a]) != _tn(r[a]):
            o.add("Conflicting location", tag, a, lsrc, l["id"], _fmt(l[a]), rsrc, r["id"], _fmt(r[a]), f"{a} differs", loc)


def _ambiguous(o: _Out, k, lefts, rights, lsrc, rsrc):
    tagtxt = (lefts or rights)[0]
    o.add("Duplicate TAG (ambiguous match)", tagtxt["_tag"], "tag", lsrc, ",".join(str(x["id"]) for x in lefts) or None, f"{len(lefts)} record(s)", rsrc,
          ",".join(str(x["id"]) for x in rights) or None, f"{len(rights)} record(s)", "Attributes are not compared while the TAG is ambiguous", (tagtxt.get("field"), tagtxt.get("facility")))


def _revision_and_doc(o: _Out, reg: dict, docno, rev, doc_rev: dict, lsrc, rsrc, tag, loc, ref_attr, ext: dict):
    """Document link of the register record, and the revision cited by the extract."""
    reg_ref = reg.get(ref_attr)
    if _blank(reg_ref):
        o.add("Missing document reference", tag, ref_attr, lsrc, reg["id"], "(blank)", rsrc, ext["id"], _fmt(docno), f"{ref_attr} is blank although the document exists", loc)
    elif not _blank(docno) and str(reg_ref).strip().upper() != str(docno).strip().upper():
        o.add("Incorrect document reference", tag, ref_attr, lsrc, reg["id"], _fmt(reg_ref), rsrc, ext["id"], _fmt(docno), "register points to a different document", loc)
    d = None if _blank(docno) else str(docno).strip().upper()
    if d and d not in doc_rev:
        o.add("Missing document reference", tag, "document_number", lsrc, reg["id"], _fmt(reg.get(ref_attr)), rsrc, ext["id"], _fmt(docno), "the cited document is not in the document register", loc)
    elif d and not _blank(rev) and not _blank(doc_rev[d]) and _tn(rev) != _tn(doc_rev[d]):
        o.add("Incorrect revision reference", tag, "document_revision", "Document register", None, _fmt(doc_rev[d]), rsrc, ext["id"], _fmt(rev),
              f"{docno}: the extract cites a revision that is not the registered revision", loc)


# ------------------------------------------------------------------ comparisons
def _prep(frames: dict, name: str) -> list[dict]:
    df = frames.get(name)
    if df is None or df.empty:
        return []
    return df.astype(object).where(df.notna(), None).to_dict("records")


def _with_tag(recs, col):
    for r in recs:
        r["_tag"] = r.get(col)
    return recs


def _doc_revisions(frames) -> dict[str, str]:
    return {str(r["document_number"]).strip().upper(): r.get("revision") for r in _prep(frames, "documents") if not _blank(r.get("document_number"))}


def _extracts(frames, source, item_class=None):
    out = [r for r in _prep(frames, "doc_extracts") if r.get("source_type") == source and (item_class is None or r.get("item_class") == item_class)]
    return _with_tag(out, "tag")


def cmp_equipment_datasheet(frames, tol):
    o, L, R = _Out("equipment_datasheet"), "Equipment Register", "Equipment Datasheet"
    left, right = _with_tag(_prep(frames, "equipment"), "equipment_tag"), _extracts(frames, "Equipment Datasheet")
    li, ri, docs = _index(left, lambda r: r["_tag"]), _index(right, lambda r: r["_tag"]), _doc_revisions(frames)
    for k in sorted(set(li) | set(ri)):
        ls, rs = li.get(k, []), ri.get(k, [])
        loc = ((ls or rs)[0].get("field"), (ls or rs)[0].get("facility"))
        if len(ls) > 1 or len(rs) > 1:
            _ambiguous(o, k, ls, rs, L, R)
        elif not rs:
            o.add("Missing record", ls[0]["_tag"], "tag", L, ls[0]["id"], _fmt(ls[0]["_tag"]), R, None, "(no datasheet data)", "No datasheet data found for this TAG", loc)
        elif not ls:
            o.add("Unmatched TAG", rs[0]["_tag"], "tag", L, None, "(not in register)", R, rs[0]["id"], _fmt(rs[0]["_tag"]), "The datasheet lists a TAG that is not in the register", loc)
        else:
            l, r, tag = ls[0], rs[0], ls[0]["_tag"]
            if str(l["_tag"]).strip() != str(r["_tag"]).strip():
                o.add("TAG spelling differs", tag, "tag", L, l["id"], _fmt(l["_tag"]), R, r["id"], _fmt(r["_tag"]), "Same TAG written differently", loc)
            _text(o, "equipment_name", "Conflicting description", l.get("equipment_name"), r.get("description"), L, l["id"], R, r["id"], tag, loc, label="description")
            _text(o, "equipment_type", "Different equipment type", l.get("equipment_type"), r.get("item_type"), L, l["id"], R, r["id"], tag, loc)
            for attr in ("design_pressure", "operating_pressure"):
                _quantity(o, "pressure", attr, "pressure_unit", l.get(attr), l.get("pressure_unit"), r.get(attr), r.get("pressure_unit"), L, l["id"], R, r["id"], tag, loc, tol)
            _quantity(o, "temperature", "design_temperature", "temperature_unit", l.get("design_temperature"), l.get("temperature_unit"), r.get("design_temperature"),
                      r.get("temperature_unit"), L, l["id"], R, r["id"], tag, loc, tol)
            _location(o, l, r, L, R, tag, loc)
            _revision_and_doc(o, l, r.get("document_number"), r.get("document_revision"), docs, L, R, tag, loc, "datasheet_reference", r)
    return o.rows


def cmp_pipeline_linelist(frames, tol):
    o, L, R = _Out("pipeline_linelist"), "Pipeline Register", "Line List"
    left, right = _with_tag(_prep(frames, "pipelines"), "line_tag"), _extracts(frames, "Line List")
    li, ri, docs = _index(left, lambda r: r["_tag"]), _index(right, lambda r: r["_tag"]), _doc_revisions(frames)
    for k in sorted(set(li) | set(ri)):
        ls, rs = li.get(k, []), ri.get(k, [])
        loc = ((ls or rs)[0].get("field"), (ls or rs)[0].get("facility"))
        if len(ls) > 1 or len(rs) > 1:
            _ambiguous(o, k, ls, rs, L, R)
        elif not rs:
            o.add("Missing record", ls[0]["_tag"], "tag", L, ls[0]["id"], _fmt(ls[0]["_tag"]), R, None, "(not on line list)", "This line is not on the line list", loc)
        elif not ls:
            o.add("Unmatched TAG", rs[0]["_tag"], "tag", L, None, "(not in register)", R, rs[0]["id"], _fmt(rs[0]["_tag"]), "The line list has a line that is not in the register", loc)
        else:
            l, r, tag = ls[0], rs[0], ls[0]["_tag"]
            if str(l["_tag"]).strip() != str(r["_tag"]).strip():
                o.add("TAG spelling differs", tag, "tag", L, l["id"], _fmt(l["_tag"]), R, r["id"], _fmt(r["_tag"]), "Same TAG written differently", loc)
            for a, b in (("from_equipment", "from_item"), ("to_equipment", "to_item")):
                _text(o, a, "Conflicting attribute", l.get(a), r.get(b), L, l["id"], R, r["id"], tag, loc, normalize=lambda s: dn.normalize_tag_key(s) or "")
            a, b = _num(l.get("nominal_diameter_in")), _num(r.get("nominal_diameter_in"))
            if a is not None and b is not None and not _close(a, b, tol):
                o.add("Conflicting attribute", tag, "nominal_diameter_in", L, l["id"], _fmt(a, "in"), R, r["id"], _fmt(b, "in"), "nominal diameter differs", loc)
            elif (a is None) != (b is None):
                o.add("Missing value", tag, "nominal_diameter_in", L, l["id"], _fmt(a), R, r["id"], _fmt(b), "nominal diameter is blank on one side", loc)
            _text(o, "pipe_material", "Conflicting attribute", l.get("pipe_material"), r.get("pipe_material"), L, l["id"], R, r["id"], tag, loc)
            _text(o, "fluid_service", "Conflicting attribute", l.get("fluid_service"), r.get("fluid_service"), L, l["id"], R, r["id"], tag, loc)
            _quantity(o, "pressure", "design_pressure", "pressure_unit", l.get("design_pressure"), l.get("pressure_unit"), r.get("design_pressure"), r.get("pressure_unit"),
                      L, l["id"], R, r["id"], tag, loc, tol)
            _quantity(o, "temperature", "design_temperature", "temperature_unit", l.get("design_temperature"), l.get("temperature_unit"), r.get("design_temperature"),
                      r.get("temperature_unit"), L, l["id"], R, r["id"], tag, loc, tol)
            _text(o, "pid_reference", "Incorrect document reference", l.get("pid_reference"), r.get("pid_reference"), L, l["id"], R, r["id"], tag, loc, normalize=lambda s: str(s).strip().upper())
            _location(o, l, r, L, R, tag, loc)
            _revision_and_doc(o, l, r.get("document_number"), r.get("document_revision"), docs, L, R, tag, loc, "line_list_reference", r)
    return o.rows


def _cmp_pid(frames, tol, cid, register, tagcol, typecol, item_class, lsrc):
    o, R = _Out(cid), "P&ID Tag List"
    left, right = _with_tag(_prep(frames, register), tagcol), _extracts(frames, "P&ID Tag List", item_class)
    docs, reg_docs = _doc_revisions(frames), {str(r["document_number"]).strip().upper() for r in _prep(frames, "documents") if not _blank(r.get("document_number"))}
    by_doc: dict[str, set[str]] = {}
    tag_docs: dict[str, list[dict]] = {}
    for r in right:
        k = dn.normalize_tag_key(r["_tag"])
        if k:
            by_doc.setdefault(str(r["document_number"]).strip().upper(), set()).add(k)
            tag_docs.setdefault(k, []).append(r)
    li = _index(left, lambda r: r["_tag"])
    for k, ls in sorted(li.items()):
        loc = (ls[0].get("field"), ls[0].get("facility"))
        if len(ls) > 1:
            _ambiguous(o, k, ls, tag_docs.get(k, []), lsrc, R)
            continue
        l = ls[0]
        tag, ref = l["_tag"], l.get("pid_reference")
        on = tag_docs.get(k, [])
        if _blank(ref):
            o.add("Missing document reference", tag, "pid_reference", lsrc, l["id"], "(blank)", R, on[0]["id"] if on else None, _fmt(on[0]["document_number"]) if on else "(not on any P&ID)",
                  "The register has no P&ID reference", loc)
            continue
        rd = str(ref).strip().upper()
        if rd in by_doc and k in by_doc[rd]:
            hit = next(x for x in on if str(x["document_number"]).strip().upper() == rd)
            _text(o, typecol, "Different equipment type", l.get(typecol), hit.get("item_type"), lsrc, l["id"], R, hit["id"], tag, loc)
        elif on:
            o.add("Incorrect document reference", tag, "pid_reference", lsrc, l["id"], _fmt(ref), R, on[0]["id"], ", ".join(sorted({str(x["document_number"]) for x in on})),
                  "The TAG is listed on a different P&ID than the one referenced" if rd in by_doc else "The referenced P&ID does not carry this TAG; it is listed elsewhere", loc)
        elif rd not in reg_docs and rd not in by_doc:
            o.add("Incorrect document reference", tag, "pid_reference", lsrc, l["id"], _fmt(ref), R, None, "(document not found)", "The referenced P&ID is not in the document register", loc)
        elif rd in by_doc:
            o.add("Unmatched TAG", tag, "pid_reference", lsrc, l["id"], _fmt(ref), R, None, "(not listed on any P&ID)", "The TAG is not on the referenced P&ID nor on any other P&ID tag list", loc)
        else:
            o.add("Missing document reference", tag, "pid_reference", lsrc, l["id"], _fmt(ref), R, None, "(no tag list loaded)", "No P&ID tag list is available for the referenced P&ID, so the TAG cannot be verified", loc)
    for k, rs in sorted(tag_docs.items()):
        if k not in li:
            r = rs[0]
            o.add("Missing record", r["_tag"], "tag", lsrc, None, "(not in register)", R, r["id"], _fmt(r["document_number"]), f"The TAG is on P&ID {r['document_number']} but is not in the {lsrc.lower()}",
                  (r.get("field"), r.get("facility")))
    seen = set()
    for r in right:     # revision cited by a P&ID tag list vs the registered revision (once per drawing)
        d = None if _blank(r.get("document_number")) else str(r["document_number"]).strip().upper()
        if d and d not in seen:
            seen.add(d)
            if d in docs and not _blank(r.get("document_revision")) and not _blank(docs[d]) and _tn(r["document_revision"]) != _tn(docs[d]):
                o.add("Incorrect revision reference", r["document_number"], "document_revision", "Document register", None, _fmt(docs[d]), R, r["id"], _fmt(r["document_revision"]),
                      "The tag list cites a revision that is not the registered revision", (r.get("field"), r.get("facility")))
    return o.rows


def cmp_equipment_pid(frames, tol):
    return _cmp_pid(frames, tol, "equipment_pid", "equipment", "equipment_tag", "equipment_type", "Equipment", "Equipment Register")


def cmp_instrument_pid(frames, tol):
    return _cmp_pid(frames, tol, "instrument_pid", "instruments", "instrument_tag", "instrument_type", "Instrument", "Instrument Index")


def cmp_asset_3d(frames, tol):
    o, L, R = _Out("asset_3d"), "Asset Register", "3D Model Objects"
    assets = [a for a in _with_tag(_prep(frames, "assets"), "asset_tag") if a.get("category") in config.MODELED_CATEGORIES]
    objs = _with_tag(_prep(frames, "model_objects"), "equipment_tag")
    equipment = _index(_with_tag(_prep(frames, "equipment"), "equipment_tag"), lambda r: r["_tag"])
    li, ri = _index(assets, lambda r: r["_tag"]), _index(objs, lambda r: r["_tag"])
    for k in sorted(set(li) | set(ri)):
        ls, rs = li.get(k, []), ri.get(k, [])
        loc = ((ls or rs)[0].get("field"), (ls or rs)[0].get("facility"))
        if len(ls) > 1 or len(rs) > 1:
            _ambiguous(o, k, ls, rs, L, R)
        elif not rs:
            o.add("Missing 3D object reference", ls[0]["_tag"], "model_object", L, ls[0]["id"], _fmt(ls[0]["_tag"]), R, None, "(no model object)", f"No 3D model object for this {ls[0].get('category', 'asset').lower()}", loc)
        elif not ls:
            o.add("Unmatched TAG", rs[0]["_tag"], "equipment_tag", L, None, "(not in asset register)", R, rs[0]["id"], _fmt(rs[0]["_tag"]),
                  f"Model object {rs[0].get('model_object_id')} has a TAG that is not in the asset register", loc)
        else:
            l, r, tag = ls[0], rs[0], ls[0]["_tag"]
            if str(l["_tag"]).strip() != str(r["_tag"]).strip():
                o.add("TAG spelling differs", tag, "tag", L, l["id"], _fmt(l["_tag"]), R, r["id"], _fmt(r["_tag"]), "Same TAG written differently", loc)
            _text(o, "category", "Different equipment type", l.get("category"), r.get("object_type"), L, l["id"], R, r["id"], tag, loc, label="asset category / object type")
            _location(o, l, r, L, R, tag, loc)
            eq = equipment.get(k, [])
            ref = eq[0].get("model_3d_reference") if len(eq) == 1 else None
            if not _blank(ref) and not _blank(r.get("model_object_id")) and str(ref).strip().upper() != str(r["model_object_id"]).strip().upper():
                o.add("Conflicting 3D reference", tag, "model_3d_reference", "Equipment Register", eq[0]["id"], _fmt(ref), R, r["id"], _fmt(r["model_object_id"]),
                      "The register points at a different model object than the one carrying this TAG", loc)
    return o.rows


def cmp_asset_registers(frames, tol):
    o, L, R = _Out("asset_registers"), "Asset Register", "Detailed Registers"
    assets = _with_tag(_prep(frames, "assets"), "asset_tag")
    detail: list[dict] = []
    for reg, col in _TAGCOL.items():
        if reg == "assets":
            continue
        for r in _prep(frames, reg):
            r["_tag"], r["_reg"] = r.get(col), reg
            detail.append(r)
    li, ri = _index(assets, lambda r: r["_tag"]), _index(detail, lambda r: r["_tag"])
    for k in sorted(set(li) | set(ri)):
        ls, rs = li.get(k, []), ri.get(k, [])
        loc = ((ls or rs)[0].get("field"), (ls or rs)[0].get("facility"))
        if len(ls) > 1 or len(rs) > 1:
            _ambiguous(o, k, ls, rs, L, R)
        elif not ls:
            o.add("Missing record", rs[0]["_tag"], "tag", L, None, "(not in asset register)", R, rs[0]["id"], f"{rs[0]['_reg']}: {_fmt(rs[0]['_tag'])}",
                  f"Present in the {rs[0]['_reg']} register but missing from the asset register", loc)
        elif not rs:
            o.add("Unmatched TAG", ls[0]["_tag"], "tag", L, ls[0]["id"], _fmt(ls[0]["_tag"]), R, None, "(no detailed record)", "The asset has no record in any detailed register", loc)
        else:
            l, r, tag, reg = ls[0], rs[0], ls[0]["_tag"], rs[0]["_reg"]
            if str(l["_tag"]).strip() != str(r["_tag"]).strip():
                o.add("TAG spelling differs", tag, "tag", L, l["id"], _fmt(l["_tag"]), f"{reg} register", r["id"], _fmt(r["_tag"]), "Same TAG written differently", loc)
            _text(o, "category", "Different equipment type", l.get("category"), _CATEGORY[reg], L, l["id"], f"{reg} register", r["id"], tag, loc)
            if reg in _NAMECOL:
                _text(o, "asset_name", "Conflicting description", l.get("asset_name"), r.get(_NAMECOL[reg]), L, l["id"], f"{reg} register", r["id"], tag, loc, label="name")
            _text(o, "status", "Conflicting status", l.get("status"), r.get(_STATUSCOL[reg]), L, l["id"], f"{reg} register", r["id"], tag, loc)
            _location(o, l, r, L, f"{reg} register", tag, loc)
    return o.rows


RUNNERS = {"equipment_datasheet": cmp_equipment_datasheet, "pipeline_linelist": cmp_pipeline_linelist, "equipment_pid": cmp_equipment_pid,
           "instrument_pid": cmp_instrument_pid, "asset_3d": cmp_asset_3d, "asset_registers": cmp_asset_registers}


# ------------------------------------------------------------------ run + review overlay
@dataclass
class ReconResult:
    exceptions: pd.DataFrame
    summary: pd.DataFrame
    comparisons_run: list[str] = field(default_factory=list)


def reconcile(frames: dict[str, pd.DataFrame], comparisons: list[str] | None = None, tolerance_pct: float | None = None) -> ReconResult:
    ids = comparisons or list(RUNNERS)
    tol = config.RECON_TOLERANCE_PCT if tolerance_pct is None else tolerance_pct
    rows: list[dict] = []
    for cid in ids:
        rows.extend(RUNNERS[cid](frames, tol))
    df = pd.DataFrame(rows, columns=EXCEPTION_COLS)
    df = df.drop_duplicates("exception_key").reset_index(drop=True)
    sev = {s: i for i, s in enumerate(config.SEVERITIES)}
    if len(df):
        df = df.sort_values(["comparison", "severity", "exception_type", "tag"], key=lambda c: c.map(sev) if c.name == "severity" else c, kind="stable").reset_index(drop=True)
    summary = (df.groupby(["comparison", "exception_type"]).size().reset_index(name="exceptions") if len(df)
               else pd.DataFrame(columns=["comparison", "exception_type", "exceptions"]))
    return ReconResult(df, summary, [COMPARISONS[c] for c in ids])


def review_status(exceptions: pd.DataFrame, reviews: pd.DataFrame) -> pd.DataFrame:
    """Add review columns. 'Re-review needed' means the values changed since the decision was recorded."""
    df = exceptions.copy()
    cols = ["exception_key", "decision", "approved_value", "comment", "reviewed_by", "reviewed_at", "issue_id", "left_value", "right_value"]
    rv = reviews[cols].rename(columns={"left_value": "_rl", "right_value": "_rr"}) if len(reviews) else pd.DataFrame(columns=[c if c not in ("left_value", "right_value") else "_" + ("rl" if c == "left_value" else "rr") for c in cols])
    df = df.merge(rv, on="exception_key", how="left")
    changed = df["decision"].notna() & ((df["_rl"] != df["left_value"]) | (df["_rr"] != df["right_value"]))
    df["review_status"] = df["decision"].where(df["decision"].notna(), "Not reviewed")
    df.loc[changed, "review_status"] = "Re-review needed"
    return df.drop(columns=["_rl", "_rr"])


def load_reviews(engine: Engine) -> pd.DataFrame:
    with engine.connect() as c:
        return pd.read_sql("SELECT * FROM reconciliation_reviews", c)


def save_review(session: Session, exc: dict, decision: str, reviewed_by: str, approved_value: str | None = None, comment: str | None = None) -> m.ReconciliationReview:
    """Record (or update) the reviewer's decision for one exception. Registers and source extracts are NOT modified."""
    if decision not in config.RECON_DECISIONS:
        raise ValueError(f"Decision must be one of: {', '.join(config.RECON_DECISIONS)}")
    if not (reviewed_by or "").strip():
        raise ValueError("Reviewer name is required")
    approved = (approved_value or "").strip() or None
    if decision == "Register value is correct":
        approved = str(exc["left_value"])
    elif decision == "Source document value is correct":
        approved = str(exc["right_value"])
    elif decision == "Custom correction" and not approved:
        raise ValueError("Enter the approved correction")
    elif decision == "Not a discrepancy (waived)" and not (comment or "").strip():
        raise ValueError("A waiver needs a comment explaining why this is not a discrepancy")
    elif decision == "Deferred":
        approved = None
    row = session.scalar(select(m.ReconciliationReview).where(m.ReconciliationReview.exception_key == exc["exception_key"]))
    old = None if row is None else {"decision": row.decision, "approved_value": row.approved_value}
    if row is None:
        row = m.ReconciliationReview(exception_key=exc["exception_key"], comparison=exc["comparison"], exception_type=exc["exception_type"], tag=exc.get("tag"),
                                     attribute=exc.get("attribute"), left_value=exc.get("left_value"), right_value=exc.get("right_value"), decision=decision,
                                     approved_value=approved, comment=comment, reviewed_by=reviewed_by.strip())
        session.add(row)
    else:
        row.left_value, row.right_value = exc.get("left_value"), exc.get("right_value")
        row.decision, row.approved_value, row.comment, row.reviewed_by, row.reviewed_at = decision, approved, comment, reviewed_by.strip(), m.utcnow()
    log_action(session, "reconciliation_review", "reconciliation_exception", exc["exception_key"],
               {"comparison": exc["comparison"], "type": exc["exception_type"], "tag": exc.get("tag"), "old": old, "new": {"decision": decision, "approved_value": approved}},
               username=reviewed_by.strip())
    return row


def exception_report(df: pd.DataFrame) -> pd.DataFrame:
    """Side-by-side report layout (one row per exception)."""
    cols = ["comparison", "exception_type", "severity", "tag", "attribute", "left_source", "left_value", "right_source", "right_value", "detail", "recommended_action",
            "field", "facility", "review_status", "decision", "approved_value", "reviewed_by"]
    return df[[c for c in cols if c in df.columns]].rename(columns={"left_value": "register_value", "right_value": "source_value", "left_source": "register_source",
                                                                     "right_source": "source_document"})
