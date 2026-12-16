"""Cross-phase behaviour: import (Phase 2) -> validation/KPIs (Phase 3) -> configuration -> reset (Phase 1)."""
from pathlib import Path

import pandas as pd
import pytest
from sqlalchemy import func, select

import config
from database import models as m
from database.connection import session_scope
from modules import import_manager as im
from modules import quality_engine as qe
from modules import rule_admin as ra
from modules.column_mapper import suggest_mapping
from services import sample_data
from services.bootstrap import reset_with_sample


SAMPLE = Path(config.SAMPLE_DIR)


@pytest.fixture(autouse=True)
def _files(tmp_path, monkeypatch):
    sample_data.generate(SAMPLE)
    monkeypatch.setattr(config, "IMPORT_DIR", tmp_path / "imports")


def _import_legacy(engine):
    content = (SAMPLE / "legacy_equipment_export.csv").read_bytes()
    parsed = im.read_upload("legacy_equipment_export.csv", content)
    with session_scope(engine) as s:
        hier = im.load_hierarchy(s)
    plan = im.build_plan(parsed.df, "equipment", suggest_mapping(list(parsed.df.columns), "equipment"), im.existing_tag_keys(engine, "equipment"), hier)
    return plan, im.run_import(engine, plan, file_name=parsed.file_name, content=content, encoding=parsed.encoding)


def test_imported_records_flow_into_validation_with_batch_filter(seeded_engine):
    engine = seeded_engine
    n0 = len(qe.run_engine(qe.load_frames(engine)).records)
    plan, out = _import_legacy(engine)
    after = qe.run_engine(qe.load_frames(engine))
    assert len(after.records) == n0 + out["accepted"]                            # accepted rows appear, rejected rows do not
    mine = qe.apply_filters(after, qe.QualityFilters(batch_ids=[out["batch_id"]]))
    assert len(mine.records) == out["accepted"] and set(mine.records["dataset"]) == {"equipment"}
    kr = qe.summarize(mine, config.DEFAULT_KPI_WEIGHTS)
    assert kr.total_records == out["accepted"] and kr.overall is not None
    # the import warnings are now concrete validation findings (nothing was fixed or hidden on the way in)
    codes = set(mine.findings["rule_code"])
    assert {"TAG-004", "ATT-005", "TAG-002"} <= codes            # leading space kept, unit 'furlongs' flagged, duplicate TAGs found
    with session_scope(engine) as s:
        names = list(s.scalars(select(m.Equipment.equipment_name).where(m.Equipment.import_batch_id == out["batch_id"])))
    assert any(str(n).startswith("=") for n in names)            # formula-like text stored as inert text
    assert not any(str(n).strip().upper() == "N/A" for n in names)


def test_existing_database_tag_is_reported_as_duplicate_across_batches(seeded_engine):
    engine = seeded_engine
    _, out = _import_legacy(engine)
    res = qe.run_engine(qe.load_frames(engine))
    dup = res.findings[(res.findings["rule_code"] == "TAG-002") & (res.findings["record_table"] == "equipment")]
    with session_scope(engine) as s:
        ids = {i for i in s.scalars(select(m.Equipment.id).where(m.Equipment.import_batch_id == out["batch_id"]))}
        orig = {i for i in s.scalars(select(m.Equipment.id).where(m.Equipment.import_batch_id != out["batch_id"]))}
    assert set(dup["record_id"]) & ids and set(dup["record_id"]) & orig       # both the imported and the pre-existing record are flagged


def test_unknown_location_names_become_tag_011_findings(seeded_engine):
    engine = seeded_engine
    df = pd.DataFrame({"TAG_NO": ["P-901"], "EQUIP_NAME": ["Test pump"], "FIELD": ["Atlantis Field"], "STATION": ["Nowhere Station"]})
    with session_scope(engine) as s:
        hier = im.load_hierarchy(s)
    plan = im.build_plan(df, "equipment", suggest_mapping(list(df.columns), "equipment"), set(), hier)
    assert any("Unknown field" in w for w in plan.accepted[0]["warnings"])
    im.run_import(engine, plan, file_name="x.csv", content=b"x", encoding="utf-8")
    res = qe.run_engine(qe.load_frames(engine))
    d = res.findings[(res.findings["rule_code"] == "TAG-011") & (res.findings["tag"] == "P-901")]
    assert len(d) == 1 and "field is missing" in d.iloc[0]["description"]


def test_saved_run_matches_live_engine_and_reset_clears_everything_consistently(seeded_engine):
    engine = seeded_engine
    _import_legacy(engine)
    with session_scope(engine) as s:
        ra.set_rule_flags(s, "TAG-004", severity="Critical", user="admin")
        ra.save_kpi_weights(s, {**config.DEFAULT_KPI_WEIGHTS, "Validity": 0.9}, "admin")
    live = qe.run_engine(qe.load_frames(engine), cfg=None)
    saved = qe.run_validation(engine, triggered_by="admin")
    assert saved["records"] == len(live.records)
    with session_scope(engine) as s:
        sev = s.scalars(select(m.ValidationResult.severity).where(m.ValidationResult.rule_code == "TAG-004")).all()
    assert sev and set(sev) == {"Critical"}                       # saved run used the configured severity
    reset_with_sample(engine)                                      # destructive reset
    with session_scope(engine) as s:
        assert s.scalar(select(func.count()).select_from(m.ValidationRun)) == 0
        assert s.scalar(select(func.count()).select_from(m.AppSetting)) == 0
        assert s.scalar(select(m.ValidationRule.severity).where(m.ValidationRule.rule_code == "TAG-004")) != "Critical"
        assert s.scalar(select(func.count()).select_from(m.ImportBatch)) == 1                    # only the sample batch remains
        assert s.scalar(select(func.count()).select_from(m.Equipment)) == 60
    res = qe.run_engine(qe.load_frames(engine))
    assert len(res.records) == 875 and len(res.findings) == 136   # documented Phase 5 baseline: 111 (Phase 4) + 18 TWN-001 + 7 ATT-004 from planted model-object defects


def test_table_edit_helpers_used_by_the_configuration_page(engine):
    with session_scope(engine) as s:
        rules = pd.read_sql("SELECT rule_code, enabled, severity FROM validation_rules", s.connection())
    rules["enabled"] = rules["enabled"].astype(bool)   # the data editor hands back real booleans
    edited = rules.copy()
    edited.loc[edited.rule_code == "TAG-004", "enabled"] = False
    edited.loc[edited.rule_code == "TAG-001", "severity"] = "High"
    with session_scope(engine) as s:
        assert ra.apply_rule_edits(s, rules, edited, "admin") == 2
        assert ra.apply_rule_edits(s, rules, rules, "admin") == 0
    bad = edited.copy()
    bad.loc[bad.rule_code == "TAG-002", "severity"] = "Nonsense"
    bad.loc[bad.rule_code == "TAG-003", "enabled"] = False
    with pytest.raises(ValueError):
        with session_scope(engine) as s:
            ra.apply_rule_edits(s, edited, bad, "admin")
    with session_scope(engine) as s:   # the failed batch of edits was rolled back as a whole
        assert s.scalar(select(m.ValidationRule.enabled).where(m.ValidationRule.rule_code == "TAG-003")) is True
    frame = pd.DataFrame({"prefix": ["p", "zz", None, ""], "meaning": ["Pump", None, "ignored", "ignored"]})
    with session_scope(engine) as s:
        assert ra.apply_prefix_edits(s, frame, "admin") == 2
        with pytest.raises(ValueError, match="twice"):
            ra.apply_prefix_edits(s, pd.DataFrame({"prefix": ["p", "P"], "meaning": ["a", "b"]}), "admin")


# ------------------------------------------------------------------ Phase 4 workflows
from modules import issue_manager as imgr          # noqa: E402
from modules import reconciliation as rc           # noqa: E402


def _import_file(engine, filename, dataset):
    content = (SAMPLE / filename).read_bytes()
    parsed = im.read_upload(filename, content)
    with session_scope(engine) as s:
        hier = im.load_hierarchy(s)
    plan = im.build_plan(parsed.df, dataset, suggest_mapping(list(parsed.df.columns), dataset), im.existing_tag_keys(engine, dataset), hier)
    return plan, im.run_import(engine, plan, file_name=parsed.file_name, content=content, encoding=parsed.encoding)


def test_import_registers_and_their_datasheets_then_reconcile(seeded_engine):
    engine = seeded_engine
    _import_legacy(engine)                                             # 25 legacy equipment records
    plan, out = _import_file(engine, "legacy_datasheet_extracts.csv", "doc_extracts")
    assert out["accepted"] == 9 and out["rejected"] == 0
    from modules.quality_engine import load_frames
    exc = rc.reconcile(load_frames(engine), ["equipment_datasheet"]).exceptions
    plan_tags = [a["mapped"]["tag"] for a in plan.accepted]
    mine = exc[exc.tag.isin(plan_tags)]
    got = set(zip(mine.tag, mine.exception_type, mine.attribute))
    tags = [a["mapped"]["tag"] for a in plan.accepted]
    assert (tags[1], "Conflicting pressure rating", "design_pressure") in got       # deliberate conflicts in the demo file are found
    assert (tags[3], "Conflicting unit", "pressure_unit") in got
    assert (tags[5], "Different equipment type", "equipment_type") in got
    assert ("P-909", "Unmatched TAG", "tag") in got                                  # datasheet TAG the register does not have
    assert not any(t == tags[0] and e in ("Conflicting pressure rating", "Different equipment type") for t, e, _ in got)   # a matching datasheet raises nothing
    assert plan_tags


def test_validation_finding_to_verified_closure_end_to_end(seeded_engine):
    engine = seeded_engine
    qe.run_validation(engine, triggered_by="steward")
    res = qe.run_engine(qe.load_frames(engine))
    f = res.findings[res.findings.rule_code == "TAG-002"].head(1)
    with session_scope(engine) as s:
        code = imgr.issues_from_findings(s, f, res.records, "steward")["codes"][0]
        iid = s.scalar(select(m.DataQualityIssue.id).where(m.DataQualityIssue.issue_code == code))
        imgr.transition(s, iid, "Assigned", "lead", responsible_party="Eng. Ali")
        imgr.transition(s, iid, "In Progress", "Eng. Ali")
        imgr.transition(s, iid, "Pending Verification", "Eng. Ali", proposed_correction="Assign P-120 to the second pump")
        imgr.transition(s, iid, "Closed", "Eng. Sara", comment="verified", approved_correction="Second pump is P-120", evidence="P&ID rev C", reviewed_by="Eng. Sara")
    st = imgr.statistics(imgr.issues_frame(engine))
    assert (st["closed"], st["open"], st["closure_rate"]) == (1, 0, 100.0)
    h = imgr.history_frame(engine, iid)
    assert h["changed_by"].nunique() >= 3 and h.iloc[0]["action"] == "created" and h.iloc[-1]["new_status"] == "Closed"
    with session_scope(engine) as s:
        assert s.scalar(select(m.DataQualityIssue.validation_result_id).where(m.DataQualityIssue.id == iid)) is not None


def test_reset_removes_issue_data_together_with_everything_else(seeded_engine):
    engine = seeded_engine
    with session_scope(engine) as s:
        imgr.create_issue(s, category="x", description="y", severity="Low")
    res = rc.reconcile(qe.load_frames(engine)).exceptions
    with session_scope(engine) as s:
        rc.save_review(s, res.iloc[0].to_dict(), "Deferred", "Eng. A")
    reset_with_sample(engine)
    with session_scope(engine) as s:
        for model in (m.DataQualityIssue, m.IssueHistory, m.ReconciliationReview):
            assert s.scalar(select(func.count()).select_from(model)) == 0
        assert s.scalar(select(func.count()).select_from(m.DocumentExtract)) == 233
