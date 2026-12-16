import pytest
from sqlalchemy import func, select

import config
from database import models as m
from database.connection import session_scope
from modules import quality_engine as qe
from modules import rule_admin as ra
from modules.validation_config import ValidationConfig
from services.settings_service import get_kpi_weights
from tests.helpers import eq, hits


def _cfg(engine):
    with session_scope(engine) as s:
        return ValidationConfig.from_session(s)


def _audit(engine, action):
    with session_scope(engine) as s:
        return s.scalar(select(func.count()).select_from(m.AuditLog).where(m.AuditLog.action == action))


def test_rule_flags_validated_persisted_and_audited(engine):
    with session_scope(engine) as s:
        ra.set_rule_flags(s, "TAG-004", enabled=False, severity="Low", user="admin")
        ra.set_rule_flags(s, "TAG-004", enabled=False, severity="Low", user="admin")   # no-op: not audited twice
        with pytest.raises(ValueError):
            ra.set_rule_flags(s, "TAG-004", severity="Catastrophic")
        with pytest.raises(ValueError):
            ra.set_rule_flags(s, "NOPE-1", enabled=True)
    assert _cfg(engine).enabled("TAG-004") is False
    assert _audit(engine, "rule_changed") == 1


def test_pattern_change_validated_and_applied(engine):
    with session_scope(engine) as s:
        with pytest.raises(ValueError, match="Invalid regular expression"):
            ra.set_tag_pattern(s, "([A-Z")
        with pytest.raises(ValueError):
            ra.set_tag_pattern(s, "  ")
        ra.set_tag_pattern(s, r"^[A-Z]{1,4}-\d{5}$", "admin")
    cfg = _cfg(engine)
    assert cfg.tag_pattern == r"^[A-Z]{1,4}-\d{5}$"
    from tests.helpers import run
    assert list(hits(run(cfg, equipment=[eq("P-101"), eq("P-10001")]), "TAG-005")["record_id"]) == [1]


def test_prefix_editing_rules(engine):
    with session_scope(engine) as s:
        for bad in ({"p1x": "x"}, {"TOOLONGPFX": "x"}, {}, {"A": "a", "a": "b"}):
            with pytest.raises(ValueError):
                ra.set_prefixes(s, bad)
        ra.set_prefixes(s, {"p": "Pump", "zz": "Test class"}, "admin")
    assert _cfg(engine).prefixes == {"P": "Pump", "ZZ": "Test class"}


def test_mandatory_fields_changes_change_completeness(seeded_engine):
    engine = seeded_engine
    before = {k.name: k for k in qe.summarize(qe.run_engine(qe.load_frames(engine), _cfg(engine)), config.DEFAULT_KPI_WEIGHTS).kpis}["Completeness"]
    with session_scope(engine) as s:
        with pytest.raises(ValueError, match="Unknown field"):
            ra.set_mandatory(s, "equipment", ["equipment_tag", "not_a_column"])
        with pytest.raises(ValueError):
            ra.set_mandatory(s, "spaceships", [])
        ra.set_mandatory(s, "equipment", ["equipment_tag", "equipment_name", "model", "serial_number", "model_3d_reference"], "admin")
    after_res = qe.run_engine(qe.load_frames(engine), _cfg(engine))
    after = {k.name: k for k in qe.summarize(after_res, config.DEFAULT_KPI_WEIGHTS).kpis}["Completeness"]
    assert after.denominator != before.denominator
    cells = after_res.cells[after_res.cells["dataset"] == "equipment"]
    assert (cells["required"] == 5).all()


def test_kpi_weights_validated_saved_and_audited(engine):
    with session_scope(engine) as s:
        with pytest.raises(ValueError):
            ra.save_kpi_weights(s, {k: 0 for k in config.KPI_NAMES})
        with pytest.raises(ValueError):
            ra.save_kpi_weights(s, {**config.DEFAULT_KPI_WEIGHTS, "Validity": -0.1})
        ra.save_kpi_weights(s, {**config.DEFAULT_KPI_WEIGHTS, "Validity": 0.5}, "admin")
    with session_scope(engine) as s:
        assert get_kpi_weights(s)["Validity"] == 0.5
    assert _audit(engine, "setting_changed") == 1


def test_validation_errors_roll_back_without_a_traceback_in_the_log(engine, caplog):
    import logging
    with caplog.at_level(logging.WARNING, logger="database.connection"):
        with pytest.raises(ValueError):
            with session_scope(engine) as s:
                ra.set_tag_pattern(s, "([A-Z")
        with pytest.raises(RuntimeError):
            with session_scope(engine) as s:
                raise RuntimeError("real failure")
    recs = [r for r in caplog.records if r.name == "database.connection"]
    assert recs[0].levelname == "WARNING" and recs[0].exc_info is None      # user input error: one line
    assert recs[1].levelname == "ERROR" and recs[1].exc_info is not None    # genuine failure: full traceback kept
    with session_scope(engine) as s:   # nothing was saved by the failed transactions
        assert "([A-Z" not in str((s.scalar(select(m.ValidationRule).where(m.ValidationRule.rule_code == "TAG-005")).params or {}))
