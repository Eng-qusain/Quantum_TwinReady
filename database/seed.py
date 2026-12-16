"""Load the generated sample data into the database (source records kept separately)."""
from __future__ import annotations

import json
import logging
from datetime import date

import pandas as pd
from sqlalchemy import Engine, inspect as sa_inspect
from sqlalchemy.orm import Session

import config
from database import models as m
from database.connection import get_engine, session_scope
from services import sample_data
from services.audit_service import log_action

log = logging.getLogger(__name__)

DATASETS = {"assets": m.Asset, "wells": m.Well, "pipelines": m.Pipeline, "equipment": m.Equipment, "valves": m.Valve,
            "instruments": m.Instrument, "documents": m.Document, "model_objects": m.ModelObject,
            "doc_extracts": m.DocumentExtract}


def _coerce(model, rec: dict) -> dict:
    cols = {c.key: c for c in sa_inspect(model).columns}
    out = {}
    for k, v in rec.items():
        if k not in cols or k == "id":
            continue
        if v is None or (isinstance(v, float) and pd.isna(v)):
            out[k] = None
            continue
        py = cols[k].type.python_type
        if py is int:
            v = int(v)
        elif py is float:
            v = float(v)
        elif py is date and isinstance(v, str):
            v = date.fromisoformat(v)
        out[k] = v
    return out


def seed_sample_data(session: Session, sample_dir=None) -> dict[str, int]:
    sample_dir = sample_dir or config.SAMPLE_DIR
    data = sample_data.generate(sample_dir)

    batch = m.ImportBatch(batch_code="SAMPLE-0001", file_name="generated fictional sample dataset", target_dataset="all",
                          status="Completed (sample)", imported_by="system", notes=sample_data.LABEL)
    session.add(batch)
    session.flush()

    field_ids: dict[str, int] = {}; fac_ids: dict[tuple, int] = {}; area_ids: dict[tuple, int] = {}
    for r in data["hierarchy"].itertuples(index=False):
        if r.field not in field_ids:
            f = m.Field(code=r.field_code, name=r.field, field_type=r.field_type); session.add(f); session.flush(); field_ids[r.field] = f.id
        if (r.field, r.facility) not in fac_ids:
            fa = m.Facility(field_id=field_ids[r.field], name=r.facility, facility_type=r.field_type); session.add(fa); session.flush()
            fac_ids[(r.field, r.facility)] = fa.id
        a = m.Area(facility_id=fac_ids[(r.field, r.facility)], name=r.area); session.add(a); session.flush()
        area_ids[(r.field, r.facility, r.area)] = a.id

    counts: dict[str, int] = {}
    for name, model in DATASETS.items():
        df = data[name].astype(object).where(data[name].notna(), None)
        records = json.loads(data[name].to_json(orient="records"))
        srcs = [m.SourceRecord(batch_id=batch.id, dataset=name, row_number=i + 1, raw_data=rec) for i, rec in enumerate(records)]
        session.add_all(srcs); session.flush()
        objs = []
        for rec, src in zip(df.to_dict("records"), srcs):
            kw = _coerce(model, rec)
            fld, fac, area = rec.get("field"), rec.get("facility"), rec.get("area")
            kw["field_id"] = field_ids.get(fld)
            kw["facility_id"] = fac_ids.get((fld, fac))
            kw["area_id"] = area_ids.get((fld, fac, area))
            objs.append(model(import_batch_id=batch.id, source_record_id=src.id, is_fictional=True, **kw))
        session.add_all(objs)
        counts[name] = len(objs)
    batch.row_count = sum(counts.values()); batch.accepted_count = batch.row_count
    log_action(session, "seed_sample_data", "import_batch", batch.batch_code, counts)
    return counts


def is_seeded(engine: Engine | None = None) -> bool:
    from sqlalchemy import func, select
    with session_scope(engine or get_engine()) as s:
        return (s.scalar(select(func.count()).select_from(m.Asset)) or 0) > 0
