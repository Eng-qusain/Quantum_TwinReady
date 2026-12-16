import pandas as pd
import pytest
from sqlalchemy import func, select

import config
from database import models as m
from database.connection import session_scope
from modules import quality_engine as qe
from modules import reconciliation as rc
from services import data_normalization as dn
from tests.helpers import frames


def ex(cmp_id, **datasets):
    return rc.reconcile(frames(**datasets), [cmp_id]).exceptions


def types(df):
    return sorted(df["exception_type"])


def eq(tag="P-101", **kw):
    return {"equipment_tag": tag, "equipment_name": "Transfer Pump", "equipment_type": "Pump", "design_pressure": 10.0, "operating_pressure": 6.0, "pressure_unit": "bar",
            "design_temperature": 100.0, "temperature_unit": "degC", "datasheet_reference": "DS-1", "pid_reference": "PID-1", **kw}


def ds(tag="P-101", **kw):
    return {"source_type": "Equipment Datasheet", "document_number": "DS-1", "document_revision": "A", "tag": tag, "description": "Transfer Pump", "item_class": "Equipment",
            "item_type": "Pump", "design_pressure": 10.0, "operating_pressure": 6.0, "pressure_unit": "bar", "design_temperature": 100.0, "temperature_unit": "degC", **kw}


DOCS = [{"document_number": "DS-1", "revision": "A", "document_type": "Equipment Datasheet"}, {"document_number": "PID-1", "revision": "B", "document_type": "P&ID"},
        {"document_number": "PID-2", "revision": "A", "document_type": "P&ID"}]


def run_ds(e=None, d=None, docs=DOCS):
    return ex("equipment_datasheet", equipment=[e or eq()], doc_extracts=[d or ds()], documents=docs)


# ------------------------------------------------------------------ matching and the clean case
def test_identical_sources_produce_no_exceptions():
    assert run_ds().empty


def test_matching_ignores_case_separators_and_reports_spelling_only():
    r = run_ds(eq("p101"), ds("P-101"))
    assert types(r) == ["TAG spelling differs"] and r.iloc[0]["severity"] == "Low"
    assert run_ds(eq(" P-101 "), ds("P-101")).empty          # whitespace-only is TAG-004 territory, not a reconciliation exception


def test_missing_record_unmatched_tag_and_ambiguous_duplicates():
    r = ex("equipment_datasheet", equipment=[eq("P-101"), eq("P-102")], doc_extracts=[ds("P-101"), ds("P-999")], documents=DOCS)
    assert dict(zip(r["tag"], r["exception_type"])) == {"P-102": "Missing record", "P-999": "Unmatched TAG"}
    d = ex("equipment_datasheet", equipment=[eq("P-101"), eq("P-101", equipment_name="Other")], doc_extracts=[ds("P-101", description="Different")], documents=DOCS)
    assert types(d) == ["Duplicate TAG (ambiguous match)"]  # one exception, attributes NOT compared


# ------------------------------------------------------------------ values, units, tolerance
def test_text_attributes_blank_vs_conflict():
    assert types(run_ds(eq(equipment_name="Booster Pump"))) == ["Conflicting description"]
    r = run_ds(eq(equipment_name=None))
    assert types(r) == ["Missing value"] and "blank in Equipment Register" in r.iloc[0]["detail"]
    assert types(run_ds(eq(equipment_type="Compressor"))) == ["Different equipment type"]
    assert run_ds(eq(equipment_name="  transfer   PUMP ")).empty          # case/whitespace-insensitive


def test_pressure_tolerance_and_conflict():
    assert run_ds(eq(design_pressure=10.04)).empty                          # 0.4 % < 0.5 % tolerance
    r = run_ds(eq(design_pressure=10.2))
    assert types(r) == ["Conflicting pressure rating"] and r.iloc[0]["attribute"] == "design_pressure" and r.iloc[0]["severity"] == "High"
    assert run_ds(eq(design_pressure=10.2), ds()).shape[0] == 1
    assert rc.reconcile(frames(equipment=[eq(design_pressure=10.2)], doc_extracts=[ds()], documents=DOCS), ["equipment_datasheet"], tolerance_pct=5).exceptions.empty


def test_unit_conflicts_equivalent_vs_not_equivalent():
    eqv = run_ds(eq(design_pressure=1.0, operating_pressure=0.6), ds(design_pressure=100.0, operating_pressure=60.0, pressure_unit="kPa"))
    assert set(eqv["exception_type"]) == {"Conflicting unit"} and (eqv["severity"] == "Low").all()
    bad = run_ds(eq(), ds(pressure_unit="psi"))
    assert "Conflicting unit" in set(bad["exception_type"]) and (bad[bad.exception_type == "Conflicting unit"]["severity"] == "High").all()
    assert "Conflicting pressure rating" not in set(bad["exception_type"])    # different units are reported as a unit problem, not as two wrong numbers


def test_temperature_units_convert():
    assert set(run_ds(eq(design_temperature=100.0), ds(design_temperature=212.0, temperature_unit="degF"))["exception_type"]) == {"Conflicting unit"}
    r = run_ds(eq(design_temperature=100.0), ds(design_temperature=130.0))
    assert types(r) == ["Conflicting temperature rating"]


def test_missing_unit_on_one_side_is_reported():
    r = run_ds(eq(pressure_unit=None))
    assert set(r["exception_type"]) == {"Missing value"} and "pressure_unit" in set(r["attribute"])


# ------------------------------------------------------------------ document references and revisions
def test_document_links_and_revisions():
    assert types(run_ds(eq(datasheet_reference=None))) == ["Missing document reference"]
    assert types(run_ds(eq(datasheet_reference="DS-9"))) == ["Incorrect document reference"]
    r = run_ds(d=ds(document_revision="Z"))
    assert types(r) == ["Incorrect revision reference"] and r.iloc[0]["left_value"] == "A" and r.iloc[0]["right_value"] == "Z"
    assert types(run_ds(d=ds(document_number="DS-404"), e=eq(datasheet_reference="DS-404"))) == ["Missing document reference"]   # cited document not registered


# ------------------------------------------------------------------ line list
def test_pipeline_vs_line_list():
    pl = {"line_tag": "L-101", "from_equipment": "P-101", "to_equipment": "V-101", "nominal_diameter_in": 6.0, "pipe_material": "RTP", "fluid_service": "Crude Oil",
          "design_pressure": 25.0, "pressure_unit": "bar", "design_temperature": 65.0, "temperature_unit": "degC", "pid_reference": "PID-1", "line_list_reference": "LL-1"}
    ll = {"source_type": "Line List", "document_number": "LL-1", "document_revision": "A", "tag": "L-101", "item_class": "Line", "from_item": "p101", "to_item": "V-101",
          "nominal_diameter_in": 6.0, "pipe_material": "RTP", "fluid_service": "Crude Oil", "design_pressure": 25.0, "pressure_unit": "bar", "design_temperature": 65.0,
          "temperature_unit": "degC", "pid_reference": "PID-1"}
    docs = [{"document_number": "LL-1", "revision": "A"}]
    assert ex("pipeline_linelist", pipelines=[pl], doc_extracts=[ll], documents=docs).empty         # 'p101' == 'P-101'
    r = ex("pipeline_linelist", pipelines=[{**pl, "nominal_diameter_in": 8.0, "pipe_material": "Carbon Steel", "design_pressure": -5.0}], doc_extracts=[ll], documents=docs)
    assert sorted(zip(r["exception_type"], r["attribute"])) == [("Conflicting attribute", "nominal_diameter_in"), ("Conflicting attribute", "pipe_material"),
                                                                ("Conflicting pressure rating", "design_pressure")]


# ------------------------------------------------------------------ P&ID tag lists
def pid(tag, doc="PID-1", cls="Equipment", typ="Pump", rev="B"):
    return {"source_type": "P&ID Tag List", "document_number": doc, "document_revision": rev, "tag": tag, "item_class": cls, "item_type": typ}


def run_pid(eqs, pids, docs=DOCS):
    return ex("equipment_pid", equipment=eqs, doc_extracts=pids, documents=docs)


def test_pid_clean_and_each_failure_mode():
    assert run_pid([eq("P-101")], [pid("P-101"), pid("P-777", doc="PID-2", rev="A")]).shape[0] == 1          # only the extra TAG on PID-2 is a 'Missing record'
    r = run_pid([eq("P-101")], [pid("P-101", doc="PID-2", rev="A"), pid("P-500")])
    assert dict(zip(r["tag"], r["exception_type"])) == {"P-101": "Incorrect document reference", "P-500": "Missing record"}
    assert types(run_pid([eq("P-101")], [pid("P-500")])) == ["Missing record", "Unmatched TAG"]     # on its P&ID's list? no -> unmatched
    assert types(run_pid([eq("P-101", pid_reference=None)], [pid("P-101")])) == ["Missing document reference"]
    assert types(run_pid([eq("P-101", pid_reference="PID-404")], [pid("P-101")])) == ["Incorrect document reference"]
    assert types(run_pid([eq("P-101", equipment_type="Tank")], [pid("P-101")])) == ["Different equipment type"]


def test_pid_revision_is_reported_once_per_drawing():
    r = run_pid([eq("P-101"), eq("P-102")], [pid("P-101", rev="Q"), pid("P-102", rev="Q")])
    rev = r[r.exception_type == "Incorrect revision reference"]
    assert len(rev) == 1 and rev.iloc[0]["tag"] == "PID-1"


def test_instrument_index_vs_pid_uses_instrument_class():
    ins = {"instrument_tag": "PT-101", "instrument_type": "Pressure Transmitter", "pid_reference": "PID-1"}
    r = ex("instrument_pid", instruments=[ins], doc_extracts=[pid("PT-101", cls="Instrument", typ="Level Transmitter"), pid("P-101")], documents=DOCS)
    assert types(r) == ["Different equipment type"]                      # the equipment TAG on the same P&ID is not an instrument -> ignored here


# ------------------------------------------------------------------ 3D and asset register
def test_asset_vs_3d():
    assets = [{"asset_tag": "P-101", "category": "Equipment"}, {"asset_tag": "WH-001", "category": "Well"}, {"asset_tag": "V-101", "category": "Valve"}]
    objs = [{"model_object_id": "M-1", "equipment_tag": "P-101", "object_type": "Valve"}, {"model_object_id": "M-9", "equipment_tag": "ZZ-9", "object_type": "Equipment"}]
    r = ex("asset_3d", assets=assets, model_objects=objs, equipment=[eq("P-101", model_3d_reference="M-2")])
    got = sorted(zip(r["tag"], r["exception_type"]))
    assert got == [("P-101", "Conflicting 3D reference"), ("P-101", "Different equipment type"), ("V-101", "Missing 3D object reference"), ("ZZ-9", "Unmatched TAG")]
    assert "WH-001" not in set(r["tag"])                                  # wells are not expected to have 3D objects


def test_asset_register_vs_detailed_registers():
    assets = [{"asset_tag": "P-101", "asset_name": "Old name", "category": "Valve", "status": "Standby", "field": "Alpha", "id": 1}, {"asset_tag": "X-1", "category": "Equipment"}]
    r = ex("asset_registers", assets=assets, equipment=[eq("P-101", equipment_status="Operating", field="Beta"), eq("P-202")])
    got = sorted(zip(r["tag"], r["exception_type"], r["attribute"]))
    assert ("P-101", "Different equipment type", "category") in got and ("P-101", "Conflicting description", "asset_name") in got
    assert ("P-101", "Conflicting status", "status") in got and ("P-101", "Conflicting location", "field") in got
    assert ("P-202", "Missing record", "tag") in got and ("X-1", "Unmatched TAG", "tag") in got


# ------------------------------------------------------------------ keys, report layout
def test_exception_key_is_stable_and_ignores_values():
    a = run_ds(eq(design_pressure=11.0)).iloc[0]["exception_key"]
    b = run_ds(eq(design_pressure=12.0)).iloc[0]["exception_key"]
    c = run_ds(eq(operating_pressure=9.0)).iloc[0]["exception_key"]
    assert a == b and a != c and len(a) == 20


def test_exception_report_is_side_by_side():
    rep = rc.exception_report(rc.review_status(run_ds(eq(design_pressure=11.0)), pd.DataFrame(columns=["exception_key", "decision", "approved_value", "comment", "reviewed_by",
                                                                                                      "reviewed_at", "issue_id", "left_value", "right_value"])))
    assert {"register_value", "source_value", "register_source", "source_document", "recommended_action", "review_status"} <= set(rep.columns)
    assert rep.iloc[0]["register_value"] == "11 bar" and rep.iloc[0]["source_value"] == "10 bar" and rep.iloc[0]["review_status"] == "Not reviewed"


# ------------------------------------------------------------------ reviews
def test_review_rules_audit_and_stale_detection(engine):
    e = run_ds(eq(design_pressure=11.0)).iloc[0].to_dict()
    with session_scope(engine) as s:
        for bad in (dict(decision="Nope", reviewed_by="a"), dict(decision="Deferred", reviewed_by=" "), dict(decision="Custom correction", reviewed_by="a"),
                    dict(decision="Not a discrepancy (waived)", reviewed_by="a")):
            with pytest.raises(ValueError):
                rc.save_review(s, e, **bad)
        r = rc.save_review(s, e, "Register value is correct", "Eng. A", comment="checked P&ID")
        assert r.approved_value == "11 bar"
        rc.save_review(s, e, "Source document value is correct", "Eng. B")
        assert s.scalar(select(func.count()).select_from(m.ReconciliationReview)) == 1                    # upsert
        assert s.scalar(select(func.count()).select_from(m.AuditLog).where(m.AuditLog.action == "reconciliation_review")) == 2
    ov = rc.review_status(pd.DataFrame([e]), rc.load_reviews(engine))
    assert ov.iloc[0]["review_status"] == "Source document value is correct" and ov.iloc[0]["approved_value"] == "10 bar"
    changed = dict(e, left_value="12 bar")
    assert rc.review_status(pd.DataFrame([changed]), rc.load_reviews(engine)).iloc[0]["review_status"] == "Re-review needed"


# ------------------------------------------------------------------ sample data
def test_every_manifest_discrepancy_is_detected(seeded_engine, tmp_path):
    engine = seeded_engine
    from services import sample_data
    man = sample_data.generate()["recon_manifest"]       # deterministic: identical to the manifest written next to the seeded data
    res = rc.reconcile(qe.load_frames(engine)).exceptions
    assert len(man) >= 60 and set(man["origin"]) == {"injected source discrepancy", "register defect"}
    missed = []
    for r in man.itertuples():
        sub = res[(res.comparison == r.comparison) & (res.exception_type == r.expected_exception) & (res.tag.map(dn.normalize_tag_key) == dn.normalize_tag_key(r.record_key))]
        if r.expected_exception != "Duplicate TAG (ambiguous match)" and isinstance(r.attribute, str):
            sub = sub[sub.attribute == r.attribute]
        if sub.empty:
            missed.append((r.comparison, r.record_key, r.expected_exception, r.attribute))
    assert not missed, missed


def test_reconciliation_never_modifies_registers(seeded_engine):
    engine = seeded_engine
    before = {t: pd.read_sql(f"SELECT * FROM {t}", engine) for t in ("equipment", "assets", "pipelines", "document_extracts", "documents")}
    res = rc.reconcile(qe.load_frames(engine))
    with session_scope(engine) as s:
        rc.save_review(s, res.exceptions.iloc[0].to_dict(), "Custom correction", "Eng. A", approved_value="whatever")
    for t, df in before.items():
        pd.testing.assert_frame_equal(df, pd.read_sql(f"SELECT * FROM {t}", engine))
    assert res.exceptions["exception_key"].is_unique and set(res.exceptions["severity"]) <= set(config.SEVERITIES)
    assert set(res.exceptions["exception_type"]) <= set(config.RECON_SEVERITY)
