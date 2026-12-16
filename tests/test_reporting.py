"""Phase 6: the eight reports (content, Excel structure and safety, PDF, scope, consistency with the engines, read-only)."""
import io
import shutil
import subprocess
import time
from datetime import date, datetime, timedelta

import openpyxl
import pandas as pd
import pytest
from sqlalchemy import func, select, text

import config
from database import models as m
from database.connection import session_scope
from modules import issue_manager as im
from modules import quality_engine as qe
from modules import reconciliation as rc
from modules import report_render as rr
from modules import reporting as rp

KEYS = list(rp.REPORTS)
ID_COLS = {"record_id", "tag", "issue_code", "exception_key", "run_code", "register_record_id", "related_tag", "normalized_tag", "model_object_id", "kpi", "rule_code", "check_code"}


@pytest.fixture(scope="module")
def data(tmp_path_factory):
    from tests.conftest import make_seeded_engine
    eng = make_seeded_engine(tmp_path_factory.mktemp("rep"))
    return eng, rp.load_report_data(eng, None, "tester", datetime(2026, 12, 11, 10, 30))


def pdf_text(blob: bytes) -> str | None:
    if not shutil.which("pdftotext"):
        return None
    return subprocess.run(["pdftotext", "-layout", "-", "-"], input=blob, capture_output=True, check=True).stdout.decode("utf-8", "replace")


# ------------------------------------------------------------------ required content of every report
@pytest.mark.parametrize("key", KEYS)
def test_every_report_has_the_required_parts(data, key):
    eng, d = data
    r = rp.build_report(key, d)
    assert r.title and r.generated_at == datetime(2026, 12, 11, 10, 30) and r.dataset and r.scope_text.endswith(".")
    assert r.kpis and r.rules and r.sections is not None and isinstance(r.actions, pd.DataFrame)
    assert list(r.actions.columns) == ["priority", "records", "action"]
    assert any(ID_COLS & set(s.data.columns) for s in r.sections), "detail sections must carry record identifiers"
    assert not r.actions.empty or key in ("issue_register",)
    names = [s.name for s in r.sections]
    assert len(names) == len(set(names))


def test_report_titles_match_the_specification(data):
    assert [rp.REPORTS[k][0] for k in KEYS] == ["Engineering Asset Register", "TAG Validation Report", "Data Quality Assessment", "Engineering Reconciliation Report",
                                                 "Missing and Duplicate Data Report", "Digital Twin Readiness Report", "Data Issue Register", "Weekly Data Quality Summary"]


def test_unknown_report_and_format_are_rejected(data):
    eng, d = data
    with pytest.raises(ValueError):
        rp.build_report("nope", d)
    with pytest.raises(ValueError):
        rp.render(rp.build_report("tag_validation", d), "docx")


# ------------------------------------------------------------------ numbers agree with the engines
def test_reports_agree_with_the_engines(data):
    eng, d = data
    kr = qe.summarize(d.fres, d.weights)
    dq = rp.build_report("data_quality", d)
    assert {k.name: k.value for k in dq.kpis}["Overall data quality score (%)"] == pytest.approx(kr.overall)
    assert {k.name: k.value for k in dq.kpis}["Records with a Critical or High finding"] == kr.records_with_critical_or_high
    assert len(next(s for s in dq.sections if s.name == "Findings").data) == len(d.fres.findings)
    ar = rp.build_report("asset_register", d)
    assert len(next(s for s in ar.sections if s.name == "Asset register").data) == 252
    tag = rp.build_report("tag_validation", d)
    ts = qe.tag_summary(d.fres)
    assert {k.name: k.value for k in tag.kpis}["Valid TAGs"] == ts["valid_tags"]
    rec = rp.build_report("reconciliation", d)
    assert len(next(s for s in rec.sections if s.name == "Exceptions").data) == len(rc.reconcile(d.frames).exceptions)
    tw = rp.build_report("twin_readiness", d)
    assert {k.name: k.value for k in tw.kpis}["Overall readiness"] == d.twin.summary["overall_status"]
    assert len(next(s for s in tw.sections if s.name == "Asset readiness").data) == d.twin.summary["in_scope"]
    md = rp.build_report("missing_duplicate", d)
    assert len(next(s for s in md.sections if s.name == "Missing attributes").data) == (d.fres.cells["filled"] < d.fres.cells["required"]).sum()


def test_findings_in_every_detail_row_have_identifiers_and_corrections(data):
    eng, d = data
    f = next(s for s in rp.build_report("data_quality", d).sections if s.name == "Findings").data
    assert f[["record_table", "record_id", "rule_code", "severity", "description", "recommended_correction"]].notna().all().all()


# ------------------------------------------------------------------ Excel
@pytest.mark.parametrize("key", KEYS)
def test_excel_structure(data, key):
    eng, d = data
    r = rp.build_report(key, d)
    wb = openpyxl.load_workbook(io.BytesIO(rr.to_xlsx(r)))
    assert wb.sheetnames[0] == "Summary"
    ws = wb["Summary"]
    text_ = " ".join(str(c.value) for row in ws.iter_rows() for c in row if c.value)
    for needle in (r.title, "Generated", "Dataset / import batch", "Summary KPIs", "Applied rules and settings", "Recommended actions", config.DISCLAIMER[:40]):
        assert needle in text_, needle
    expected = [s for s in r.sections if s.sheet]
    assert len(wb.sheetnames) - 1 == len(expected)
    for sec, name in zip(expected, wb.sheetnames[1:]):
        sh = wb[name]
        assert sh.freeze_panes == "A2"
        assert [c.value for c in sh[1]] == [str(c) for c in sec.data.columns]
        assert sh.max_row == len(sec.data) + 1
        if len(sec.data):
            assert sh.auto_filter.ref and sh.auto_filter.ref.startswith("A1:")
    fonts = {c.font.name for row in ws.iter_rows() for c in row if c.value}
    assert fonts == {"Arial"}


def test_excel_formats_and_conditional_formatting(data):
    eng, d = data
    wb = openpyxl.load_workbook(io.BytesIO(rr.to_xlsx(rp.build_report("data_quality", d))))
    sh = wb["Findings"]
    heads = [c.value for c in sh[1]]
    assert "severity" in heads and sh.conditional_formatting, "severity colouring expected"
    assert any(len(r.rules) for r in sh.conditional_formatting)
    k = wb["KPI summary"]
    score = [c.value for c in k[1]].index("score_pct") + 1
    assert k.cell(2, score).number_format == "0.0"
    wb2 = openpyxl.load_workbook(io.BytesIO(rr.to_xlsx(rp.build_report("twin_readiness", d))))
    ws = wb2["Asset readiness"]
    h = [c.value for c in ws[1]]
    assert ws.cell(2, h.index("record_id") + 1).number_format == "0" and any(len(r.rules) for r in ws.conditional_formatting)
    lk = wb2["Model object link problems"]
    dup_col = [c.value for c in lk[1]].index("duplicate_id") + 1
    assert {lk.cell(i, dup_col).value for i in range(2, lk.max_row + 1)} <= {"Yes", "No"}
    rules = [r for cf in lk.conditional_formatting for r in cf.rules]
    assert any(r.formula == ['"Yes"'] for r in rules), "duplicate flag must be highlighted for the text it actually contains"


def test_excel_never_contains_formulas_even_for_hostile_text(data):
    eng, d = data
    r = rp.build_report("tag_validation", d)
    evil = ['=HYPERLINK("http://evil","x")', "+SUM(1+1)", "@cmd", "-2+3", "=1+1"]
    r.sections.append(rp.Section("Hostile", pd.DataFrame({"tag": evil, "note": evil, "n": range(5)})))
    r.kpis.append(rp.Kpi("=1+1", "=2+2", "@x"))
    wb = openpyxl.load_workbook(io.BytesIO(rr.to_xlsx(r)))
    cells = [c for ws in wb.worksheets for row in ws.iter_rows() for c in row if c.value is not None]
    assert not [c for c in cells if c.data_type == "f"]
    h = wb["Hostile"]
    assert [h.cell(i, 1).value for i in range(2, 7)] == evil and all(h.cell(i, 1).data_type == "s" for i in range(2, 7))


def test_excel_handles_empty_sections_long_text_and_duplicate_sheet_names(data):
    eng, d = data
    r = rp.build_report("tag_validation", d)
    r.sections += [rp.Section("Rule summary", pd.DataFrame({"a": ["x" * 40000]})), rp.Section("Bad/name:[1]?", pd.DataFrame(columns=["c"]))]
    wb = openpyxl.load_workbook(io.BytesIO(rr.to_xlsx(r)))
    assert len(set(n.lower() for n in wb.sheetnames)) == len(wb.sheetnames) and all(len(n) <= 31 for n in wb.sheetnames)
    long = [ws for ws in wb.worksheets if ws.max_row == 2 and ws.cell(2, 1).value and len(str(ws.cell(2, 1).value)) > 1000][0]
    assert str(long.cell(2, 1).value).endswith("[truncated]")


# ------------------------------------------------------------------ PDF
@pytest.mark.parametrize("key", KEYS)
def test_pdf_renders_with_required_parts(data, key):
    eng, d = data
    r = rp.build_report(key, d)
    blob = rr.to_pdf(r)
    assert blob[:5] == b"%PDF-" and len(blob) > 3000
    t = pdf_text(blob)
    if t:
        for needle in (r.title, "Generated", "Summary KPIs", "Applied rules", "Recommended actions", "FICTIONAL"):
            assert needle in t, needle


def test_pdf_escapes_markup_and_states_truncation(data):
    eng, d = data
    r = rp.build_report("tag_validation", d)
    big = pd.DataFrame({"tag": [f"P&ID <b>{i}</b> & more" for i in range(300)], "severity": ["High"] * 300})
    r.sections.append(rp.Section("Big table", big, "x < y & z", pdf_max_rows=40))
    blob = rr.to_pdf(r)
    t = pdf_text(blob)
    if t:
        assert "Showing the first 40 of 300 rows" in t and "P&ID <b>0</b> & more" in t


def test_pdf_cut_rows_are_all_in_excel(data):
    eng, d = data
    r = rp.build_report("data_quality", d)
    sec = next(s for s in r.sections if s.name == "Findings")
    assert len(sec.data) > 0
    wb = openpyxl.load_workbook(io.BytesIO(rr.to_xlsx(r)))
    assert wb["Findings"].max_row == len(sec.data) + 1


# ------------------------------------------------------------------ scope
def test_field_scope_limits_every_supported_report(data):
    eng, d = data
    fld = "Samah Field"
    sd = rp.load_report_data(eng, rp.ReportScope(fields=[fld]), "tester", d.generated_at)
    ar = next(s for s in rp.build_report("asset_register", sd).sections if s.name == "Asset register").data
    assert len(ar) < 252 and set(ar["field"]) == {fld}
    assert fld in rp.build_report("data_quality", sd).scope_text
    ex = next(s for s in rp.build_report("reconciliation", sd).sections if s.name == "Exceptions").data
    assert set(ex["field"].dropna()) <= {fld} and 0 < len(ex) < len(d.recon)
    tw = next(s for s in rp.build_report("twin_readiness", sd).sections if s.name == "Asset readiness").data
    assert set(tw["field"]) == {fld}


def test_empty_scope_still_builds_and_renders_everything(data):
    eng, d = data
    sd = rp.load_report_data(eng, rp.ReportScope(date_from=date(2099, 1, 1)), "tester", d.generated_at)
    for k in KEYS:
        r = rp.build_report(k, sd)
        assert rr.to_xlsx(r)[:2] == b"PK" and rr.to_pdf(r)[:5] == b"%PDF-"
    sd = rp.load_report_data(eng, rp.ReportScope(fields=["No Such Field"]), "tester", d.generated_at)
    for k in KEYS:
        rr.to_pdf(rp.build_report(k, sd))


def test_batch_scope_is_named_in_the_report(tmp_path):
    from tests.conftest import make_seeded_engine
    eng = make_seeded_engine(tmp_path)
    with eng.connect() as c:
        b = pd.read_sql(text("SELECT id, batch_code FROM import_batches"), c)
    if b.empty:
        pytest.skip("sample data has no import batch")
    d = rp.load_report_data(eng, rp.ReportScope(batch_ids=[int(b["id"].iloc[0])]))
    assert b["batch_code"].iloc[0] in rp.build_report("data_quality", d).dataset


# ------------------------------------------------------------------ weekly, issues, read-only, audit
def test_weekly_summary_compares_with_the_last_saved_run(tmp_path):
    from tests.conftest import make_seeded_engine
    eng = make_seeded_engine(tmp_path)
    qe.run_validation(eng, "tester")
    d = rp.load_report_data(eng, rp.ReportScope(week_ending=date.today() + timedelta(days=20)), "tester")
    k = {x.name: x for x in rp.build_report("weekly_summary", d).kpis}
    assert k["Change vs last saved run before this week (points)"].value == pytest.approx(0.0)
    d2 = rp.load_report_data(eng, rp.ReportScope(week_ending=date.today()), "tester")
    k2 = {x.name: x for x in rp.build_report("weekly_summary", d2).kpis}
    assert k2["Change vs last saved run before this week (points)"].value is None and k2["Validation runs saved this week"].value == 1


def test_issue_register_and_weekly_after_raising_issues(tmp_path):
    from tests.conftest import make_seeded_engine
    eng = make_seeded_engine(tmp_path)
    res = qe.run_engine(qe.load_frames(eng))
    with session_scope(eng) as s:
        out = im.issues_from_findings(s, res.findings.head(6), res.records, "tester")
    d = rp.load_report_data(eng, None, "tester")
    r = rp.build_report("issue_register", d)
    reg = next(s for s in r.sections if s.name == "Issue register").data
    assert len(reg) == out["created"] == 6 and {"record_id", "approved_correction", "evidence", "closure_date", "reviewed_by"} <= set(reg.columns)
    hist = next(s for s in r.sections if s.name == "Issue history").data
    assert len(hist) >= 6 and not r.actions.empty
    wk = {x.name: x.value for x in rp.build_report("weekly_summary", d).kpis}
    assert wk["Issues opened this week"] == 6 and wk["Open issues now"] == 6
    assert rr.to_xlsx(r)[:2] == b"PK" and rr.to_pdf(r)[:5] == b"%PDF-"


def test_building_reports_never_changes_data_but_logs_generation(tmp_path):
    from tests.conftest import make_seeded_engine
    eng = make_seeded_engine(tmp_path)
    tables = ["assets", "wells", "equipment", "model_objects", "data_quality_issues", "validation_runs", "reconciliation_reviews", "twin_readiness_runs"]
    before = {t: pd.read_sql(f"SELECT * FROM {t}", eng) for t in tables}
    for k in KEYS:
        rp.generate(eng, k, "xlsx", user="tester")
    rp.generate(eng, "data_quality", "pdf", user="tester")
    for t in tables:
        pd.testing.assert_frame_equal(before[t], pd.read_sql(f"SELECT * FROM {t}", eng))
    with session_scope(eng) as s:
        assert s.scalar(select(func.count()).select_from(m.AuditLog).where(m.AuditLog.action == "report_generated")) == 9


def test_all_reports_build_quickly(data):
    eng, d = data
    t = time.time()
    for k in KEYS:
        r = rp.build_report(k, d)
        rr.to_xlsx(r); rr.to_pdf(r)
    assert time.time() - t < 45


def test_file_names_are_safe_and_stamped(data):
    eng, d = data
    for k in KEYS:
        stem = rp.file_stem(rp.build_report(k, d))
        assert stem == f"TwinReady_{k}_20261211_1030" and "/" not in stem and ".." not in stem


def test_reports_on_a_completely_empty_database(engine):
    d = rp.load_report_data(engine, None, "tester", datetime(2026, 12, 11, 10, 30))
    for k in KEYS:
        r = rp.build_report(k, d)
        assert rr.to_xlsx(r)[:2] == b"PK" and rr.to_pdf(r)[:5] == b"%PDF-"
        assert r.kpis and r.rules


# ------------------------------------------------------------------ audit additions (Phase 6 fit audit)
def test_weekly_summary_places_runs_by_local_day_not_utc_day(tmp_path, monkeypatch):
    """Run timestamps are stored in UTC but a report week is made of local days (Libya is UTC+2)."""
    import os
    from tests.conftest import make_seeded_engine
    monkeypatch.setenv("TZ", "Africa/Tripoli")
    time.tzset()
    try:
        eng = make_seeded_engine(tmp_path)
        qe.run_validation(eng, "tester")
        with eng.begin() as c:                                    # 22:30 UTC on Sunday 6 Dec = 00:30 local on Monday 7 Dec
            c.execute(text("UPDATE validation_runs SET started_at = '2026-12-06 22:30:00'"))
        wk = lambda end: {k.name: k.value for k in rp.build_report("weekly_summary", rp.load_report_data(eng, rp.ReportScope(week_ending=end), "tester")).kpis}
        assert wk(date(2026, 12, 13))["Validation runs saved this week"] == 1      # local week 7-13 Dec
        assert wk(date(2026, 12, 6))["Validation runs saved this week"] == 0       # not the week ending 6 Dec
        from modules import dashboard_data as dd
        assert dd.quality_trend(eng)["when"].iloc[0] == pd.Timestamp("2026-12-07 00:30:00")
    finally:
        monkeypatch.undo()
        time.tzset()


def test_generation_time_states_its_offset_and_utc_columns_are_labelled(data):
    eng, d = data
    r = rp.build_report("data_quality", d)
    assert "UTC" in rr.stamp(r.generated_at) and "(local, UTC" in rr.stamp(r.generated_at)
    assert "validated_at_utc" in next(s for s in r.sections if s.name == "Findings").data.columns
    assert "local" in " ".join(rp.build_report("weekly_summary", d).sections[-1].description.split())


def test_import_to_scoped_reports_end_to_end(tmp_path, monkeypatch):
    """Phase 2 import -> Phase 3 validation -> Phase 6 batch-scoped reports; hostile text stays inert, nothing is dropped."""
    from pathlib import Path
    from modules import import_manager as imp
    from modules.column_mapper import suggest_mapping
    from services import sample_data
    from tests.conftest import make_seeded_engine
    monkeypatch.setattr(config, "IMPORT_DIR", tmp_path / "imports")
    sample_data.generate(config.SAMPLE_DIR)
    eng = make_seeded_engine(tmp_path)
    content = Path(config.SAMPLE_DIR, "legacy_equipment_export.csv").read_bytes()
    parsed = imp.read_upload("legacy_equipment_export.csv", content)
    with session_scope(eng) as s:
        hier = imp.load_hierarchy(s)
    plan = imp.build_plan(parsed.df, "equipment", suggest_mapping(list(parsed.df.columns), "equipment"), imp.existing_tag_keys(eng, "equipment"), hier)
    out = imp.run_import(eng, plan, file_name=parsed.file_name, content=content, encoding=parsed.encoding)
    d = rp.load_report_data(eng, rp.ReportScope(batch_ids=[out["batch_id"]]), "tester")
    dq = rp.build_report("data_quality", d)
    assert f"{out['accepted']} records" in dq.dataset.replace(",", "") and "import batch limits each register" in dq.scope_text
    ar = rp.build_report("asset_register", d)
    eqs = next(s for s in ar.sections if s.name == "Equipment").data
    assert len(eqs) == out["accepted"]
    wb = openpyxl.load_workbook(io.BytesIO(rr.to_xlsx(ar)))
    cells = [c for ws in wb.worksheets for row in ws.iter_rows() for c in row if c.value is not None]
    assert not [c for c in cells if c.data_type == "f"]
    hostile = [c for c in cells if isinstance(c.value, str) and c.value.startswith("=")]
    assert hostile and all(c.data_type == "s" for c in hostile)
    md = rp.build_report("missing_duplicate", d)
    assert len(next(s for s in md.sections if s.name == "Duplicate TAGs").data) > 0
    for k in KEYS:
        assert rr.to_pdf(rp.build_report(k, d))[:5] == b"%PDF-"


def test_pdf_falls_back_to_the_builtin_font_and_still_renders_other_scripts(data, monkeypatch):
    eng, d = data
    monkeypatch.setattr(rr, "_pdf_font", lambda: ("Helvetica", "Helvetica-Bold"))
    r = rp.build_report("tag_validation", d)
    r.sections.append(rp.Section("Arabic", pd.DataFrame({"tag": ["P-101", "مضخة النقل"], "description": ["حقل الواحة", "Waha حقل"]})))
    assert rr.to_pdf(r)[:5] == b"%PDF-"


def test_internal_sheet_links_survive_apostrophes(data):
    eng, d = data
    r = rp.build_report("tag_validation", d)
    r.sections.append(rp.Section("Pump's data", pd.DataFrame({"a": [1]})))
    wb = openpyxl.load_workbook(io.BytesIO(rr.to_xlsx(r)))
    assert "Pump's data" in wb.sheetnames


def test_report_scopes_filter_issue_register_by_field(tmp_path):
    from tests.conftest import make_seeded_engine
    eng = make_seeded_engine(tmp_path)
    res = qe.run_engine(qe.load_frames(eng))
    with session_scope(eng) as s:
        im.issues_from_findings(s, res.findings[res.findings["severity"].isin(["Critical", "High"])].head(40), res.records, "tester")
    d = rp.load_report_data(eng, rp.ReportScope(fields=["Samah Field"]), "tester")
    reg = next(s for s in rp.build_report("issue_register", d).sections if s.name == "Issue register").data
    assert 0 < len(reg) < 40 and set(reg["field"].dropna()) == {"Samah Field"}
