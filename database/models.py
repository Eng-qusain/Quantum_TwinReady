"""SQLAlchemy ORM models (25 tables).

Design notes
------------
* Original imported rows live in ``source_records`` (raw JSON, never modified);
  normalized engineering records live in the domain tables.
* TAG columns are indexed but deliberately NOT unique: legacy data contains
  duplicates and the validation engine must be able to load and report them.
* Value columns (pressures, ranges) have no CHECK constraints for the same reason;
  validity is enforced by the validation engine, not by rejecting rows at load time.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import (JSON, Boolean, CheckConstraint, Date, DateTime, Float, ForeignKey,
                        Index, Integer, String, Text, UniqueConstraint, event)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

import config


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _in(column: str, values: list[str]) -> str:
    quoted = ", ".join("'" + v.replace("'", "''") + "'" for v in values)
    return f"{column} IN ({quoted})"


class Base(DeclarativeBase):
    pass


class LocationMixin:
    field_id: Mapped[int | None] = mapped_column(ForeignKey("fields.id"), index=True)
    facility_id: Mapped[int | None] = mapped_column(ForeignKey("facilities.id"), index=True)
    area_id: Mapped[int | None] = mapped_column(ForeignKey("areas.id"))


class ProvenanceMixin:
    import_batch_id: Mapped[int | None] = mapped_column(ForeignKey("import_batches.id"), index=True)
    source_record_id: Mapped[int | None] = mapped_column(ForeignKey("source_records.id"))
    is_fictional: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


# --------------------------------------------------------------------------- hierarchy
class Field(Base):
    __tablename__ = "fields"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(10), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    field_type: Mapped[str] = mapped_column(String(30), default="Oilfield")
    company: Mapped[str] = mapped_column(String(100), default=config.COMPANY_NAME)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class Facility(Base):
    __tablename__ = "facilities"
    __table_args__ = (UniqueConstraint("field_id", "name", name="uq_facility_field_name"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    field_id: Mapped[int] = mapped_column(ForeignKey("fields.id"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    facility_type: Mapped[str | None] = mapped_column(String(50))


class Area(Base):
    __tablename__ = "areas"
    __table_args__ = (UniqueConstraint("facility_id", "name", name="uq_area_facility_name"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    facility_id: Mapped[int] = mapped_column(ForeignKey("facilities.id"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)


# --------------------------------------------------------------------------- import tracking
class ImportBatch(Base):
    __tablename__ = "import_batches"
    id: Mapped[int] = mapped_column(primary_key=True)
    batch_code: Mapped[str] = mapped_column(String(40), unique=True, nullable=False)
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    file_hash: Mapped[str | None] = mapped_column(String(64))
    target_dataset: Mapped[str] = mapped_column(String(50), nullable=False)
    encoding: Mapped[str | None] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(String(30), default="Pending")
    row_count: Mapped[int] = mapped_column(Integer, default=0)
    accepted_count: Mapped[int] = mapped_column(Integer, default=0)
    rejected_count: Mapped[int] = mapped_column(Integer, default=0)
    imported_by: Mapped[str | None] = mapped_column(String(80))
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime)
    notes: Mapped[str | None] = mapped_column(Text)


class SourceRecord(Base):
    """Immutable copy of every imported row (original values, original column names)."""
    __tablename__ = "source_records"
    __table_args__ = (Index("ix_source_batch_dataset", "batch_id", "dataset"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("import_batches.id"), nullable=False)
    dataset: Mapped[str] = mapped_column(String(50), nullable=False)
    row_number: Mapped[int] = mapped_column(Integer, nullable=False)
    raw_data: Mapped[Any] = mapped_column(JSON, nullable=False)
    mapped_data: Mapped[Any | None] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(20), default="Accepted")
    rejection_reason: Mapped[str | None] = mapped_column(Text)


# --------------------------------------------------------------------------- engineering records
class Asset(Base, LocationMixin, ProvenanceMixin):
    """Master asset register (one row per taggable asset across all categories)."""
    __tablename__ = "assets"
    id: Mapped[int] = mapped_column(primary_key=True)
    asset_tag: Mapped[str | None] = mapped_column(String(60), index=True)
    asset_name: Mapped[str | None] = mapped_column(String(200))
    category: Mapped[str | None] = mapped_column(String(40), index=True)
    system: Mapped[str | None] = mapped_column(String(100))
    discipline: Mapped[str | None] = mapped_column(String(50))
    status: Mapped[str | None] = mapped_column(String(40))


class Well(Base, LocationMixin, ProvenanceMixin):
    __tablename__ = "wells"
    id: Mapped[int] = mapped_column(primary_key=True)
    well_tag: Mapped[str | None] = mapped_column(String(60), index=True)
    well_name: Mapped[str | None] = mapped_column(String(100))
    well_type: Mapped[str | None] = mapped_column(String(40))
    well_status: Mapped[str | None] = mapped_column(String(40))
    wellhead_equipment: Mapped[str | None] = mapped_column(String(100))
    completion_reference: Mapped[str | None] = mapped_column(String(80))
    service: Mapped[str | None] = mapped_column(String(40))
    associated_flowline: Mapped[str | None] = mapped_column(String(60))
    associated_station: Mapped[str | None] = mapped_column(String(100))
    latitude: Mapped[float | None] = mapped_column(Float)
    longitude: Mapped[float | None] = mapped_column(Float)


class Pipeline(Base, LocationMixin, ProvenanceMixin):
    __tablename__ = "pipelines"
    id: Mapped[int] = mapped_column(primary_key=True)
    line_tag: Mapped[str | None] = mapped_column(String(60), index=True)
    from_equipment: Mapped[str | None] = mapped_column(String(60))
    to_equipment: Mapped[str | None] = mapped_column(String(60))
    fluid_service: Mapped[str | None] = mapped_column(String(60))
    nominal_diameter_in: Mapped[float | None] = mapped_column(Float)
    pipe_material: Mapped[str | None] = mapped_column(String(40))
    design_pressure: Mapped[float | None] = mapped_column(Float)
    operating_pressure: Mapped[float | None] = mapped_column(Float)
    pressure_unit: Mapped[str | None] = mapped_column(String(15))
    design_temperature: Mapped[float | None] = mapped_column(Float)
    operating_temperature: Mapped[float | None] = mapped_column(Float)
    temperature_unit: Mapped[str | None] = mapped_column(String(15))
    length_km: Mapped[float | None] = mapped_column(Float)
    corrosion_allowance_mm: Mapped[float | None] = mapped_column(Float)
    pid_reference: Mapped[str | None] = mapped_column(String(80))
    line_list_reference: Mapped[str | None] = mapped_column(String(80))
    inspection_status: Mapped[str | None] = mapped_column(String(40))


class Equipment(Base, LocationMixin, ProvenanceMixin):
    __tablename__ = "equipment"
    id: Mapped[int] = mapped_column(primary_key=True)
    equipment_tag: Mapped[str | None] = mapped_column(String(60), index=True)
    equipment_name: Mapped[str | None] = mapped_column(String(200))
    equipment_type: Mapped[str | None] = mapped_column(String(60), index=True)
    manufacturer: Mapped[str | None] = mapped_column(String(100))
    model: Mapped[str | None] = mapped_column(String(100))
    serial_number: Mapped[str | None] = mapped_column(String(100))
    design_pressure: Mapped[float | None] = mapped_column(Float)
    operating_pressure: Mapped[float | None] = mapped_column(Float)
    pressure_unit: Mapped[str | None] = mapped_column(String(15))
    design_temperature: Mapped[float | None] = mapped_column(Float)
    operating_temperature: Mapped[float | None] = mapped_column(Float)
    temperature_unit: Mapped[str | None] = mapped_column(String(15))
    equipment_status: Mapped[str | None] = mapped_column(String(40))
    datasheet_reference: Mapped[str | None] = mapped_column(String(80))
    pid_reference: Mapped[str | None] = mapped_column(String(80))
    model_3d_reference: Mapped[str | None] = mapped_column(String(80))


class Valve(Base, LocationMixin, ProvenanceMixin):
    __tablename__ = "valves"
    id: Mapped[int] = mapped_column(primary_key=True)
    valve_tag: Mapped[str | None] = mapped_column(String(60), index=True)
    valve_type: Mapped[str | None] = mapped_column(String(40))
    nominal_diameter_in: Mapped[float | None] = mapped_column(Float)
    pressure_class: Mapped[int | None] = mapped_column(Integer)
    pressure_rating: Mapped[float | None] = mapped_column(Float)
    pressure_unit: Mapped[str | None] = mapped_column(String(15))
    material: Mapped[str | None] = mapped_column(String(60))
    manufacturer: Mapped[str | None] = mapped_column(String(100))
    service: Mapped[str | None] = mapped_column(String(60))
    associated_line_tag: Mapped[str | None] = mapped_column(String(60))
    pid_reference: Mapped[str | None] = mapped_column(String(80))
    datasheet_reference: Mapped[str | None] = mapped_column(String(80))
    operating_status: Mapped[str | None] = mapped_column(String(40))


class Instrument(Base, LocationMixin, ProvenanceMixin):
    __tablename__ = "instruments"
    id: Mapped[int] = mapped_column(primary_key=True)
    instrument_tag: Mapped[str | None] = mapped_column(String(60), index=True)
    instrument_type: Mapped[str | None] = mapped_column(String(60))
    measurement_service: Mapped[str | None] = mapped_column(String(60))
    unit: Mapped[str | None] = mapped_column(String(20))
    range_min: Mapped[float | None] = mapped_column(Float)
    range_max: Mapped[float | None] = mapped_column(Float)
    associated_equipment_tag: Mapped[str | None] = mapped_column(String(60))
    associated_line_tag: Mapped[str | None] = mapped_column(String(60))
    pid_reference: Mapped[str | None] = mapped_column(String(80))
    datasheet_reference: Mapped[str | None] = mapped_column(String(80))
    instrument_status: Mapped[str | None] = mapped_column(String(40))


class Document(Base, LocationMixin, ProvenanceMixin):
    __tablename__ = "documents"
    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[str | None] = mapped_column(String(40), index=True)
    document_number: Mapped[str | None] = mapped_column(String(80), index=True)
    document_title: Mapped[str | None] = mapped_column(String(300))
    document_type: Mapped[str | None] = mapped_column(String(60))
    revision: Mapped[str | None] = mapped_column(String(10))
    document_status: Mapped[str | None] = mapped_column(String(30))
    discipline: Mapped[str | None] = mapped_column(String(50))
    related_tag: Mapped[str | None] = mapped_column(String(60))
    issue_date: Mapped[date | None] = mapped_column(Date)
    source_file_name: Mapped[str | None] = mapped_column(String(255))


class DocumentExtract(Base, LocationMixin, ProvenanceMixin):
    """Reference data read from engineering documents (datasheets, line lists, P&ID tag lists) - the 'other side' of a reconciliation."""
    __tablename__ = "document_extracts"
    id: Mapped[int] = mapped_column(primary_key=True)
    source_type: Mapped[str | None] = mapped_column(String(40), index=True)
    document_number: Mapped[str | None] = mapped_column(String(80), index=True)
    document_revision: Mapped[str | None] = mapped_column(String(10))
    tag: Mapped[str | None] = mapped_column(String(60), index=True)
    description: Mapped[str | None] = mapped_column(String(200))
    item_class: Mapped[str | None] = mapped_column(String(30))
    item_type: Mapped[str | None] = mapped_column(String(60))
    design_pressure: Mapped[float | None] = mapped_column(Float)
    operating_pressure: Mapped[float | None] = mapped_column(Float)
    pressure_unit: Mapped[str | None] = mapped_column(String(15))
    design_temperature: Mapped[float | None] = mapped_column(Float)
    operating_temperature: Mapped[float | None] = mapped_column(Float)
    temperature_unit: Mapped[str | None] = mapped_column(String(15))
    nominal_diameter_in: Mapped[float | None] = mapped_column(Float)
    pipe_material: Mapped[str | None] = mapped_column(String(40))
    fluid_service: Mapped[str | None] = mapped_column(String(60))
    from_item: Mapped[str | None] = mapped_column(String(60))
    to_item: Mapped[str | None] = mapped_column(String(60))
    pid_reference: Mapped[str | None] = mapped_column(String(80))


class ModelObject(Base, LocationMixin, ProvenanceMixin):
    """Simulated 3D model object register (data readiness only - no real 3D model)."""
    __tablename__ = "model_objects"
    id: Mapped[int] = mapped_column(primary_key=True)
    model_object_id: Mapped[str | None] = mapped_column(String(40), index=True)
    equipment_tag: Mapped[str | None] = mapped_column(String(60), index=True)
    object_name: Mapped[str | None] = mapped_column(String(200))
    object_type: Mapped[str | None] = mapped_column(String(60))
    model_discipline: Mapped[str | None] = mapped_column(String(50))
    associated_document: Mapped[str | None] = mapped_column(String(80))
    model_status: Mapped[str | None] = mapped_column(String(30))
    last_validation_date: Mapped[date | None] = mapped_column(Date)


# --------------------------------------------------------------------------- validation & issues
class ValidationRule(Base):
    __tablename__ = "validation_rules"
    __table_args__ = (CheckConstraint(_in("severity", config.SEVERITIES), name="ck_rule_severity"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    rule_code: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    category: Mapped[str] = mapped_column(String(40), nullable=False)
    dataset: Mapped[str] = mapped_column(String(40), default="all")
    severity: Mapped[str] = mapped_column(String(20), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    params: Mapped[Any | None] = mapped_column(JSON)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)


class ValidationRun(Base):
    """One saved execution of the validation / quality engine (history for audit and trend charts)."""
    __tablename__ = "validation_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    run_code: Mapped[str] = mapped_column(String(30), unique=True, nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime)
    triggered_by: Mapped[str | None] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(20), default="Completed")
    record_count: Mapped[int] = mapped_column(Integer, default=0)
    finding_count: Mapped[int] = mapped_column(Integer, default=0)
    overall_score: Mapped[float | None] = mapped_column(Float)
    kpis: Mapped[Any | None] = mapped_column(JSON)
    weights: Mapped[Any | None] = mapped_column(JSON)
    config_snapshot: Mapped[Any | None] = mapped_column(JSON)


class AppSetting(Base):
    """Small key/value store for user-editable settings such as KPI weights."""
    __tablename__ = "app_settings"
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    value: Mapped[Any | None] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
    updated_by: Mapped[str | None] = mapped_column(String(80))


class ValidationResult(Base):
    __tablename__ = "validation_results"
    __table_args__ = (Index("ix_valres_table_record", "record_table", "record_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    batch_id: Mapped[int | None] = mapped_column(ForeignKey("import_batches.id"), index=True)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("validation_runs.id"), index=True)
    rule_id: Mapped[int | None] = mapped_column(ForeignKey("validation_rules.id"))
    rule_code: Mapped[str] = mapped_column(String(20), nullable=False)
    record_table: Mapped[str] = mapped_column(String(40), nullable=False)
    record_id: Mapped[int] = mapped_column(Integer, nullable=False)
    tag: Mapped[str | None] = mapped_column(String(60), index=True)
    issue_type: Mapped[str] = mapped_column(String(60), nullable=False)
    severity: Mapped[str] = mapped_column(String(20), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    recommended_correction: Mapped[str | None] = mapped_column(Text)
    validated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class DataQualityIssue(Base, LocationMixin):
    __tablename__ = "data_quality_issues"
    __table_args__ = (
        CheckConstraint(_in("status", config.ISSUE_STATUSES), name="ck_issue_status"),
        CheckConstraint(_in("severity", config.SEVERITIES), name="ck_issue_severity"),
        CheckConstraint(_in("priority", config.PRIORITIES), name="ck_issue_priority"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    issue_code: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    validation_result_id: Mapped[int | None] = mapped_column(ForeignKey("validation_results.id"))
    related_tag: Mapped[str | None] = mapped_column(String(60), index=True)
    discipline: Mapped[str | None] = mapped_column(String(50))
    category: Mapped[str] = mapped_column(String(60), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    severity: Mapped[str] = mapped_column(String(20), nullable=False)
    priority: Mapped[str] = mapped_column(String(5), default="P3", nullable=False)
    responsible_party: Mapped[str | None] = mapped_column(String(100))
    date_identified: Mapped[date] = mapped_column(Date, default=date.today)
    target_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(30), default="Open", nullable=False, index=True)
    proposed_correction: Mapped[str | None] = mapped_column(Text)
    approved_correction: Mapped[str | None] = mapped_column(Text)
    evidence: Mapped[str | None] = mapped_column(Text)
    closure_date: Mapped[date | None] = mapped_column(Date)
    reviewed_by: Mapped[str | None] = mapped_column(String(100))
    source_type: Mapped[str | None] = mapped_column(String(20))      # Validation | Reconciliation | Manual
    source_key: Mapped[str | None] = mapped_column(String(200), index=True)   # identity of the finding/exception that raised it
    created_by: Mapped[str | None] = mapped_column(String(80))
    created_at: Mapped[datetime | None] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class TwinReadinessRun(Base):
    """One saved Digital Twin data-readiness assessment (history for audit, trends and issue creation)."""
    __tablename__ = "twin_readiness_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    run_code: Mapped[str] = mapped_column(String(30), unique=True, nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    triggered_by: Mapped[str | None] = mapped_column(String(80))
    as_of_date: Mapped[date | None] = mapped_column(Date)
    in_scope: Mapped[int] = mapped_column(Integer, default=0)
    ready: Mapped[int] = mapped_column(Integer, default=0)
    ready_with_warnings: Mapped[int] = mapped_column(Integer, default=0)
    not_ready: Mapped[int] = mapped_column(Integer, default=0)
    not_reviewed: Mapped[int] = mapped_column(Integer, default=0)
    model_objects: Mapped[int] = mapped_column(Integer, default=0)
    orphan_objects: Mapped[int] = mapped_column(Integer, default=0)
    duplicate_id_objects: Mapped[int] = mapped_column(Integer, default=0)
    score: Mapped[float | None] = mapped_column(Float)
    overall_status: Mapped[str] = mapped_column(String(30), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text)
    settings_snapshot: Mapped[Any | None] = mapped_column(JSON)


class TwinReadinessResult(Base):
    """Per-asset outcome of a saved readiness run (kept so a past assessment can be re-read exactly)."""
    __tablename__ = "twin_readiness_results"
    __table_args__ = (CheckConstraint(_in("status", config.READINESS_STATUSES), name="ck_twin_status"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("twin_readiness_runs.id"), nullable=False, index=True)
    asset_id: Mapped[int | None] = mapped_column(Integer)
    asset_tag: Mapped[str | None] = mapped_column(String(60), index=True)
    category: Mapped[str | None] = mapped_column(String(40))
    field: Mapped[str | None] = mapped_column(String(80))
    facility: Mapped[str | None] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(30), nullable=False)
    score: Mapped[float | None] = mapped_column(Float)
    model_object_id: Mapped[str | None] = mapped_column(String(40))
    blockers: Mapped[str | None] = mapped_column(Text)
    warnings: Mapped[str | None] = mapped_column(Text)


class ReconciliationReview(Base):
    """A user's decision on one reconciliation exception. Source data is never overwritten - the approved correction is only recorded."""
    __tablename__ = "reconciliation_reviews"
    __table_args__ = (CheckConstraint(_in("decision", config.RECON_DECISIONS), name="ck_review_decision"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    exception_key: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    comparison: Mapped[str] = mapped_column(String(80), nullable=False)
    exception_type: Mapped[str] = mapped_column(String(60), nullable=False)
    tag: Mapped[str | None] = mapped_column(String(60), index=True)
    attribute: Mapped[str | None] = mapped_column(String(60))
    left_value: Mapped[str | None] = mapped_column(Text)
    right_value: Mapped[str | None] = mapped_column(Text)
    decision: Mapped[str] = mapped_column(String(40), nullable=False)
    approved_value: Mapped[str | None] = mapped_column(Text)
    comment: Mapped[str | None] = mapped_column(Text)
    reviewed_by: Mapped[str] = mapped_column(String(80), nullable=False)
    reviewed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    issue_id: Mapped[int | None] = mapped_column(ForeignKey("data_quality_issues.id"))


class IssueHistory(Base):
    """Append-only audit trail; rows are never deleted when an issue is closed."""
    __tablename__ = "issue_history"
    id: Mapped[int] = mapped_column(primary_key=True)
    issue_id: Mapped[int] = mapped_column(ForeignKey("data_quality_issues.id"), nullable=False, index=True)
    changed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    changed_by: Mapped[str | None] = mapped_column(String(80))
    action: Mapped[str] = mapped_column(String(40), nullable=False)
    old_status: Mapped[str | None] = mapped_column(String(30))
    new_status: Mapped[str | None] = mapped_column(String(30))
    old_value: Mapped[str | None] = mapped_column(Text)
    new_value: Mapped[str | None] = mapped_column(Text)
    comment: Mapped[str | None] = mapped_column(Text)


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(60), unique=True, nullable=False)
    full_name: Mapped[str | None] = mapped_column(String(120))
    role: Mapped[str] = mapped_column(String(30), default="Viewer")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    password_hash: Mapped[str | None] = mapped_column(String(255))          # pbkdf2_sha256$iterations$salt$hash; empty = cannot log in
    failed_logins: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime)
    last_login: Mapped[datetime | None] = mapped_column(DateTime)


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id: Mapped[int] = mapped_column(primary_key=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    username: Mapped[str] = mapped_column(String(80), default="system")
    action: Mapped[str] = mapped_column(String(60), nullable=False)
    entity_type: Mapped[str | None] = mapped_column(String(60))
    entity_id: Mapped[str | None] = mapped_column(String(60))
    details: Mapped[Any | None] = mapped_column(JSON)


@event.listens_for(Session, "before_flush")
def _protect_issue_records(session, flush_context, instances):
    """Issues and their history are an audit trail: they can be closed or rejected, never deleted."""
    for obj in session.deleted:
        if isinstance(obj, (DataQualityIssue, IssueHistory)):
            raise ValueError("Issues and their history are never deleted - close or reject the issue instead.")


DOMAIN_TABLES = ["assets", "wells", "pipelines", "equipment", "valves", "instruments", "documents", "model_objects"]
