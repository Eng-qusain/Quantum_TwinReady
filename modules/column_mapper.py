"""Column mapping: standardized target fields per dataset, suggestions and mapping validation."""
from __future__ import annotations

import difflib
import re
from functools import lru_cache

from sqlalchemy import String, inspect as sa_inspect

from database import models as m

DATASET_MODELS = {"assets": m.Asset, "wells": m.Well, "pipelines": m.Pipeline, "equipment": m.Equipment, "valves": m.Valve,
                  "instruments": m.Instrument, "documents": m.Document, "model_objects": m.ModelObject, "doc_extracts": m.DocumentExtract}
DATASET_LABELS = {"assets": "Asset Register", "wells": "Wells", "pipelines": "Pipelines and Flowlines", "equipment": "Mechanical Equipment",
                  "valves": "Valves", "instruments": "Instrumentation", "documents": "Engineering Documents", "model_objects": "3D Model Objects (simulated)",
                  "doc_extracts": "Document Extracts (datasheet / line list / P&ID tag list data)"}
TAG_FIELD = {"assets": "asset_tag", "wells": "well_tag", "pipelines": "line_tag", "equipment": "equipment_tag", "valves": "valve_tag",
             "instruments": "instrument_tag", "documents": "document_number", "model_objects": "equipment_tag", "doc_extracts": "tag"}
NAME_FIELD = {"assets": "asset_name", "wells": "well_name", "equipment": "equipment_name", "documents": "document_title", "model_objects": "object_name", "doc_extracts": "description"}
TYPE_FIELD = {"assets": "category", "equipment": "equipment_type", "valves": "valve_type", "instruments": "instrument_type",
              "documents": "document_type", "model_objects": "object_type", "wells": "well_type", "doc_extracts": "item_type"}
STATUS_FIELD = {"assets": "status", "wells": "well_status", "equipment": "equipment_status", "valves": "operating_status",
                "instruments": "instrument_status", "documents": "document_status", "model_objects": "model_status", "pipelines": "inspection_status"}
LOCATION_FIELDS = ["field", "facility", "area"]
EXCLUDED = {"id", "import_batch_id", "source_record_id", "is_fictional", "created_at", "updated_at", "field_id", "facility_id", "area_id"}
NO_MAP = "(do not map - keep in source record only)"

# normalized source header -> target ("{tag}", "{name}", "{type}", "{status}" resolve per dataset)
ALIASES = {
    "tagno": "{tag}", "tag": "{tag}", "tagnumber": "{tag}", "tagid": "{tag}", "itemtag": "{tag}", "equipmenttag": "{tag}", "docno": "{tag}",
    "equipname": "{name}", "equipmentname": "{name}", "description": "{name}", "desc": "{name}", "itemdescription": "{name}", "title": "{name}", "doctitle": "{name}",
    "equiptype": "{type}", "equipmenttype": "{type}", "type": "{type}", "doctype": "{type}", "category": "{type}",
    "status": "{status}", "equipstatus": "{status}", "state": "{status}",
    "pandid": "pid_reference", "pandidno": "pid_reference", "pid": "pid_reference", "pidref": "pid_reference", "pidno": "pid_reference", "pidnumber": "pid_reference",
    "mfr": "manufacturer", "vendor": "manufacturer", "make": "manufacturer", "modelno": "model", "modelnumber": "model",
    "serialno": "serial_number", "sn": "serial_number", "serial": "serial_number",
    "despress": "design_pressure", "dp": "design_pressure", "designpress": "design_pressure", "oppress": "operating_pressure", "op": "operating_pressure",
    "operpress": "operating_pressure", "destemp": "design_temperature", "dt": "design_temperature", "optemp": "operating_temperature",
    "punit": "pressure_unit", "pressunit": "pressure_unit", "tunit": "temperature_unit", "tempunit": "temperature_unit", "uom": "unit",
    "dsref": "datasheet_reference", "datasheet": "datasheet_reference", "datasheetref": "datasheet_reference", "dsno": "datasheet_reference",
    "station": "facility", "plant": "facility", "site": "facility", "fieldname": "field", "rev": "revision",
    "issuedt": "issue_date", "issuedate": "issue_date", "date": "issue_date", "filename": "source_file_name", "file": "source_file_name",
    "refdoc": "associated_document", "dia": "nominal_diameter_in", "size": "nominal_diameter_in", "material": "pipe_material",
    "lat": "latitude", "lon": "longitude", "long": "longitude", "lengthkm": "length_km", "model3d": "model_3d_reference", "3dref": "model_3d_reference",
}


# aliases whose meaning differs for one dataset (checked before the general table)
DATASET_ALIASES = {"doc_extracts": {"docno": "document_number", "docnumber": "document_number", "documentnumber": "document_number", "document": "document_number",
                                    "rev": "document_revision", "revision": "document_revision", "docrev": "document_revision", "source": "source_type",
                                    "doctype": "source_type", "class": "item_class", "from": "from_item", "to": "to_item", "dia": "nominal_diameter_in"}}


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(s).lower())


@lru_cache(maxsize=None)
def field_types(dataset: str) -> dict[str, tuple[type, int | None]]:
    """target field -> (python type, max length for strings)."""
    out: dict[str, tuple[type, int | None]] = {}
    for c in sa_inspect(DATASET_MODELS[dataset]).columns:
        if c.key in EXCLUDED:
            continue
        ln = c.type.length if isinstance(c.type, String) else None
        out[c.key] = (c.type.python_type, ln)
    for loc in LOCATION_FIELDS:
        out[loc] = (str, 100)
    return out


def target_fields(dataset: str) -> list[str]:
    fields = list(field_types(dataset))
    tag = TAG_FIELD[dataset]
    return [tag] + [f for f in fields if f != tag]


def _resolve(alias: str, dataset: str) -> str | None:
    table = {"{tag}": TAG_FIELD, "{name}": NAME_FIELD, "{type}": TYPE_FIELD, "{status}": STATUS_FIELD}
    if alias in table:
        return table[alias].get(dataset)
    return alias


def suggest_mapping(source_columns: list[str], dataset: str) -> dict[str, str | None]:
    """Suggest source->target mappings: exact name, alias, then fuzzy match. A target is used at most once."""
    targets = target_fields(dataset)
    tnorm = {_norm(t): t for t in targets}
    result: dict[str, str | None] = {c: None for c in source_columns}
    used: set[str] = set()

    def assign(col: str, tgt: str | None) -> bool:
        if tgt and tgt in targets and tgt not in used and result[col] is None:
            result[col] = tgt
            used.add(tgt)
            return True
        return False

    for c in source_columns:           # pass 1: exact normalized match
        assign(c, tnorm.get(_norm(c)))
    for c in source_columns:           # pass 2: alias table
        if result[c] is None:
            a = DATASET_ALIASES.get(dataset, {}).get(_norm(c)) or ALIASES.get(_norm(c))
            assign(c, _resolve(a, dataset) if a else None)
    for c in source_columns:           # pass 3: fuzzy
        if result[c] is None and _norm(c):
            close = difflib.get_close_matches(_norm(c), [k for k, t in tnorm.items() if t not in used], n=1, cutoff=0.8)
            if close:
                assign(c, tnorm[close[0]])
    return result


def validate_mapping(mapping: dict[str, str | None], dataset: str) -> tuple[list[str], list[str]]:
    """Return (errors, warnings). Errors block the import."""
    errors: list[str] = []
    warnings: list[str] = []
    targets = target_fields(dataset)
    chosen = [t for t in mapping.values() if t]
    for t in set(chosen):
        if chosen.count(t) > 1:
            cols = [c for c, v in mapping.items() if v == t]
            errors.append(f"Target field '{t}' is mapped from more than one column: {', '.join(cols)}")
        if t not in targets:
            errors.append(f"Unknown target field '{t}'")
    if TAG_FIELD[dataset] not in chosen:
        errors.append(f"Map a source column to the identifier field '{TAG_FIELD[dataset]}'")
    unmapped = [c for c, v in mapping.items() if not v]
    if unmapped:
        warnings.append(f"{len(unmapped)} source column(s) are not mapped and will be kept only in the stored source record: {', '.join(unmapped)}")
    return errors, warnings


def suggest_dataset(source_columns: list[str]) -> str:
    """Pick the dataset whose standard fields match most source columns (location columns do not count)."""
    best, best_score = next(iter(DATASET_MODELS)), -1
    for ds in DATASET_MODELS:
        mapped = suggest_mapping(source_columns, ds)
        score = sum(1 for t in mapped.values() if t and t not in LOCATION_FIELDS)
        if score > best_score:
            best, best_score = ds, score
    return best
