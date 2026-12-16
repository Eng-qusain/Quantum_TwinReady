"""Engineering unit normalization and (basic) conversion."""
from __future__ import annotations

PRESSURE_UNITS = {"bar": "bar", "barg": "barg", "bar(g)": "barg", "bara": "bara", "psi": "psi", "psig": "psig", "psia": "psia",
                  "kpa": "kPa", "mpa": "MPa", "kg/cm2": "kg/cm2", "kg/cm²": "kg/cm2", "atm": "atm"}
TEMPERATURE_UNITS = {"c": "degC", "degc": "degC", "°c": "degC", "celsius": "degC", "f": "degF", "degf": "degF", "°f": "degF", "k": "K"}
OTHER_UNITS = {"m3/h": "m3/h", "m³/h": "m3/h", "%": "%", "bbl/d": "bbl/d", "bpd": "bbl/d", "m3/d": "m3/d", "mm": "mm", "in": "in", "m": "m", "km": "km"}
_BAR_PER = {"bar": 1.0, "barg": 1.0, "bara": 1.0, "psi": 0.0689476, "psig": 0.0689476, "psia": 0.0689476, "kPa": 0.01, "MPa": 10.0,
            "kg/cm2": 0.980665, "atm": 1.01325}


def normalize_unit(raw: str | None, kind: str = "any") -> str | None:
    """Return the canonical unit spelling, or None if unrecognised. kind: pressure | temperature | any."""
    if raw is None:
        return None
    key = str(raw).strip().lower()
    tables = {"pressure": [PRESSURE_UNITS], "temperature": [TEMPERATURE_UNITS],
              "any": [PRESSURE_UNITS, TEMPERATURE_UNITS, OTHER_UNITS]}[kind]
    for t in tables:
        if key in t:
            return t[key]
    return None


def convert_pressure(value: float, from_unit: str, to_unit: str = "bar") -> float:
    """Convert between known pressure units (gauge/absolute offset is NOT applied)."""
    if from_unit not in _BAR_PER or to_unit not in _BAR_PER:
        raise ValueError(f"Unsupported pressure unit: {from_unit} -> {to_unit}")
    return value * _BAR_PER[from_unit] / _BAR_PER[to_unit]
