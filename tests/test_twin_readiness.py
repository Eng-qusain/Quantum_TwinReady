"""Phase 5: Digital Twin data-readiness engine, settings, persistence, issues and the sample-data defects."""
from datetime import date

import pandas as pd
import pytest
from sqlalchemy import func, select

import config
from database import models as m
from database.connection import session_scope
from modules import digital_twin as dt
from modules import issue_manager as im
from modules import quality_engine as qe
from services import data_normalization as dn
from services import sample_data
from tests.helpers import frames as mkframes

ASOF = date(2026, 12, 11)


def asset(tag, cat="Equipment", **kw):
    return {"asset_tag": tag, "category": cat, "discipline": "Mechanical", "field": "F", "facility": "F", **kw}


def obj(tag, oid, **kw):
    base = {"model_object_id": oid, "equipment_tag": tag, "object_type": "Equipment", "model_discipline": "Mechanical", "associated_document": "DOC-1",
            "model_status": "Validated", "last_validation_date": "2026-11-01", "field": "F", "facility": "F"}
    base.update(kw)
    return base


def run(assets, objs, equipment=None, settings=None):
    ds = dict(assets=assets, model_objects=objs, documents=[{"document_number": "DOC-1", "document_type": "P&ID"}])
    if equipment is not None:
        ds["equipment"] = equipment
    return dt.assess(mkframes(**ds), settings, ASOF)


def status(res, tag):
    return res.assets.set_index("tag").loc[tag, "status"]


def codes(res, tag):
    c = res.checks
    return set(c[c["tag"] == tag]["check_code"])


# ------------------------------------------------------------------ statuses
def test_clean_asset_is_ready():
    r = run([asset("P-101")], [obj("P-101", "M1")])
    assert status(r, "P-101") == "Ready" and r.summary["score"] == 100.0 and r.checks.empty


def test_each_blocker_makes_not_ready():
    r = run([asset("A-1"), asset("A-2"), asset("A-3"), asset("A-4", "Valve"), asset("A-5"), asset("A-6")],
            [obj("A-2", "M2"), obj("A-2", "M2b"), obj("A-3", "M3"), obj("A-3", "M3"), obj("A-4", "M4"), obj("A-5", "M5", field="Other")])
    assert "RDY-B01" in codes(r, "A-1")                              # no object
    assert "RDY-B02" in codes(r, "A-2")                              # two objects carry the TAG
    assert "RDY-B03" in codes(r, "A-3") or "RDY-B02" in codes(r, "A-3")
    assert "RDY-B04" in codes(r, "A-4")                              # object type Equipment on a valve
    assert "RDY-B05" in codes(r, "A-5")                              # other field
    assert {status(r, t) for t in ("A-1", "A-2", "A-3", "A-4", "A-5")} == {"Not Ready"}


def test_duplicate_model_id_blocks_both_sides():
    r = run([asset("A-1"), asset("A-2")], [obj("A-1", "M1"), obj("A-2", "M1")])
    assert {status(r, "A-1"), status(r, "A-2")} == {"Not Ready"} and {"RDY-B03"} <= codes(r, "A-1")
    assert r.summary["duplicate_id_objects"] == 2 and (r.checks["check_code"] == "RDY-M02").sum() == 2


def test_register_3d_reference_conflict_and_missing():
    eq = [{"equipment_tag": "A-1", "model_3d_reference": "M-OTHER", "pid_reference": "DOC-1"}, {"equipment_tag": "A-2", "model_3d_reference": None, "pid_reference": "DOC-1"}]
    r = run([asset("A-1"), asset("A-2")], [obj("A-1", "M1"), obj("A-2", "M2")], equipment=eq)
    assert status(r, "A-1") == "Not Ready" and "RDY-B06" in codes(r, "A-1")
    assert status(r, "A-2") == "Ready with Warnings" and codes(r, "A-2") == {"RDY-W08"}


def test_not_reviewed_beats_warnings_but_not_blockers():
    r = run([asset("A-1"), asset("A-2"), asset("A-3")],
            [obj("A-1", "M1", model_status="Draft", associated_document=None), obj("A-2", "M2", last_validation_date=None),
             obj("A-3", "M3", model_status="Draft", object_type="Valve")])
    assert status(r, "A-1") == "Not Reviewed" and {"RDY-W01", "RDY-N01"} <= codes(r, "A-1")
    assert status(r, "A-2") == "Not Reviewed"
    assert status(r, "A-3") == "Not Ready"


def test_each_warning_gives_ready_with_warnings():
    r = run([asset("W-1"), asset("W-2"), asset("W-3"), asset("W-4"), asset("W-5"), asset("W-6")],
            [obj("W-1", "M1", associated_document=None), obj("W-2", "M2", associated_document="NOPE"), obj("W-3", "M3", model_status="Under Review"),
             obj("W-4", "M4", last_validation_date="2025-01-01"), obj("w5", "M5"), obj("W-6", "M6", model_discipline="Electrical")])
    want = {"W-1": "RDY-W01", "W-2": "RDY-W02", "W-3": "RDY-W05", "W-4": "RDY-W06", "W-5": "RDY-W04", "W-6": "RDY-W07"}
    for tag, code in want.items():
        assert status(r, tag) == "Ready with Warnings" and codes(r, tag) == {code}, (tag, codes(r, tag))


def test_document_differs_from_register_pid():
    eq = [{"equipment_tag": "A-1", "model_3d_reference": "M1", "pid_reference": "DOC-2"}]
    ds = dict(assets=[asset("A-1")], model_objects=[obj("A-1", "M1")], equipment=eq, documents=[{"document_number": "DOC-1"}, {"document_number": "DOC-2"}])
    r = dt.assess(mkframes(**ds), None, ASOF)
    assert codes(r, "A-1") == {"RDY-W03"}


def test_tag_matching_ignores_case_and_hyphens():
    r = run([asset("P-101")], [obj("p101", "M1")])
    assert status(r, "P-101") == "Ready with Warnings" and codes(r, "P-101") == {"RDY-W04"}


def test_out_of_scope_assets_are_counted_not_assessed():
    r = run([asset("W-1", "Well"), asset("P-1")], [obj("P-1", "M1")])
    assert r.out_of_scope == 1 and len(r.assets) == 1


def test_orphan_and_untagged_objects():
    r = run([asset("A-1")], [obj("A-1", "M1"), obj("ZZ-9", "M9"), obj(None, "M10")])
    assert r.summary["orphan_objects"] == 1 and r.summary["objects_without_tag"] == 1
    assert set(r.objects["state"]) == {"Linked", "Orphan (no asset)", "No TAG"}


# ------------------------------------------------------------------ score, overall status, filters, settings
def test_score_and_overall_status_are_transparent():
    a = [asset(f"A-{i}") for i in range(10)]
    ok = [obj(f"A-{i}", f"M{i}") for i in range(10)]
    assert run(a, ok).summary["overall_status"] == "Ready"
    warn = [obj(f"A-{i}", f"M{i}", model_status="Under Review") for i in range(10)]
    s = run(a, warn).summary
    assert s["overall_status"] == "Ready with Warnings" and s["score"] == 75.0 and "75" in s["formula"]
    s = run(a, ok[:8]).summary                                   # 2 of 10 not ready > 5 % limit
    assert s["overall_status"] == "Not Ready" and s["counts"]["Not Ready"] == 2 and s["score"] == 80.0 and "20.0%" in s["reason"]
    draft = [obj(f"A-{i}", f"M{i}", model_status="Draft") for i in range(10)]
    assert run(a, draft).summary["overall_status"] == "Not Reviewed"
    assert run(a, ok + [obj("ZZ-1", "MZ")]).summary["overall_status"] == "Ready with Warnings"      # orphan object prevents plain Ready


def test_no_model_register_is_not_reviewed_never_a_fake_score():
    s = run([asset("A-1")], []).summary
    assert s["overall_status"] == "Not Reviewed" and "No model object register" in s["reason"]


def test_filters_recompute_everything():
    a = [asset("A-1", field="X"), asset("A-2", field="Y")]
    r = run(a, [obj("A-1", "M1", field="X"), obj("A-2", "M2", field="Y", object_type="Valve")])
    sub = dt.apply_filters(r, fields=["Y"])
    assert len(sub.assets) == 1 and sub.summary["counts"]["Not Ready"] == 1 and set(sub.checks["tag"]) == {"A-2"}
    assert r.summary["counts"]["Ready"] == 1


def test_settings_change_levels_and_disable_checks():
    st = dt.TwinSettings()
    st.checks["RDY-W01"] = {"enabled": True, "level": "Blocker"}
    st.checks["RDY-W06"] = {"enabled": False, "level": "Warning"}
    r = run([asset("A-1"), asset("A-2")], [obj("A-1", "M1", associated_document=None), obj("A-2", "M2", last_validation_date="2025-01-01")], settings=st)
    assert status(r, "A-1") == "Not Ready" and status(r, "A-2") == "Ready"


def test_validate_settings_rejects_bad_input():
    good = dict(stale_days=100, points=config.TWIN_POINTS, thresholds=config.TWIN_THRESHOLDS, checks={})
    assert dt.validate_settings(**good)["stale_days"] == 100
    for bad in ({"stale_days": 0}, {"stale_days": "x"}, {"points": {**config.TWIN_POINTS, "Ready": 10}}, {"thresholds": {**config.TWIN_THRESHOLDS, "min_ready_pct": 150}},
                {"checks": {"RDY-W01": {"level": "Fatal"}}}):
        with pytest.raises(ValueError):
            dt.validate_settings(**{**good, **bad})
    assert dt.validate_settings(**{**good, "checks": {"RDY-N01": {"level": "Blocker", "enabled": True}}})["checks"]["RDY-N01"]["level"] == "Review"


def test_assessment_is_read_only(seeded_engine):
    before = {t: pd.read_sql(f"SELECT * FROM {t}", seeded_engine) for t in ("assets", "model_objects", "equipment")}
    dt.assess(qe.load_frames(seeded_engine), None, ASOF)
    for t, df in before.items():
        pd.testing.assert_frame_equal(df, pd.read_sql(f"SELECT * FROM {t}", seeded_engine))


# ------------------------------------------------------------------ TWN-001 in the quality engine
def test_twn_001_agrees_with_readiness_blocker_b01():
    fr = mkframes(assets=[asset("A-1"), asset("A-2"), asset("W-1", "Well")], model_objects=[obj("A-2", "M2")])
    f = qe.run_engine(fr).findings
    t = f[f["rule_code"] == "TWN-001"]
    assert list(t["tag"]) == ["A-1"] and t.iloc[0]["severity"] == "Medium"
    assert set(dt.assess(fr, None, ASOF).checks.query("check_code == 'RDY-B01'")["tag"]) == {"A-1"}


def test_twn_001_not_evaluated_without_a_model_register():
    res = qe.run_engine(mkframes(assets=[asset("A-1")]))
    assert "TWN-001" not in set(res.findings["rule_code"]) and "TWN-001" not in set(res.evaluated["rule_code"])


# ------------------------------------------------------------------ sample data
def test_every_planted_twin_defect_is_detected(seeded_engine):
    man = sample_data.generate()["twin_manifest"]
    assert len(man) >= 20 and set(man["expected_check"]) >= {"RDY-B04", "RDY-B05", "RDY-B06", "RDY-W01", "RDY-W02", "RDY-W07", "RDY-W08", "RDY-N01"}
    c = dt.assess(qe.load_frames(seeded_engine), None, ASOF).checks
    missed = [(r.record_key, r.expected_check) for r in man.itertuples()
              if c[(c["check_code"] == r.expected_check) & (c["tag"].map(dn.normalize_tag_key) == dn.normalize_tag_key(r.record_key))].empty]
    assert not missed, missed


def test_sample_data_shows_all_four_statuses_and_real_problems(seeded_engine):
    res = dt.assess(qe.load_frames(seeded_engine), None, ASOF)
    s = res.summary
    assert all(s["counts"][x] > 0 for x in config.READINESS_STATUSES) and s["in_scope"] == 165 and res.out_of_scope == 87
    assert sum(s["counts"].values()) == s["in_scope"] and s["orphan_objects"] >= 5 and s["duplicate_id_objects"] >= 2
    assert s["overall_status"] == "Not Ready"                                        # visible, not averaged away
    cs = dt.check_summary(res)
    assert len(cs) == len(dt.CHECKS) and (cs["failing_records"] > 0).sum() >= 10


# ------------------------------------------------------------------ persistence and issues
def test_run_assessment_persists_run_results_and_audit(seeded_engine):
    out = dt.run_assessment(seeded_engine, "data.steward", ASOF)
    runs, res = dt.list_runs(seeded_engine), dt.run_results(seeded_engine, out["run_id"])
    assert len(runs) == 1 and runs.iloc[0]["overall_status"] == out["overall_status"] and len(res) == out["in_scope"]
    assert runs.iloc[0][["ready", "ready_with_warnings", "not_ready", "not_reviewed"]].sum() == out["in_scope"]
    assert set(res["status"]) <= set(config.READINESS_STATUSES)
    with session_scope(seeded_engine) as s:
        assert s.scalar(select(func.count()).select_from(m.AuditLog).where(m.AuditLog.action == "twin_readiness_run")) == 1
        run = s.scalar(select(m.TwinReadinessRun))
        assert run.settings_snapshot["stale_days"] == config.TWIN_STALE_DAYS


def test_issues_from_readiness_are_deduplicated_and_audited(seeded_engine):
    res = dt.assess(qe.load_frames(seeded_engine), None, ASOF)
    blockers = res.checks[res.checks["level"] == "Blocker"]
    with session_scope(seeded_engine) as s:
        a = im.issues_from_readiness(s, res.checks, res.assets, "data.steward", ["Blocker"])
        b = im.issues_from_readiness(s, res.checks, res.assets, "data.steward", ["Blocker"])
    assert a["created"] == len(blockers) and b["created"] == 0 and b["already_open"] == len(blockers)
    with session_scope(seeded_engine) as s:
        i = s.scalars(select(m.DataQualityIssue).where(m.DataQualityIssue.source_type == "Readiness")).first()
        assert i.severity == "High" and i.source_key.startswith("TWN|RDY-") and i.status == "Open"
        assert s.scalar(select(func.count()).select_from(m.IssueHistory).where(m.IssueHistory.issue_id == i.id)) == 1


def test_settings_and_scope_persist(engine):
    with session_scope(engine) as s:
        dt.save_settings(s, 90, config.TWIN_POINTS, config.TWIN_THRESHOLDS, {"RDY-W06": {"enabled": False}}, "admin")
        dt.save_scope(s, ["Equipment", "Valve"], "admin")
    with session_scope(engine) as s:
        st = dt.TwinSettings.from_session(s)
    assert st.stale_days == 90 and not st.enabled("RDY-W06") and st.scope == ["Equipment", "Valve"]
    with pytest.raises(ValueError):
        with session_scope(engine) as s:
            dt.save_scope(s, ["Spaceship"], "admin")


def test_phase4_database_upgrade_refreshes_twn_001(engine):
    from database.schema import seed_reference_data
    with session_scope(engine) as s:
        r = s.scalar(select(m.ValidationRule).where(m.ValidationRule.rule_code == "TWN-001"))
        r.description, r.params = "No 3D model object for the asset TAG. (Evaluated in Phase 5.)", {}
    with session_scope(engine) as s:
        seed_reference_data(s)
    with session_scope(engine) as s:
        r = s.scalar(select(m.ValidationRule).where(m.ValidationRule.rule_code == "TWN-001"))
        assert "Phase 5" not in r.description and r.params["categories"] == config.MODELED_CATEGORIES


def test_same_fact_is_not_raised_twice_as_validation_and_readiness_issue(seeded_engine):
    res = qe.run_engine(qe.load_frames(seeded_engine))
    tw = dt.assess(qe.load_frames(seeded_engine), None, ASOF)
    twn1 = res.findings[res.findings["rule_code"] == "TWN-001"]
    assert len(twn1) == (tw.checks["check_code"] == "RDY-B01").sum() > 0
    with session_scope(seeded_engine) as s:
        a = im.issues_from_findings(s, twn1, res.records, "data.steward")
        b = im.issues_from_readiness(s, tw.checks[tw.checks["check_code"] == "RDY-B01"], tw.assets, "data.steward")
    assert a["created"] == len(twn1) and b["created"] == 0 and b["already_open"] == len(twn1)
    with session_scope(seeded_engine) as s:                                  # and the other direction
        im.issues_from_readiness(s, tw.checks[tw.checks["check_code"] == "RDY-M01"], tw.assets, "data.steward")
        twn2 = res.findings[res.findings["rule_code"] == "TWN-002"]
        c = im.issues_from_findings(s, twn2, res.records, "data.steward")
    assert len(twn2) > 0 and c["created"] == 0 and c["already_open"] == len(twn2)


def test_reset_clears_saved_readiness_runs_and_settings(seeded_engine):
    from services.bootstrap import reset_with_sample
    dt.run_assessment(seeded_engine, "admin", ASOF)
    with session_scope(seeded_engine) as s:
        dt.save_settings(s, 30, config.TWIN_POINTS, config.TWIN_THRESHOLDS, {}, "admin")
    reset_with_sample(seeded_engine)
    with session_scope(seeded_engine) as s:
        assert s.scalar(select(func.count()).select_from(m.TwinReadinessRun)) == 0 and s.scalar(select(func.count()).select_from(m.TwinReadinessResult)) == 0
        assert dt.TwinSettings.from_session(s).stale_days == config.TWIN_STALE_DAYS


def test_readiness_scales(tmp_path):
    import time
    n = 8000
    fr = mkframes(assets=[asset(f"P-{i:05d}") for i in range(n)], model_objects=[obj(f"P-{i:05d}", f"M{i}") for i in range(n - 400)],
                  documents=[{"document_number": "DOC-1"}])
    t = time.time(); r = dt.assess(fr, None, ASOF); el = time.time() - t
    assert len(r.assets) == n and r.summary["counts"]["Not Ready"] == 400 and el < 10, el
