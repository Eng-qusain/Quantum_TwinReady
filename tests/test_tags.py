
from modules.tag_validator import canonical_tag, tag_prefix
from modules.validation_config import ValidationConfig
from tests.helpers import eq, hits, run


def test_canonical_and_prefix():
    assert canonical_tag("p-103") == "P-103" and canonical_tag("P103") == "P-103" and canonical_tag(" P_105 ") == "P-105"
    assert canonical_tag("N/A") is None and canonical_tag(None) is None
    assert tag_prefix("SEP-502") == "SEP" and tag_prefix("garbage") is None


def test_tag_001_missing_incl_na_tokens():
    r = run(equipment=[eq("P-101"), eq(None), eq("  "), eq("N/A")])
    assert sorted(hits(r, "TAG-001")["record_id"]) == [2, 3, 4]


def test_tag_002_duplicates_normalized_and_cross_register():
    r = run(equipment=[eq("P-101"), eq("p101"), eq("P-102")], valves=[{"valve_tag": "P-102", "valve_type": "Gate"}])
    d = hits(r, "TAG-002")
    assert set(zip(d["record_table"], d["record_id"])) == {("equipment", 1), ("equipment", 2), ("equipment", 3), ("valves", 1)}
    assert "after normalization" in d.iloc[0]["description"]


def test_tag_002_asset_register_is_compared_within_itself_only():
    r = run(assets=[{"asset_tag": "P-101"}, {"asset_tag": "P-102"}], equipment=[eq("P-101")])
    assert hits(r, "TAG-002").empty
    r = run(assets=[{"asset_tag": "P-101"}, {"asset_tag": "P 101"}])
    assert len(hits(r, "TAG-002", "assets")) == 2


def test_tag_003_004_characters_and_spaces():
    r = run(equipment=[eq("P_105"), eq(" P-106"), eq("P-107 "), eq("P-108")])
    assert list(hits(r, "TAG-003")["record_id"]) == [1]
    assert sorted(hits(r, "TAG-004")["record_id"]) == [2, 3]
    assert "'P-106'" in hits(r, "TAG-004").iloc[0]["recommended_correction"]


def test_tag_005_pattern_and_custom_pattern():
    r = run(equipment=[eq("ABC"), eq("12-A"), eq("P-101")])
    assert sorted(hits(r, "TAG-005")["record_id"]) == [1, 2]
    cfg = ValidationConfig.default()
    cfg.rules["TAG-005"].params["pattern"] = r"^[A-Z]{1,4}-\d{5}$"   # user-configurable pattern
    assert sorted(hits(run(cfg, equipment=[eq("P-101"), eq("P-10001")]), "TAG-005")["record_id"]) == [1]


def test_tag_006_prefix_configurable():
    r = run(equipment=[eq("ZZ-900"), eq("P-101")])
    assert list(hits(r, "TAG-006")["record_id"]) == [1]
    cfg = ValidationConfig.default()
    cfg.rules["TAG-006"].params["prefixes"] = {**cfg.prefixes, "ZZ": "Test class"}
    assert hits(run(cfg, equipment=[eq("ZZ-900")]), "TAG-006").empty


def test_tag_007_inconsistent_naming_but_not_plain_whitespace():
    r = run(equipment=[eq("p-103"), eq("P103"), eq(" P-104"), eq("P-105")])
    assert sorted(hits(r, "TAG-007")["record_id"]) == [1, 2]
    assert "P-103" in hits(r, "TAG-007").iloc[0]["recommended_correction"]


def test_tag_008_009_010_class_description_type():
    r = run(equipment=[eq("P-101", equipment_type=None), eq("P-102", equipment_name=None), eq("P-103", equipment_type="Spaceship")])
    assert list(hits(r, "TAG-008")["record_id"]) == [1]
    assert list(hits(r, "TAG-009")["record_id"]) == [2]
    assert list(hits(r, "TAG-010")["record_id"]) == [3]


def test_tag_011_location():
    loc = dict(field_id=1, facility_id=1, area_id=1)
    e = [eq("P-101", **{**loc, "field_id": None}), eq("P-102", **{**loc, "facility_id": None}), eq("P-103", **loc), eq("P-104", **{**loc, "facility_id": 2})]
    import pandas as pd
    from tests.helpers import frames
    from modules import quality_engine as qe
    fr = frames(equipment=e)
    fr["_hierarchy"] = pd.DataFrame({"field_id": [1], "facility_id": [1], "area_id": [1]})
    res = qe.run_engine(fr, ValidationConfig.default())
    assert sorted(hits(res, "TAG-011")["record_id"]) == [1, 2, 4]   # 4: facility 2 does not belong to field 1


def test_tag_012_broken_relationships_and_normalized_match_is_not_broken():
    r = run(equipment=[eq("P-101"), eq("P-102")],
            pipelines=[{"line_tag": "L-101", "from_equipment": "P-101", "to_equipment": "P-999"}, {"line_tag": "L-102", "from_equipment": "p102", "to_equipment": "P-101"}],
            instruments=[{"instrument_tag": "PT-101", "associated_equipment_tag": "P-404", "associated_line_tag": "L-101"}],
            wells=[{"well_tag": "WH-001", "associated_flowline": "L-555"}])
    d = hits(r, "TAG-012")
    assert set(zip(d["record_table"], d["record_id"])) == {("pipelines", 1), ("instruments", 1), ("wells", 1)}
    assert hits(r, "CON-001")["record_table"].tolist() == ["pipelines"]     # 'p102' resolves only after normalization


def test_tag_013_prefix_type_mismatch():
    r = run(equipment=[eq("P-101", equipment_type="Separator"), eq("SEP-101", equipment_type="Separator")])
    assert list(hits(r, "TAG-013")["record_id"]) == [1]


def test_disabled_rule_and_severity_are_configurable():
    cfg = ValidationConfig.default()
    cfg.rules["TAG-001"].enabled = False
    assert hits(run(cfg, equipment=[eq(None)]), "TAG-001").empty
    cfg = ValidationConfig.default()
    cfg.rules["TAG-004"].severity = "Critical"
    assert hits(run(cfg, equipment=[eq(" P-101")]), "TAG-004").iloc[0]["severity"] == "Critical"


def test_every_finding_has_required_result_fields():
    r = run(equipment=[eq("P_1"), eq(None)])
    need = {"record_id", "tag", "rule_code", "issue_type", "severity", "description", "recommended_correction", "validated_at"}
    assert need <= set(r.findings.columns)
    assert r.findings[list(need)].drop(columns=["tag"]).notna().all().all()
