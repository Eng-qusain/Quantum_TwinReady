"""Value cleaning/normalization used by the import pipeline.

Rules (documented in docs/user_guide.md):
* Empty tokens ("", N/A, NULL, "-", ...) are treated as empty values.
* Dates are parsed DAY-FIRST (dd/mm/yyyy) and stored as ISO dates; impossible dates are rejected, never guessed.
* TAG columns are NOT stripped/rewritten on import - whitespace and case problems must stay visible for TAG validation (Phase 3).
"""
from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any

EMPTY_TOKENS = {"", "n/a", "na", "null", "none", "nan", "-", "--", "tbd", "?"}
DATE_FORMATS = ["%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%Y/%m/%d",
                "%d-%b-%Y", "%d %b %Y", "%d %B %Y", "%d/%m/%y"]
_NUM = re.compile(r"^[+-]?\d+(\.\d+)?$")
_NUM_COMMA_DEC = re.compile(r"^[+-]?\d+,\d+$")
_NUM_THOUSANDS = re.compile(r"^[+-]?\d{1,3}(,\d{3})+(\.\d+)?$")


def is_empty(v: Any) -> bool:
    if v is None:
        return True
    if isinstance(v, float) and v != v:  # NaN
        return True
    return isinstance(v, str) and v.strip().lower() in EMPTY_TOKENS


def clean_text(v: Any, strip: bool = True) -> str | None:
    if is_empty(v):
        return None
    s = str(v)
    return s.strip() if strip else s


def to_float(v: Any) -> float:
    s = str(v).strip()
    if _NUM.match(s):
        return float(s)
    if _NUM_COMMA_DEC.match(s):
        return float(s.replace(",", "."))
    if _NUM_THOUSANDS.match(s):
        return float(s.replace(",", ""))
    raise ValueError(f"'{s}' is not a valid number")


def to_int(v: Any) -> int:
    f = to_float(v)
    if f != int(f):
        raise ValueError(f"'{v}' is not a whole number")
    return int(f)


def to_date(v: Any) -> date:
    s = str(v).strip()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"'{s}' is not a recognised or valid date (day-first formats expected)")


def detect_type(values: list[Any]) -> str:
    """Classify non-empty sample values as integer / decimal / date / text."""
    vals = [v for v in values if not is_empty(v)]
    if not vals:
        return "empty"
    for kind, fn in (("integer", to_int), ("decimal", to_float), ("date", to_date)):
        try:
            for v in vals:
                fn(v)
            return kind
        except ValueError:
            continue
    return "text"


def normalize_tag_key(tag: Any) -> str | None:
    """Comparison key only (never stored as the TAG): upper-case, no spaces/hyphens/underscores."""
    if is_empty(tag):
        return None
    return re.sub(r"[\s\-_]+", "", str(tag)).upper()


def looks_like_formula(v: Any) -> bool:
    """Cells starting with = @ or +/- followed by a non-number may be spreadsheet formulas. Kept as inert text and flagged."""
    if not isinstance(v, str) or len(v) < 2:
        return False
    if v[0] in "=@":
        return True
    if v[0] in "+-":
        try:
            to_float(v)
            return False
        except ValueError:
            return True
    return False


def sanitize_for_export(v: Any) -> Any:
    """Prefix formula-like text with an apostrophe so CSV/Excel viewers do not evaluate it."""
    return "'" + v if looks_like_formula(v) else v
