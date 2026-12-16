from datetime import date

import pandas as pd
import pytest
from sqlalchemy import func, inspect, select, text

import config
from database import models as m
from database.connection import get_engine, session_scope
from database.schema import init_db
from database.seed import seed_sample_data
from modules import quality_engine as qe
from modules.validation_config import ValidationConfig
from services import data_normalization as dn
from services.settings_service import get_kpi_weights, set_setting
from tests.helpers import eq, hits, run


@pytest.fixture()
def seeded(engine, tmp_path):
    with session_scope(engine) as s:
        seed_sample_data(s, tmp_path)
    return engine, tmp_path


# ------------------------------------------------------------------ attribute / reference / consistency rules
def test_att_001_missing_unit_only_when_values_present():
    r = run(equipment=[eq("P-101", pressure_unit=None), eq("P-102", pressure_unit=None, design_pressure=None, operating_pressure=None)],
            instruments=[{"instrument_tag": "PT-101", "unit": None, "range_min": 0.0, "range_max": 10.0}])
    assert sorted(zip(hits(r, "ATT-001")["record_table"], hits(r, "ATT-001")["record_id"])) == [("equipment", 1), ("instruments", 1)]


def test_att_002_pressure_and_temperature_values():
    r = run(equipment=[eq("P-101", operating_pressure=15.0), eq("P-102", design_pressure=-1.0), eq("P-103", operating_temperature=120.0, design_temperature=100.0),
                       eq("P-104", design_pressure=100.0, operating_pressure=50.0, pressure_unit="psi"), eq("P-105")],
            valves=[{"valve_tag": "V-101", "pressure_rating": 0.0, "pressure_unit": "bar"}])
    assert sorted(zip(hits(r, "ATT-002")["record_table"], hits(r, "ATT-002")["record_id"])) == [("equipment", 1), ("equipment", 2), ("equipment", 3), ("valves", 1)]


def test_att_002_works_for_any_unit_and_unknown_units_do_not_hide_problems():
    r = run(equipment=[eq("P-101", design_pressure=100.0, operating_pressure=120.0, pressure_unit="psi"),
                       eq("P-102", design_pressure=10.0, operating_pressure=15.0, pressure_unit="furlongs"),
                       eq("P-103", design_pressure=10.0, operating_pressure=9.0, pressure_unit="kPa")])
    assert sorted(hits(r, "ATT-002")["record_id"]) == [1, 2]


def test_att_003_range_and_att_005_units():
    r = run(instruments=[{"instrument_tag": "PT-101", "unit": "bar", "range_min": 10.0, "range_max": 5.0, "measurement_service": "Pressure"},
                         {"instrument_tag": "TT-101", "unit": "bar", "range_min": 0.0, "range_max": 5.0, "measurement_service": "Temperature"},
                         {"instrument_tag": "PT-102", "unit": "BARR", "range_min": 0.0, "range_max": 5.0, "measurement_service": "Pressure"}])
    assert list(hits(r, "ATT-003")["record_id"]) == [1]
    assert sorted(hits(r, "ATT-005")["record_id"]) == [2, 3]


def test_att_004_mandatory_configurable_and_conditional_corrosion_allowance():
    base = {"line_tag": "L-1", "from_equipment": "P-1", "to_equipment": "P-2", "fluid_service": "Crude Oil", "nominal_diameter_in": 6.0, "design_pressure": 10.0,
            "operating_pressure": 5.0, "pressure_unit": "bar", "design_temperature": 80.0, "operating_temperature": 40.0, "temperature_unit": "degC",
            "pid_reference": "X", "line_list_reference": "Y"}
    rows = [{**base, "pipe_material": "Carbon Steel", "corrosion_allowance_mm": None},    # needed for carbon steel
            {**base, "line_tag": "L-2", "pipe_material": "RTP", "corrosion_allowance_mm": None},   # not applicable to RTP
            {**base, "line_tag": "L-3", "pipe_material": "Carbon Steel", "corrosion_allowance_mm": 3.0}]
    r = run(pipelines=rows)
    d = hits(r, "ATT-004")
    assert list(d["record_id"]) == [1] and "corrosion_allowance_mm" in d.iloc[0]["description"]
    cells = r.cells[r.cells["dataset"] == "pipelines"].set_index("record_id")
    assert cells.loc[1, "required"] == cells.loc[2, "required"] + 1                       # RTP is not asked for corrosion allowance
    cfg = ValidationConfig.default()
    cfg.rules["ATT-004"].params["mandatory"] = {**cfg.mandatory, "pipelines": ["line_tag"]}
    cfg.rules["ATT-004"].params["conditional"] = {}
    assert hits(run(cfg, pipelines=rows), "ATT-004").empty


def test_att_004_does_not_double_report_cells_owned_by_specific_rules():
    r = run(equipment=[eq("P-101", equipment_name=None, equipment_type=None, datasheet_reference=None, pressure_unit=None)])
    assert hits(r, "TAG-009").shape[0] == 1 and hits(r, "TAG-008").shape[0] == 1 and hits(r, "REF-002").shape[0] == 1 and hits(r, "ATT-001").shape[0] == 1
    assert "equipment_name" not in " ".join(hits(r, "ATT-004")["description"])


def test_reference_rules():
    docs = [{"document_number": "PID-1", "document_type": "P&ID"}, {"document_number": "DS-1", "document_type": "Equipment Datasheet"}]
    r = run(documents=docs, model_objects=[{"model_object_id": "M-1", "equipment_tag": "P-101"}],
            equipment=[eq("P-101", pid_reference="PID-1", datasheet_reference="DS-1", model_3d_reference="M-1"),
                       eq("P-102", pid_reference="PID-9", datasheet_reference="DS-9", model_3d_reference="M-9"),
                       eq("P-103", pid_reference="DS-1", datasheet_reference=None, model_3d_reference=None)])
    assert list(hits(r, "REF-001")["record_id"]) == [2, 3]            # unknown, and exists-but-not-a-P&ID
    assert list(hits(r, "REF-002")["record_id"]) == [3] and list(hits(r, "REF-003")["record_id"]) == [2] and list(hits(r, "REF-004")["record_id"]) == [2]


def test_con_002_different_field_and_twn_rules():
    r = run(equipment=[eq("P-101", field_id=1, field="A")], pipelines=[{"line_tag": "L-1", "from_equipment": "P-101", "to_equipment": "P-101", "field_id": 2, "field": "B"}],
            assets=[{"asset_tag": "P-101"}],
            model_objects=[{"model_object_id": "M-1", "equipment_tag": "P-101"}, {"model_object_id": "M-1", "equipment_tag": "ZZ-9"}])
    assert len(hits(r, "CON-002")) == 2                                 # from_equipment and to_equipment are both in field A
    assert list(hits(r, "TWN-002")["record_id"]) == [2]
    assert sorted(hits(r, "TWN-003")["record_id"]) == [1, 2]


# ------------------------------------------------------------------ KPIs and filters
def test_kpis_clean_data_scores_100_and_findings_lower_it():
    clean = run(equipment=[eq("P-101"), eq("P-102")])
    k = {x.name: x for x in qe.summarize(clean, config.DEFAULT_KPI_WEIGHTS).kpis}
    assert k["Validity"].score == 100.0 and k["Uniqueness"].score == 100.0
    dirty = run(equipment=[eq("P-101"), eq("P-101")])
    k2 = {x.name: x for x in qe.summarize(dirty, config.DEFAULT_KPI_WEIGHTS).kpis}
    assert k2["Uniqueness"].score == 0.0 and k2["Uniqueness"].failing == 2


def test_filters_change_the_scope_of_every_kpi_input():
    res = run(equipment=[eq("P-101", field="Alpha", import_batch_id=1), eq("P-101", field="Alpha", import_batch_id=1), eq("P-102", field="Beta", import_batch_id=2)])
    beta = qe.apply_filters(res, qe.QualityFilters(fields=["Beta"]))
    assert set(beta.findings["record_id"]) <= {3} and "TAG-002" not in set(beta.findings["rule_code"])   # Alpha's duplicate is out of scope
    only_a = qe.apply_filters(res, qe.QualityFilters(fields=["Alpha"]))
    assert len(only_a.records) == 2 and len(only_a.findings[only_a.findings["rule_code"] == "TAG-002"]) == 2
    assert len(qe.apply_filters(res, qe.QualityFilters(batch_ids=[2])).records) == 1
    assert len(qe.apply_filters(res, qe.QualityFilters(datasets=["valves"])).records) == 0
    assert len(qe.apply_filters(res, qe.QualityFilters(record_types=["Pump"])).records) == 3
    assert len(qe.apply_filters(res, qe.QualityFilters(date_from=date(2999, 1, 1))).records) == 0
    k = qe.summarize(qe.apply_filters(res, qe.QualityFilters(fields=["Beta"])), config.DEFAULT_KPI_WEIGHTS)
    assert {x.name: x for x in k.kpis}["Uniqueness"].score == 100.0


# ------------------------------------------------------------------ the sample dataset
def test_every_injected_defect_is_detected_by_its_expected_rule(seeded):
    engine, sample_dir = seeded
    man = pd.read_csv(sample_dir / "defect_manifest.csv")
    assert {"expected_rule", "defect_type"} <= set(man.columns) and len(man) >= 40
    res = qe.run_engine(qe.load_frames(engine))
    f = res.findings
    missed = []
    for row in man.itertuples():
        sub = f[(f["rule_code"] == row.expected_rule) & (f["record_table"] == row.dataset)]
        if row.defect_type == "duplicate_model_id":
            ok = sub["description"].str.contains(str(row.record_key), regex=False).any()
        else:
            ok = (sub["tag"].map(dn.normalize_tag_key) == dn.normalize_tag_key(row.record_key)).any()
        if not ok:
            missed.append((row.dataset, row.record_key, row.defect_type, row.expected_rule))
    assert not missed, f"defects not detected: {missed}"


def test_date_and_batch_filters_on_real_records(seeded):
    engine, _ = seeded
    res = qe.run_engine(qe.load_frames(engine))
    today = date.today()
    assert len(qe.apply_filters(res, qe.QualityFilters(date_from=today, date_to=today)).records) == len(res.records)
    assert qe.apply_filters(res, qe.QualityFilters(date_to=date(2000, 1, 1))).records.empty
    assert len(qe.apply_filters(res, qe.QualityFilters(batch_ids=[1])).records) == len(res.records)
    one_field = qe.apply_filters(res, qe.QualityFilters(fields=["Samah Field"]))
    assert 0 < len(one_field.records) < len(res.records) and set(one_field.records["field"]) == {"Samah Field"}
    assert qe.summarize(one_field, config.DEFAULT_KPI_WEIGHTS).overall != qe.summarize(res, config.DEFAULT_KPI_WEIGHTS).overall


def test_sample_dataset_results_are_sane(seeded):
    engine, _ = seeded
    res = qe.run_engine(qe.load_frames(engine))
    kr = qe.summarize(res, config.DEFAULT_KPI_WEIGHTS)
    assert all(0 <= k.score <= 100 for k in kr.kpis) and 0 < kr.overall < 100
    assert kr.records_with_any_finding > 0 and len(res.findings) > 50
    t = qe.tag_summary(res)
    assert t["total_assets"] >= 100 and t["duplicate_tag_records"] >= 4 and t["valid_tags"] < t["total_tags"]
    assert set(res.findings["severity"]) <= set(config.SEVERITIES)


def test_engine_is_read_only(seeded):
    engine, _ = seeded
    before = {t: pd.read_sql(f"SELECT * FROM {t}", engine) for t in ("equipment", "assets", "documents")}
    qe.run_engine(qe.load_frames(engine))
    for t, df in before.items():
        pd.testing.assert_frame_equal(df, pd.read_sql(f"SELECT * FROM {t}", engine))


# ------------------------------------------------------------------ persistence, settings, migration
def test_run_validation_persists_run_results_audit_and_history(seeded):
    engine, _ = seeded
    out = qe.run_validation(engine, triggered_by="data.steward")
    assert out["findings"] > 50 and 0 < out["overall"] < 100
    with session_scope(engine) as s:
        run = s.scalar(select(m.ValidationRun))
        assert run.finding_count == out["findings"] and run.kpis["Validity"]["denominator"] > 0 and run.weights
        n = s.scalar(select(func.count()).select_from(m.ValidationResult).where(m.ValidationResult.run_id == run.id))
        assert n == out["findings"]
        r = s.scalars(select(m.ValidationResult).limit(1)).one()
        assert r.rule_id is not None and r.validated_at and r.recommended_correction and r.severity
        assert s.scalar(select(func.count()).select_from(m.AuditLog).where(m.AuditLog.action == "validation_run")) == 1
    qe.run_validation(engine)
    assert len(qe.list_runs(engine)) == 2                                  # history kept, nothing overwritten


def test_kpi_weights_persist_and_drive_the_score(seeded):
    engine, _ = seeded
    with session_scope(engine) as s:
        assert get_kpi_weights(s) == config.DEFAULT_KPI_WEIGHTS
        set_setting(s, "kpi_weights", {"Completeness": 1, "Validity": 0, "Uniqueness": 0, "Consistency": 0, "Referential Integrity": 0}, "admin")
    with session_scope(engine) as s:
        w = get_kpi_weights(s)
    res = qe.run_engine(qe.load_frames(engine))
    k = {x.name: x for x in qe.summarize(res, w).kpis}
    assert qe.summarize(res, w).overall == pytest.approx(k["Completeness"].score)


def test_rule_configuration_changes_are_honoured_from_the_database(seeded):
    engine, _ = seeded
    with session_scope(engine) as s:
        rule = s.scalar(select(m.ValidationRule).where(m.ValidationRule.rule_code == "TAG-007"))
        rule.enabled = False
        r2 = s.scalar(select(m.ValidationRule).where(m.ValidationRule.rule_code == "TAG-004"))
        r2.severity = "Critical"
    with session_scope(engine) as s:
        cfg = ValidationConfig.from_session(s)
    res = qe.run_engine(qe.load_frames(engine), cfg)
    assert hits(res, "TAG-007").empty and (hits(res, "TAG-004")["severity"] == "Critical").all()


def test_migration_adds_run_id_to_phase2_databases(tmp_path):
    eng = get_engine(f"sqlite:///{tmp_path / 'old.db'}")
    init_db(eng)
    with eng.begin() as c:   # simulate a Phase 2 database: no run_id column
        c.execute(text("DROP TABLE validation_results"))
        c.execute(text("CREATE TABLE validation_results (id INTEGER PRIMARY KEY, batch_id INTEGER, rule_id INTEGER, rule_code VARCHAR(20) NOT NULL, "
                       "record_table VARCHAR(40) NOT NULL, record_id INTEGER NOT NULL, tag VARCHAR(60), issue_type VARCHAR(60) NOT NULL, "
                       "severity VARCHAR(20) NOT NULL, description TEXT NOT NULL, recommended_correction TEXT, validated_at DATETIME)"))
    init_db(eng)
    assert "run_id" in {c["name"] for c in inspect(eng).get_columns("validation_results")}
    init_db(eng)   # idempotent
