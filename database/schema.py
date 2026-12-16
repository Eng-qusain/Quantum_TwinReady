"""Schema creation and idempotent reference-data seeding (rules, users)."""
from __future__ import annotations

import logging

from sqlalchemy import Engine, func, inspect, select, text
from sqlalchemy.orm import Session

import config
from database.connection import get_engine, session_scope
from database.models import Base, User, ValidationRule

log = logging.getLogger(__name__)

DEFAULT_RULES: list[tuple] = [
    # code, name, KPI category, severity, description, params
    ("TAG-001", "Missing TAG", "Completeness", "Critical", "Record has no TAG.", {}),
    ("TAG-002", "Duplicate TAG", "Uniqueness", "High", "TAG occurs more than once (after normalization). Domain registers are compared with each other; the asset register is compared within itself.", {}),
    ("TAG-003", "Invalid characters", "Validity", "Medium", "TAG contains characters outside A-Z, a-z, 0-9 and '-'.", {"allowed": "A-Za-z0-9-"}),
    ("TAG-004", "Leading/trailing spaces", "Validity", "Low", "TAG has leading or trailing whitespace.", {}),
    ("TAG-005", "Incorrect naming pattern", "Validity", "Medium", "Canonical form of the TAG does not match the configured pattern.", {"pattern": config.DEFAULT_TAG_PATTERN}),
    ("TAG-006", "Unexpected TAG prefix", "Validity", "Medium", "Prefix is not in the configured prefix list.", {"prefixes": config.DEFAULT_TAG_PREFIXES}),
    ("TAG-007", "Inconsistent naming convention", "Consistency", "Low", "TAG is written differently from its canonical form (case, separator, missing hyphen).", {}),
    ("TAG-008", "Missing functional class", "Completeness", "Medium", "Equipment/instrument/valve/document type is blank.", {}),
    ("TAG-009", "Missing description", "Completeness", "Medium", "Name/description is blank.", {}),
    ("TAG-010", "Invalid equipment type", "Validity", "Medium", "Type is not in the configured list.", {"types": config.TYPE_LISTS}),
    ("TAG-011", "Invalid field/facility assignment", "Validity", "High", "Field/facility/area is missing or inconsistent with the hierarchy.", {}),
    ("TAG-012", "Broken equipment relationship", "Referential Integrity", "High", "Referenced equipment/line TAG does not exist.", {}),
    ("TAG-013", "TAG prefix does not match type", "Consistency", "Medium", "TAG prefix implies a different equipment/valve/instrument type than recorded.", {"map": config.PREFIX_TYPE_MAP}),
    ("ATT-001", "Missing unit", "Completeness", "Medium", "Value present but engineering unit is blank.", {}),
    ("ATT-002", "Invalid pressure/temperature value", "Validity", "High", "Non-positive design pressure/rating, negative pressure, or operating value above design value.", {}),
    ("ATT-003", "Invalid instrument range", "Validity", "Medium", "Range minimum is not below range maximum.", {}),
    ("ATT-004", "Missing mandatory attribute", "Completeness", "Medium", "Other configured mandatory fields are blank.", {"mandatory": config.MANDATORY_FIELDS, "conditional": config.CONDITIONAL_MANDATORY}),
    ("ATT-005", "Invalid or inconsistent unit", "Validity", "Medium", "Unit is not recognised or does not suit the measurement service.", {}),
    ("REF-001", "Unknown P&ID reference", "Referential Integrity", "High", "P&ID reference not found in the document register (or is not a P&ID).", {}),
    ("REF-002", "Missing datasheet link", "Completeness", "Medium", "Datasheet reference is blank.", {}),
    ("REF-003", "Unknown datasheet reference", "Referential Integrity", "Medium", "Datasheet reference not found in the document register.", {}),
    ("REF-004", "Unknown 3D model reference", "Referential Integrity", "Medium", "3D model reference not found in the model object register.", {}),
    ("CON-001", "Reference differs in naming", "Consistency", "Low", "Reference resolves to a TAG only after normalization (written differently in the two records).", {}),
    ("CON-002", "Associated record in a different field", "Consistency", "Medium", "Associated equipment/line belongs to a different field.", {}),
    ("TWN-001", "Asset without model object", "Referential Integrity", "Medium", "Asset in scope has no 3D model object carrying its TAG (only checked once a model object register exists).", {"categories": config.MODELED_CATEGORIES}),
    ("TWN-002", "Model object without asset", "Referential Integrity", "High", "Model object TAG not found in the asset register.", {}),
    ("TWN-003", "Duplicate model identifier", "Uniqueness", "High", "Model object ID is used by more than one object.", {}),
]

DEFAULT_USERS = [
    ("admin", "Administrator (demo)", "Administrator"),
    ("data.steward", "Data Steward (demo)", "Data Steward"),
    ("reviewer", "Engineering Reviewer (demo)", "Reviewer"),
    ("viewer", "Read-only Viewer (demo)", "Viewer"),
]


def init_db(engine: Engine | None = None, drop_first: bool = False) -> Engine:
    engine = engine or get_engine()
    if drop_first:
        Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    _migrate(engine)
    with session_scope(engine) as s:
        seed_reference_data(s)
    return engine


_ADDED_COLUMNS = {   # table -> [(column, DDL type)]  (columns added after the table first shipped)
    "validation_results": [("run_id", "INTEGER REFERENCES validation_runs(id)")],
    "data_quality_issues": [("source_type", "VARCHAR(20)"), ("source_key", "VARCHAR(200)"), ("created_by", "VARCHAR(80)"),
                            ("created_at", "DATETIME"), ("updated_at", "DATETIME")],
    "users": [("password_hash", "VARCHAR(255)"), ("failed_logins", "INTEGER DEFAULT 0"), ("locked_until", "DATETIME"), ("last_login", "DATETIME")],
}
_ADDED_INDEXES = ["CREATE INDEX IF NOT EXISTS ix_validation_results_run_id ON validation_results (run_id)",
                  "CREATE INDEX IF NOT EXISTS ix_data_quality_issues_source_key ON data_quality_issues (source_key)"]


def _migrate(engine: Engine) -> None:
    """Lightweight forward migrations for databases created by earlier phases (idempotent)."""
    insp = inspect(engine)
    with engine.begin() as conn:
        for table, cols in _ADDED_COLUMNS.items():
            have = {c["name"] for c in insp.get_columns(table)}
            for name, ddl in cols:
                if name not in have:
                    ddl = ddl.replace("DATETIME", "TIMESTAMP") if engine.dialect.name == "postgresql" else ddl      # DATETIME is SQLite-only
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))
                    log.info("Migrated %s: added %s", table, name)
        for stmt in _ADDED_INDEXES:
            conn.execute(text(stmt))


def seed_reference_data(session: Session) -> None:
    """Insert default validation rules and demo users if missing (idempotent)."""
    existing = set(session.scalars(select(ValidationRule.rule_code)))
    for old in session.scalars(select(ValidationRule).where(ValidationRule.rule_code == "TWN-001")):   # Phase 4 databases hold the placeholder text
        if "(Evaluated in Phase 5.)" in (old.description or ""):
            old.description = next(d for c, _, _, _, d, _ in DEFAULT_RULES if c == "TWN-001")
            old.params = {**(old.params or {}), "categories": (old.params or {}).get("categories") or list(config.MODELED_CATEGORIES)}
    for code, name, cat, sev, desc, params in DEFAULT_RULES:
        if code not in existing:
            session.add(ValidationRule(rule_code=code, name=name, category=cat, severity=sev,
                                       description=desc, params=params))
    existing_users = set(session.scalars(select(User.username)))
    for username, full, role in DEFAULT_USERS:
        if username not in existing_users:
            session.add(User(username=username, full_name=full, role=role))


def table_counts(engine: Engine | None = None) -> dict[str, int]:
    engine = engine or get_engine()
    with session_scope(engine) as s:
        return {t.name: s.scalar(select(func.count()).select_from(t)) or 0 for t in Base.metadata.sorted_tables}
