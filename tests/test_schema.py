from sqlalchemy import inspect, text

from database.models import Base
from database.schema import table_counts

REQUIRED = {"fields", "facilities", "areas", "assets", "wells", "pipelines", "equipment", "valves", "instruments", "documents",
            "model_objects", "import_batches", "source_records", "validation_rules", "validation_results", "data_quality_issues",
            "issue_history", "users", "audit_logs", "validation_runs", "app_settings", "document_extracts", "reconciliation_reviews", "twin_readiness_runs", "twin_readiness_results"}


def test_all_required_tables_exist(engine):
    assert REQUIRED <= set(inspect(engine).get_table_names())
    assert REQUIRED == {t.name for t in Base.metadata.sorted_tables}


def test_reference_data_seeded_and_idempotent(engine):
    from database.connection import session_scope
    from database.schema import seed_reference_data
    before = table_counts(engine)
    with session_scope(engine) as s:
        seed_reference_data(s)
    assert table_counts(engine) == before
    assert before["validation_rules"] >= 26 and before["users"] >= 1


def test_foreign_keys_enforced(engine):
    import pytest
    from sqlalchemy.exc import IntegrityError
    with pytest.raises(IntegrityError):
        with engine.begin() as c:
            c.execute(text("INSERT INTO facilities (field_id, name) VALUES (9999, 'X')"))


def test_issue_status_constraint(engine):
    import pytest
    from sqlalchemy.exc import IntegrityError
    with pytest.raises(IntegrityError):
        with engine.begin() as c:
            c.execute(text("INSERT INTO data_quality_issues (issue_code, category, description, severity, priority, status, date_identified) "
                           "VALUES ('X1','c','d','High','P1','Bogus','2026-01-01')"))
