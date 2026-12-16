import pandas as pd
import pytest

from database.connection import session_scope
from database.seed import seed_sample_data
from services import sample_data


@pytest.fixture(scope="module")
def data():
    return sample_data.generate()


def test_minimum_record_counts(data):
    assert len(data["assets"]) >= 100 and len(data["wells"]) >= 30 and len(data["pipelines"]) >= 50
    assert len(data["equipment"]) >= 50 and len(data["instruments"]) >= 50
    assert len(data["documents"]) >= 50 and len(data["model_objects"]) >= 50
    assert len(data["doc_extracts"]) >= 200 and len(data["recon_manifest"]) >= 60


def test_generation_is_reproducible(data):
    pd.testing.assert_frame_equal(data["equipment"], sample_data.generate()["equipment"])


def test_all_rows_labelled_fictional(data):
    for name in ["assets", "wells", "pipelines", "equipment", "valves", "instruments", "documents", "model_objects"]:
        assert (data[name]["data_label"] == sample_data.LABEL).all()


def test_injected_defects_are_present_in_data(data):
    eq = data["equipment"]
    assert eq["equipment_tag"].duplicated().any()
    assert eq["equipment_name"].isna().sum() >= 5
    assert eq["pressure_unit"].isna().any() and data["instruments"]["unit"].isna().any()
    assert (eq["operating_pressure"] > eq["design_pressure"]).any()
    docs = set(data["documents"]["document_number"])
    assert (~eq["pid_reference"].isin(docs)).any()
    assert eq["datasheet_reference"].isna().any()
    assert (eq["equipment_tag"].str.strip() != eq["equipment_tag"]).any() or eq["equipment_tag"].str.contains("[a-z_]").any()
    assets = set(data["assets"]["asset_tag"])
    assert (~data["model_objects"]["equipment_tag"].isin(assets)).sum() >= 5
    assert data["model_objects"]["model_object_id"].duplicated().any()
    assert set(data["defect_manifest"]["defect_type"]) >= {"duplicate_tag", "missing_description", "missing_unit", "invalid_pressure",
                                                           "incorrect_reference", "missing_document_link", "inconsistent_naming", "unmatched_model_object"}


def test_seed_loads_database_and_keeps_source_records(engine, tmp_path):
    from database.schema import table_counts
    with session_scope(engine) as s:
        counts = seed_sample_data(s, tmp_path)
    tc = table_counts(engine)
    assert tc["assets"] == counts["assets"] >= 100
    assert tc["source_records"] == sum(counts.values())  # nothing silently discarded
    assert tc["fields"] == 6 and tc["audit_logs"] >= 1
