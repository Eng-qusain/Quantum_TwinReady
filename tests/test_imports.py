from datetime import date
from pathlib import Path

import pandas as pd
import pytest
from sqlalchemy import func, select

import config
from database import models as m
from database.connection import session_scope
from database.seed import seed_sample_data
from modules import import_manager as im
from modules.column_mapper import suggest_mapping, target_fields, validate_mapping
from services import data_normalization as dn
from services import sample_data
from services import unit_conversion as uc

SAMPLE = Path(config.SAMPLE_DIR)


@pytest.fixture(scope="module", autouse=True)
def legacy_files():
    sample_data.generate(SAMPLE)


@pytest.fixture()
def seeded(engine, tmp_path):
    with session_scope(engine) as s:
        seed_sample_data(s, tmp_path)
    return engine


@pytest.fixture()
def tmp_imports(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "IMPORT_DIR", tmp_path / "imports")


def _count(engine, model):
    with session_scope(engine) as s:
        return s.scalar(select(func.count()).select_from(model))


# ---------------------------------------------------------------- normalization
def test_date_parsing_is_dayfirst_and_rejects_impossible():
    assert dn.to_date("05/03/2025") == date(2025, 3, 5)
    assert dn.to_date("2025-03-05 00:00:00") == date(2025, 3, 5)
    with pytest.raises(ValueError):
        dn.to_date("31/02/2025")


def test_number_parsing():
    assert dn.to_float("12,5") == 12.5 and dn.to_float("1,234.5") == 1234.5
    with pytest.raises(ValueError):
        dn.to_float("12 bar")


def test_empty_tokens_and_type_detection():
    assert all(dn.is_empty(x) for x in ["", " N/A ", None, "null", float("nan")])
    assert dn.detect_type(["1", "2"]) == "integer" and dn.detect_type(["1.5", "2"]) == "decimal"
    assert dn.detect_type(["01/02/2024"]) == "date" and dn.detect_type(["abc"]) == "text"


def test_unit_normalization_and_conversion():
    assert uc.normalize_unit("BAR", "pressure") == "bar" and uc.normalize_unit("°C", "temperature") == "degC"
    assert uc.normalize_unit("furlongs") is None
    assert uc.convert_pressure(100, "kPa", "bar") == pytest.approx(1.0)


# ---------------------------------------------------------------- upload validation
def test_upload_validation_rules():
    assert im.safe_filename("../../etc/passwd.csv") == "passwd.csv"
    with pytest.raises(im.ImportValidationError, match="not supported"):
        im.validate_upload("run.exe", b"data")
    with pytest.raises(im.ImportValidationError, match="empty"):
        im.validate_upload("a.csv", b"")
    with pytest.raises(im.ImportValidationError, match="limit"):
        im.validate_upload("a.csv", b"x" * (2 * 1024 * 1024), max_mb=1)
    with pytest.raises(im.ImportValidationError, match="signature"):
        im.validate_upload("fake.xlsx", b"just text")
    with pytest.raises(im.ImportValidationError, match="binary"):
        im.validate_upload("evil.csv", b"MZ\x90\x00 executable")


def test_malformed_csv_is_rejected_not_truncated():
    with pytest.raises(im.ImportValidationError, match="malformed"):
        im.read_upload("bad.csv", b"a,b\n1,2\n3,4,5,6\n")


def test_legacy_csv_detects_encoding_delimiter_and_reads_arabic():
    p = im.read_upload("legacy_equipment_export.csv", (SAMPLE / "legacy_equipment_export.csv").read_bytes())
    assert p.encoding == "cp1256" and p.delimiter == ";" and p.notes
    assert "\u0645" in p.df["REMARKS"].iloc[0]  # Arabic decoded correctly
    assert len(im.profile_columns(p.df)) == len(p.df.columns)


def test_xlsx_roundtrip_and_sheets(tmp_path):
    f = tmp_path / "x.xlsx"
    pd.DataFrame({"TAG_NO": ["P-1"], "X": ["1"]}).to_excel(f, index=False)
    p = im.read_upload("x.xlsx", f.read_bytes())
    assert p.sheets and list(p.df.columns) == ["TAG_NO", "X"]


# ---------------------------------------------------------------- mapping
def test_mapping_suggestions_match_spec_examples():
    s = suggest_mapping(["TAG_NO", "EQUIP_NAME", "P_AND_ID", "REMARKS"], "equipment")
    assert s == {"TAG_NO": "equipment_tag", "EQUIP_NAME": "equipment_name", "P_AND_ID": "pid_reference", "REMARKS": None}


def test_mapping_validation():
    errs, warns = validate_mapping({"A": "equipment_name", "B": "equipment_name"}, "equipment")
    assert any("more than one" in e for e in errs) and any("identifier" in e for e in errs)
    errs, warns = validate_mapping({"A": "equipment_tag", "B": None}, "equipment")
    assert not errs and warns
    assert target_fields("equipment")[0] == "equipment_tag"


# ---------------------------------------------------------------- plan
def _legacy_plan(engine=None):
    p = im.read_upload("legacy_equipment_export.csv", (SAMPLE / "legacy_equipment_export.csv").read_bytes())
    mapping = suggest_mapping(list(p.df.columns), "equipment")
    existing = im.existing_tag_keys(engine, "equipment") if engine is not None else set()
    hier = None
    if engine is not None:
        with session_scope(engine) as s:
            hier = im.load_hierarchy(s)
    return p, mapping, im.build_plan(p.df, "equipment", mapping, existing, hier)


def test_plan_rejects_and_warns_but_never_loses_rows(seeded):
    p, mapping, plan = _legacy_plan(seeded)
    assert plan.total == len(p.df) == len(plan.accepted) + len(plan.rejected)
    reasons = " | ".join(" ".join(r["reasons"]) for r in plan.rejected)
    assert "Empty row" in reasons and "12 bar" in reasons and "Exact duplicate" in reasons
    st = plan.stats
    assert st["missing_tags"] >= 1 and st["tags_already_in_database"] >= 1 and st["duplicate_tags_in_file"] >= 2
    allw = " | ".join(w for a in plan.accepted for w in a["warnings"])
    assert "formula" in allw and "Unrecognised unit" in allw and "whitespace" in allw
    names = [a["mapped"]["equipment_name"] for a in plan.accepted]
    assert not any(n == "N/A" for n in names)  # N/A treated as empty
    assert all(a["mapped"]["pressure_unit"] in (None, "bar", "furlongs") for a in plan.accepted)  # BAR normalised


def test_tag_whitespace_is_preserved_for_validation(seeded):
    _, _, plan = _legacy_plan(seeded)
    assert any((a["mapped"]["equipment_tag"] or "").startswith(" ") for a in plan.accepted)


def test_plan_requires_tag_mapping():
    df = pd.DataFrame({"X": ["1"]})
    with pytest.raises(im.ImportValidationError):
        im.build_plan(df, "equipment", {"X": "equipment_name"})


def test_documents_xlsx_bad_date_rejected(seeded):
    p = im.read_upload("legacy_documents.xlsx", (SAMPLE / "legacy_documents.xlsx").read_bytes())
    mapping = suggest_mapping(list(p.df.columns), "documents")
    assert mapping["DOC_NO"] == "document_number" and mapping["ISSUE_DT"] == "issue_date"
    plan = im.build_plan(p.df, "documents", mapping)
    assert len(plan.rejected) == 1 and "31/02/2025" in plan.rejected[0]["reasons"][0]
    assert plan.accepted[0]["mapped"]["issue_date"] == date.fromisoformat("-".join(reversed(p.df["ISSUE_DT"].iloc[0].split("/"))))


# ---------------------------------------------------------------- commit
def test_commit_stores_everything_and_only_accepted_in_register(seeded, tmp_imports):
    content = (SAMPLE / "legacy_equipment_export.csv").read_bytes()
    p, mapping, plan = _legacy_plan(seeded)
    before_eq = _count(seeded, m.Equipment)
    before_src = _count(seeded, m.SourceRecord)
    res = im.run_import(seeded, plan, file_name=p.file_name, content=content, encoding=p.encoding, is_fictional=True)
    assert res["accepted"] == len(plan.accepted) and res["rejected"] == len(plan.rejected)
    assert _count(seeded, m.Equipment) == before_eq + len(plan.accepted)
    assert _count(seeded, m.SourceRecord) == before_src + p.df.shape[0]   # every row stored, rejected included
    with session_scope(seeded) as s:
        rej = s.scalars(select(m.SourceRecord).where(m.SourceRecord.batch_id == res["batch_id"], m.SourceRecord.status == "Rejected")).all()
        assert len(rej) == len(plan.rejected) and all(r.rejection_reason for r in rej)
        acc = s.scalars(select(m.SourceRecord).where(m.SourceRecord.batch_id == res["batch_id"], m.SourceRecord.status == "Accepted")).first()
        assert "REMARKS" in acc.raw_data and acc.raw_data["TAG_NO"]  # unmapped column + original names preserved
        eq = s.scalars(select(m.Equipment).where(m.Equipment.import_batch_id == res["batch_id"])).first()
        assert eq.field_id is not None and eq.source_record_id is not None
        assert s.scalar(select(func.count()).select_from(m.AuditLog).where(m.AuditLog.action == "import_completed")) == 1
    assert list(config.IMPORT_DIR.glob(f"{res['batch_code']}_*"))  # original file kept
    hist = im.list_batches(seeded)
    assert hist.iloc[0]["batch_code"] == res["batch_code"] and hist.iloc[0]["status"] == "Completed with rejections"
    assert im.file_already_imported(seeded, im.file_hash(content))
    rep = im.rejected_df_from_batch(seeded, res["batch_id"])
    assert len(rep) == len(plan.rejected) and "rejection_reason" in rep.columns
    assert im.rejected_report_xlsx(rep)[:2] == b"PK"


def test_failed_commit_rolls_back_and_logs_failed_batch(seeded, tmp_imports):
    _, _, plan = _legacy_plan(seeded)
    plan.accepted[3]["mapped"]["bogus_column"] = "boom"   # forces an error mid-transaction
    before = {t: _count(seeded, t) for t in (m.Equipment, m.SourceRecord)}
    with pytest.raises(im.ImportFailed):
        im.run_import(seeded, plan, file_name="x.csv", content=b"a", encoding="utf-8")
    assert {t: _count(seeded, t) for t in (m.Equipment, m.SourceRecord)} == before   # nothing partial
    assert im.list_batches(seeded).iloc[0]["status"] == "Failed"


def test_rejected_exports_neutralise_formulas():
    df = pd.DataFrame({"source_row": [2], "rejection_reason": ["x"], "EQUIP_NAME": ["=cmd|' /C calc'!A0"]})
    assert b"'=cmd" in im.rejected_csv_bytes(df)


def test_dataset_suggestion_from_columns():
    from modules.column_mapper import suggest_dataset
    eq = im.read_upload("legacy_equipment_export.csv", (SAMPLE / "legacy_equipment_export.csv").read_bytes())
    docs = im.read_upload("legacy_documents.xlsx", (SAMPLE / "legacy_documents.xlsx").read_bytes())
    assert suggest_dataset(list(eq.df.columns)) == "equipment"
    assert suggest_dataset(list(docs.df.columns)) == "documents"


def test_duplicate_headers_are_reported_not_hidden(tmp_path):
    p = im.read_upload("d.csv", b"TAG,A,A\nP-1,x,y\n")
    assert any("duplicate column names" in n for n in p.notes) and list(p.df.columns) == ["TAG", "A", "A.1"]
    f = tmp_path / "d.xlsx"
    import openpyxl
    wb = openpyxl.Workbook(); wb.active.append(["TAG", "B", "B"]); wb.active.append(["P-1", "1", "2"]); wb.save(f)
    assert any("duplicate column names" in n for n in im.read_upload("d.xlsx", f.read_bytes()).notes)


def test_duplicate_tag_group_lists_all_rows():
    df = pd.DataFrame({"TAG": ["P-1", "p1", "P-2", "P_1"], "N": ["a", "b", "c", "d"]})
    plan = im.build_plan(df, "equipment", {"TAG": "equipment_tag", "N": "equipment_name"})
    dups = [a for a in plan.accepted if any("Duplicate TAG" in w for w in a["warnings"])]
    assert len(dups) == 3 and all("rows 2, 3, 5" in w for a in dups for w in a["warnings"])


def test_document_extract_file_maps_to_its_own_dataset():
    from modules.column_mapper import suggest_dataset
    p = im.read_upload("legacy_datasheet_extracts.csv", (SAMPLE / "legacy_datasheet_extracts.csv").read_bytes())
    assert suggest_dataset(list(p.df.columns)) == "doc_extracts"
    m_ = suggest_mapping(list(p.df.columns), "doc_extracts")
    assert m_["DOC_NO"] == "document_number" and m_["TAG_NO"] == "tag" and m_["REV"] == "document_revision" and m_["DES_PRESS"] == "design_pressure"
