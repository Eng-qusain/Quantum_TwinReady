"""CSV / Excel import: upload validation, parsing, dry-run planning, transactional commit, history and rejected-record reports.

Guarantees
* Nothing is silently discarded: every source row (accepted or rejected, with ALL original columns) is stored in ``source_records``.
* The commit runs in one transaction; a failure leaves no partial data and records a 'Failed' batch.
* Uploaded content is never executed. Excel is read with openpyxl cached values only; formula-like text is stored inert and flagged.
"""
from __future__ import annotations

import csv
import hashlib
import io
import logging
import re
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pandas as pd
from sqlalchemy import Engine, func, select, text
from sqlalchemy.orm import Session

import config
from database import models as m
from database.connection import session_scope
from modules.column_mapper import DATASET_MODELS, TAG_FIELD, field_types, validate_mapping
from services import data_normalization as dn
from services import unit_conversion as uc
from services.audit_service import log_action

log = logging.getLogger(__name__)

ALLOWED_EXT = {".csv", ".xlsx", ".xls"}
MAX_IMPORT_ROWS = 200_000
ENCODINGS = ["utf-8-sig", "cp1256", "cp1252", "latin-1"]
UNIT_FIELDS = {"pressure_unit": "pressure", "temperature_unit": "temperature", "unit": "any"}
_MAGIC = {".xlsx": b"PK\x03\x04", ".xls": b"\xd0\xcf\x11\xe0"}
_BAD_CSV_PREFIX = (b"MZ", b"PK\x03\x04", b"%PDF", b"\x7fELF", b"\xd0\xcf\x11\xe0")


class ImportValidationError(Exception):
    """User-facing problem with an uploaded file (shown as a clear error message)."""


class ImportFailed(Exception):
    """The commit transaction failed and was rolled back."""


@dataclass
class ParsedFile:
    df: pd.DataFrame
    file_name: str
    file_hash: str
    encoding: str | None = None
    delimiter: str | None = None
    sheets: list[str] = field(default_factory=list)
    sheet: str | None = None
    notes: list[str] = field(default_factory=list)


@dataclass
class ImportPlan:
    dataset: str
    mapping: dict[str, str | None]
    columns: list[str]
    total: int = 0
    accepted: list[dict] = field(default_factory=list)   # {row_number, raw, mapped, warnings}
    rejected: list[dict] = field(default_factory=list)   # {row_number, raw, reasons}

    @property
    def stats(self) -> dict[str, int]:
        w = [a for a in self.accepted if a["warnings"]]
        tag = TAG_FIELD[self.dataset]
        return {"total_rows": self.total, "accepted": len(self.accepted), "rejected": len(self.rejected), "accepted_with_warnings": len(w),
                "missing_tags": sum(1 for a in self.accepted if not a["mapped"].get(tag)),
                "duplicate_tags_in_file": sum(1 for a in self.accepted if any(x.startswith("Duplicate TAG in file") for x in a["warnings"])),
                "tags_already_in_database": sum(1 for a in self.accepted if any(x.startswith("TAG already exists") for x in a["warnings"]))}


# ------------------------------------------------------------------ upload validation / parsing
def safe_filename(name: str) -> str:
    base = Path(str(name).replace("\\", "/")).name
    base = re.sub(r"[^A-Za-z0-9._-]", "_", base).lstrip(".")
    return base[:120] or "upload"


def validate_upload(filename: str, content: bytes, max_mb: int | None = None) -> str:
    """Validate extension, size and content signature. Returns the sanitized file name or raises ImportValidationError."""
    max_mb = max_mb or config.MAX_UPLOAD_MB
    safe = safe_filename(filename)
    ext = Path(safe).suffix.lower()
    if ext not in ALLOWED_EXT:
        raise ImportValidationError(f"File type '{ext or 'none'}' is not supported. Upload .csv, .xlsx or .xls files.")
    if not content:
        raise ImportValidationError("The file is empty.")
    if len(content) > max_mb * 1024 * 1024:
        raise ImportValidationError(f"File is {len(content) / 1_048_576:.1f} MB; the limit is {max_mb} MB.")
    if ext in _MAGIC and not content.startswith(_MAGIC[ext]):
        raise ImportValidationError(f"The content does not look like a genuine {ext} file (wrong file signature).")
    if ext == ".csv" and (content.startswith(_BAD_CSV_PREFIX) or b"\x00" in content[:8192]):
        raise ImportValidationError("The file is binary (or an executable/archive/document), not a text CSV.")
    return safe


def file_hash(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def list_sheets(content: bytes, ext: str) -> list[str]:
    try:
        return list(pd.ExcelFile(io.BytesIO(content), engine=_excel_engine(ext)).sheet_names)
    except ImportValidationError:
        raise
    except Exception as exc:
        raise ImportValidationError(f"Could not open the Excel workbook: {exc}") from exc


def _excel_engine(ext: str) -> str:
    if ext == ".xls":
        try:
            import xlrd  # noqa: F401
        except ImportError as exc:
            raise ImportValidationError("Legacy .xls files need the optional 'xlrd' package (pip install xlrd). "
                                        "Alternatively save the file as .xlsx or .csv.") from exc
        return "xlrd"
    return "openpyxl"


def _decode(content: bytes, encoding: str | None) -> tuple[str, str, list[str]]:
    notes: list[str] = []
    if encoding:
        try:
            return content.decode(encoding), encoding, notes
        except UnicodeDecodeError as exc:
            raise ImportValidationError(f"The file cannot be decoded as {encoding}: {exc}") from exc
    for enc in ENCODINGS:
        try:
            text = content.decode(enc)
        except UnicodeDecodeError:
            continue
        if enc not in ("utf-8-sig",):
            notes.append(f"File is not UTF-8; decoded as {enc}. Check that accented/Arabic text looks right, or choose another encoding.")
        return text, enc, notes
    raise ImportValidationError("Could not detect a usable text encoding.")


def read_upload(filename: str, content: bytes, sheet: str | None = None, encoding: str | None = None) -> ParsedFile:
    """Parse CSV/Excel into an all-text DataFrame (original values preserved)."""
    safe = validate_upload(filename, content)
    ext = Path(safe).suffix.lower()
    notes: list[str] = []
    try:
        if ext == ".csv":
            text, enc, notes = _decode(content, encoding)
            try:
                delim = csv.Sniffer().sniff(text[:20000], delimiters=",;\t|").delimiter
            except csv.Error:
                delim = ","
            df = pd.read_csv(io.StringIO(text), sep=delim, dtype=str, keep_default_na=False, skip_blank_lines=False, on_bad_lines="error")
            parsed = ParsedFile(df, safe, file_hash(content), encoding=enc, delimiter=delim, notes=notes)
            raw_header = _raw_header(content, ext, text, delim, None)
        else:
            sheets = list_sheets(content, ext)
            sel = sheet if sheet in sheets else sheets[0]
            df = pd.read_excel(io.BytesIO(content), sheet_name=sel, dtype=str, keep_default_na=False, engine=_excel_engine(ext))
            parsed = ParsedFile(df, safe, file_hash(content), sheets=sheets, sheet=sel, notes=notes)
            raw_header = _raw_header(content, ext, None, None, sel)
    except ImportValidationError:
        raise
    except pd.errors.EmptyDataError as exc:
        raise ImportValidationError("The file has no data or header row.") from exc
    except pd.errors.ParserError as exc:
        raise ImportValidationError(f"The file is malformed and was not imported: {exc}") from exc
    except Exception as exc:  # corrupt workbook etc.
        raise ImportValidationError(f"The file could not be read: {exc}") from exc
    df = parsed.df
    df.columns = [str(c).strip() or f"column_{i + 1}" for i, c in enumerate(df.columns)]
    if len(df) == 0:
        raise ImportValidationError("The file has a header but no data rows.")
    if len(df) > MAX_IMPORT_ROWS:
        raise ImportValidationError(f"The file has {len(df):,} rows; the limit is {MAX_IMPORT_ROWS:,}. Split the file.")
    dup = sorted({h for h in raw_header if h and raw_header.count(h) > 1})
    if dup:
        parsed.notes.append(f"The header contains duplicate column names {dup}; the later copies were renamed (e.g. '{dup[0]}.1'). "
                            "Map each copy separately - no column is dropped.")
    return parsed


def _raw_header(content: bytes, ext: str, text: str | None, delim: str | None, sheet: str | None) -> list[str]:
    """Header exactly as written in the file (pandas silently renames duplicates, hiding them)."""
    try:
        if ext == ".csv":
            return [h.strip() for h in next(csv.reader(io.StringIO(text or ""), delimiter=delim or ","))]
        if ext == ".xlsx":
            import openpyxl
            wb = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
            row = next(wb[sheet or wb.sheetnames[0]].iter_rows(min_row=1, max_row=1, values_only=True))
            return ["" if v is None else str(v).strip() for v in row]
    except Exception:
        log.debug("Could not read raw header", exc_info=True)
    return []


def profile_columns(df: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for c in df.columns:
        s = df[c]
        empty = int(s.map(dn.is_empty).sum())
        nonempty = s[~s.map(dn.is_empty)]
        rows.append({"column": c, "non_empty": len(s) - empty, "empty": empty, "empty_%": round(100 * empty / max(len(s), 1), 1),
                     "unique": int(nonempty.nunique()), "detected_type": dn.detect_type(nonempty.head(500).tolist()),
                     "sample": ", ".join(map(str, nonempty.head(3).tolist()))})
    return pd.DataFrame(rows)


# ------------------------------------------------------------------ hierarchy / existing tags
def load_hierarchy(session: Session) -> dict[str, dict]:
    fields = {f.name: f.id for f in session.scalars(select(m.Field))}
    fid_name = {v: k for k, v in fields.items()}
    facs, areas = {}, {}
    fac_key = {}
    for fa in session.scalars(select(m.Facility)):
        facs[(fid_name[fa.field_id], fa.name)] = fa.id
        fac_key[fa.id] = (fid_name[fa.field_id], fa.name)
    for a in session.scalars(select(m.Area)):
        fn, fac = fac_key[a.facility_id]
        areas[(fn, fac, a.name)] = a.id
    return {"fields": fields, "facilities": facs, "areas": areas}


def existing_tag_keys(engine: Engine, dataset: str) -> set[str]:
    model = DATASET_MODELS[dataset]
    col = getattr(model, TAG_FIELD[dataset])
    with session_scope(engine) as s:
        return {k for k in (dn.normalize_tag_key(t) for t in s.scalars(select(col))) if k}


# ------------------------------------------------------------------ planning (dry run, no database writes)
def build_plan(df: pd.DataFrame, dataset: str, mapping: dict[str, str | None], existing_tags: set[str] | frozenset = frozenset(),
               hierarchy: dict | None = None) -> ImportPlan:
    errors, _ = validate_mapping(mapping, dataset)
    if errors:
        raise ImportValidationError("; ".join(errors))
    types = field_types(dataset)
    tag_field = TAG_FIELD[dataset]
    active = {src: tgt for src, tgt in mapping.items() if tgt}
    plan = ImportPlan(dataset, dict(mapping), list(df.columns), total=len(df))
    seen_rows: dict[tuple, int] = {}
    tag_rows: dict[str, list[dict]] = {}

    for i, rec in enumerate(df.astype(object).where(df.notna(), None).to_dict("records")):
        rownum = i + 2  # sheet/file row number, header = row 1
        raw = {k: v for k, v in rec.items()}
        if all(dn.is_empty(v) for v in raw.values()):
            plan.rejected.append({"row_number": rownum, "raw": raw, "reasons": ["Empty row"]})
            continue
        mapped: dict[str, Any] = {}
        reasons: list[str] = []
        warnings: list[str] = []
        for src, tgt in active.items():
            v = raw.get(src)
            pytype, maxlen = types[tgt]
            if dn.is_empty(v):
                mapped[tgt] = None
                continue
            try:
                if pytype is float:
                    val: Any = dn.to_float(v)
                elif pytype is int:
                    val = dn.to_int(v)
                elif pytype is date:
                    val = dn.to_date(v)
                else:
                    val = dn.clean_text(v, strip=(tgt != tag_field))
                    if maxlen and len(val) > maxlen:
                        raise ValueError(f"text is {len(val)} characters; maximum is {maxlen}")
                    if dn.looks_like_formula(val):
                        warnings.append(f"'{src}' looks like a spreadsheet formula; stored as inert text")
            except ValueError as exc:
                reasons.append(f"Column '{src}' -> {tgt}: {exc}")
                continue
            if tgt in UNIT_FIELDS and isinstance(val, str):
                canon = uc.normalize_unit(val, UNIT_FIELDS[tgt])
                if canon:
                    val = canon
                else:
                    warnings.append(f"Unrecognised unit '{val}' in {tgt}")
            mapped[tgt] = val
        if reasons:
            plan.rejected.append({"row_number": rownum, "raw": raw, "reasons": reasons})
            continue
        key = tuple(sorted((k, str(v)) for k, v in mapped.items()))
        if key in seen_rows:
            plan.rejected.append({"row_number": rownum, "raw": raw, "reasons": [f"Exact duplicate of source row {seen_rows[key]}"]})
            continue
        seen_rows[key] = rownum

        tag = mapped.get(tag_field)
        if not tag:
            warnings.append("Missing TAG / identifier")
        else:
            if tag != tag.strip():
                warnings.append("TAG has leading/trailing whitespace (kept as-is for TAG validation)")
            k = dn.normalize_tag_key(tag)
            if k in existing_tags:
                warnings.append("TAG already exists in the database")
        if hierarchy:
            f_, fa_, a_ = mapped.get("field"), mapped.get("facility"), mapped.get("area")
            if f_ and f_ not in hierarchy["fields"]:
                warnings.append(f"Unknown field '{f_}'")
            elif f_ and fa_ and (f_, fa_) not in hierarchy["facilities"]:
                warnings.append(f"Unknown facility '{fa_}' for field '{f_}'")
            elif f_ and fa_ and a_ and (f_, fa_, a_) not in hierarchy["areas"]:
                warnings.append(f"Unknown area '{a_}'")
        entry = {"row_number": rownum, "raw": raw, "mapped": mapped, "warnings": warnings}
        plan.accepted.append(entry)
        if tag:
            tag_rows.setdefault(dn.normalize_tag_key(tag), []).append(entry)
    for group in tag_rows.values():  # every row of a duplicate group gets the full list of rows
        if len(group) > 1:
            rows_txt = ", ".join(str(e["row_number"]) for e in group)
            for e in group:
                e["warnings"].append(f"Duplicate TAG in file (rows {rows_txt})")
    return plan


# ------------------------------------------------------------------ commit
def new_batch_code() -> str:
    return f"IMP-{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:4].upper()}"


def _jsonable(d: dict | None) -> dict | None:
    if d is None:
        return None
    return {k: (v.isoformat() if isinstance(v, (date, datetime)) else v) for k, v in d.items()}


def commit_plan(session: Session, plan: ImportPlan, *, file_name: str, file_hash_: str | None, encoding: str | None, imported_by: str,
                is_fictional: bool, notes: str | None = None) -> m.ImportBatch:
    batch = m.ImportBatch(batch_code=new_batch_code(), file_name=file_name, file_hash=file_hash_, target_dataset=plan.dataset, encoding=encoding,
                          status="Pending", row_count=plan.total, imported_by=imported_by, notes=notes)
    session.add(batch)
    session.flush()
    hier = load_hierarchy(session)
    rows = sorted(plan.accepted + plan.rejected, key=lambda r: r["row_number"])
    srcs, by_row = [], {}
    for r in rows:
        rejected = "reasons" in r
        s = m.SourceRecord(batch_id=batch.id, dataset=plan.dataset, row_number=r["row_number"], raw_data=r["raw"], mapped_data=_jsonable(r.get("mapped")),
                           status="Rejected" if rejected else "Accepted", rejection_reason="; ".join(r["reasons"]) if rejected else None)
        srcs.append(s)
        by_row[r["row_number"]] = s
    session.add_all(srcs)
    session.flush()
    model = DATASET_MODELS[plan.dataset]
    objs = []
    for r in plan.accepted:
        kw = dict(r["mapped"])
        f_, fa_, a_ = kw.pop("field", None), kw.pop("facility", None), kw.pop("area", None)
        kw["field_id"] = hier["fields"].get(f_)
        kw["facility_id"] = hier["facilities"].get((f_, fa_))
        kw["area_id"] = hier["areas"].get((f_, fa_, a_))
        objs.append(model(import_batch_id=batch.id, source_record_id=by_row[r["row_number"]].id, is_fictional=is_fictional, **kw))
    session.add_all(objs)
    session.flush()
    batch.accepted_count, batch.rejected_count = len(plan.accepted), len(plan.rejected)
    batch.status = "Completed" if not plan.rejected else "Completed with rejections"
    batch.completed_at = m.utcnow()
    log_action(session, "import_completed", "import_batch", batch.batch_code,
               {"dataset": plan.dataset, "accepted": batch.accepted_count, "rejected": batch.rejected_count, "file": file_name}, username=imported_by)
    return batch


def _store_original(batch_code: str, safe_name: str, content: bytes) -> Path | None:
    config.IMPORT_DIR.mkdir(parents=True, exist_ok=True)
    dest = (config.IMPORT_DIR / f"{batch_code}_{safe_filename(safe_name)}").resolve()
    if not dest.is_relative_to(config.IMPORT_DIR.resolve()):  # path-traversal guard
        return None
    dest.write_bytes(content)
    return dest


def run_import(engine: Engine, plan: ImportPlan, *, file_name: str, content: bytes, encoding: str | None, imported_by: str = "data.steward",
               is_fictional: bool = True) -> dict[str, Any]:
    """Commit a plan atomically; on failure roll back everything and log a Failed batch."""
    fh = file_hash(content)
    try:
        with session_scope(engine) as s:
            b = commit_plan(s, plan, file_name=file_name, file_hash_=fh, encoding=encoding, imported_by=imported_by, is_fictional=is_fictional)
            result = {"batch_id": b.id, "batch_code": b.batch_code, "accepted": b.accepted_count, "rejected": b.rejected_count, "status": b.status}
    except Exception as exc:
        record_failed_batch(engine, plan, file_name, fh, encoding, imported_by, str(exc))
        raise ImportFailed(f"Import failed and was rolled back; no records were saved. Reason: {exc}") from exc
    try:
        _store_original(result["batch_code"], file_name, content)
    except OSError:
        log.exception("Could not store original upload copy")
    return result


def record_failed_batch(engine: Engine, plan: ImportPlan, file_name: str, fh: str | None, encoding: str | None, user: str, error: str) -> None:
    try:
        with session_scope(engine) as s:
            s.add(m.ImportBatch(batch_code=new_batch_code(), file_name=file_name, file_hash=fh, target_dataset=plan.dataset, encoding=encoding,
                                status="Failed", row_count=plan.total, imported_by=user, completed_at=m.utcnow(), notes=error[:2000]))
            log_action(s, "import_failed", "import_batch", None, {"file": file_name, "error": error[:500]}, username=user)
    except Exception:
        log.exception("Could not record failed import batch")


# ------------------------------------------------------------------ history & reports
def list_batches(engine: Engine) -> pd.DataFrame:
    with engine.connect() as c:
        return pd.read_sql("SELECT id, batch_code, file_name, target_dataset AS dataset, status, row_count, accepted_count, rejected_count, "
                           "encoding, imported_by, started_at, completed_at, notes FROM import_batches ORDER BY id DESC", c)


def file_already_imported(engine: Engine, fh: str) -> bool:
    with session_scope(engine) as s:
        return (s.scalar(select(func.count()).select_from(m.ImportBatch).where(m.ImportBatch.file_hash == fh, m.ImportBatch.status.like("Completed%"))) or 0) > 0


def rejected_df_from_plan(plan: ImportPlan) -> pd.DataFrame:
    rows = [{"source_row": r["row_number"], "rejection_reason": "; ".join(r["reasons"]), **r["raw"]} for r in plan.rejected]
    return pd.DataFrame(rows)


def rejected_df_from_batch(engine: Engine, batch_id: int) -> pd.DataFrame:
    with engine.connect() as c:
        df = pd.read_sql(text("SELECT row_number AS source_row, rejection_reason, raw_data FROM source_records "
                             "WHERE batch_id = :b AND status = 'Rejected' ORDER BY row_number"), c, params={"b": batch_id})
    if df.empty:
        return df
    import json
    raw = pd.DataFrame([json.loads(x) if isinstance(x, str) else x for x in df.pop("raw_data")])
    return pd.concat([df.reset_index(drop=True), raw], axis=1)


def rejected_report_xlsx(df: pd.DataFrame, title: str = "Rejected records") -> bytes:
    """Excel rejected-record report (all cells written as strings, so formula-like text is never evaluated)."""
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="xlsxwriter", engine_kwargs={"options": {"strings_to_formulas": False, "strings_to_urls": False}}) as xw:
        out = df.copy().astype(object).where(df.notna(), "")
        out.to_excel(xw, sheet_name="Rejected", index=False)
        ws, wb = xw.sheets["Rejected"], xw.book
        hdr = wb.add_format({"bold": True, "bg_color": "#0B5394", "font_color": "#FFFFFF", "border": 1})
        for j, c in enumerate(out.columns):
            ws.write(0, j, str(c), hdr)
            ws.set_column(j, j, min(max(len(str(c)) + 2, 12), 45))
        ws.freeze_panes(1, 0)
        if len(out):
            ws.autofilter(0, 0, len(out), len(out.columns) - 1)
        ws.write(len(out) + 2, 0, f"{title} - generated {datetime.now():%Y-%m-%d %H:%M}. Fictional/demo data unless stated otherwise.")
    return buf.getvalue()


def rejected_csv_bytes(df: pd.DataFrame) -> bytes:
    safe = df.copy()
    for c in safe.columns:
        safe[c] = safe[c].map(dn.sanitize_for_export)
    return safe.to_csv(index=False).encode("utf-8-sig")
