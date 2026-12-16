"""Helpers to build small hand-made frames for engine tests (no database needed)."""
import pandas as pd

from modules import quality_engine as qe
from modules.validation_config import ValidationConfig


def frames(**datasets):
    out = {}
    for ds, rows in datasets.items():
        df = pd.DataFrame(rows)
        if "id" not in df:
            df.insert(0, "id", range(1, len(df) + 1))
        for col in ("field_id", "facility_id", "area_id"):
            if col not in df:
                df[col] = 1
        for col in ("field", "facility", "area"):
            if col not in df:
                df[col] = "F"
        out[ds] = df
    return out


def run(cfg=None, **datasets):
    return qe.run_engine(frames(**datasets), cfg or ValidationConfig.default())


def hits(res, code, ds=None):
    f = res.findings
    f = f[f["rule_code"] == code]
    if ds:
        f = f[f["record_table"] == ds]
    return f


def eq(tag, **kw):
    base = {"equipment_tag": tag, "equipment_name": "Pump", "equipment_type": "Pump", "pressure_unit": "bar", "design_pressure": 10.0, "operating_pressure": 5.0}
    base.update(kw)
    return base
