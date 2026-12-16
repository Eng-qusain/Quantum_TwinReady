"""Central configuration for Quantum TwinReady.

All names, TAG formats, units and validation defaults live here (or in the
database ``validation_rules`` table) so they stay configurable.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
APP_NAME = "Quantum TwinReady"
APP_VERSION = "0.7.1 (final, audited)"
COMPANY_NAME = "Demo Libyan Oil Operations"

def load_dotenv(path: Path) -> list[str]:
    """Read simple KEY=VALUE lines from a .env file into the environment. Variables that are already set win (so a real environment overrides the file).
    Blank lines, # comments and malformed lines are ignored; surrounding quotes are removed. Returns the names that were set."""
    done: list[str] = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return done
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        key, val = key.strip(), val.strip()
        if val[:1] in "\"'" and val[-1:] == val[:1] and len(val) >= 2:
            val = val[1:-1]
        if key.isidentifier() and key.startswith("TWINREADY_") and key not in os.environ:
            os.environ[key] = val
            done.append(key)
    return done


if not os.environ.get("TWINREADY_NO_DOTENV"):       # the test suite sets this so a developer's own .env can never change test results
    load_dotenv(BASE_DIR / ".env")                   # optional: copy .env.example to .env (only TWINREADY_* names are read)

def _env_int(name: str, default: int) -> int:
    """Integer environment setting. A malformed value falls back to the default here so the module can always be imported;
    ``services/env_check.py`` reports the problem clearly at application start-up."""
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


DATA_DIR = Path(os.environ.get("TWINREADY_DATA_DIR", BASE_DIR / "data"))
SAMPLE_DIR = DATA_DIR / "sample"
IMPORT_DIR = DATA_DIR / "imports"
EXPORT_DIR = DATA_DIR / "exports"
BACKUP_DIR = DATA_DIR / "backups"
BACKUP_KEEP = _env_int("TWINREADY_BACKUP_KEEP", 20)     # backups kept per database; older ones are removed

DATABASE_URL = os.environ.get("TWINREADY_DATABASE_URL", f"sqlite:///{DATA_DIR / 'twinready.db'}")
MAX_UPLOAD_MB = _env_int("TWINREADY_MAX_UPLOAD_MB", 25)
LOG_LEVEL = os.environ.get("TWINREADY_LOG_LEVEL", "INFO")

DISCLAIMER = (
    "Independent portfolio / demonstration project. All records are FICTIONAL sample data. "
    "Not an official Waha Oil Company application; no confidential Waha data is used. "
    "TAG formats shown are demonstration examples, not approved Waha tagging conventions."
)

# ---- Controlled vocabularies (configurable) -------------------------------------------------
ISSUE_STATUSES = ["Open", "Under Review", "Assigned", "In Progress", "Pending Verification", "Closed", "Rejected"]
SEVERITIES = ["Critical", "High", "Medium", "Low", "Info"]
PRIORITIES = ["P1", "P2", "P3", "P4"]
READINESS_STATUSES = ["Ready", "Ready with Warnings", "Not Ready", "Not Reviewed"]
KPI_NAMES = ["Completeness", "Validity", "Uniqueness", "Consistency", "Referential Integrity"]
DEFAULT_KPI_WEIGHTS = {"Completeness": 0.25, "Validity": 0.25, "Uniqueness": 0.20,
                       "Consistency": 0.15, "Referential Integrity": 0.15}

EQUIPMENT_TYPES = ["Pump", "Compressor", "Separator", "Heat Exchanger", "Tank", "Motor",
                   "Generator", "Filter", "Pressure Vessel"]
VALVE_TYPES = ["Gate", "Globe", "Ball", "Butterfly", "Check", "Control", "Pressure-reducing", "Safety / Relief"]
INSTRUMENT_TYPES = ["Pressure Transmitter", "Temperature Transmitter", "Flow Transmitter", "Level Transmitter",
                    "Pressure Indicator", "Temperature Indicator", "Control Valve", "Switch"]
DOCUMENT_TYPES = ["P&ID", "Equipment Datasheet", "Line List", "Instrument Index", "Equipment List",
                  "General Arrangement Drawing", "Isometric Drawing", "Vendor Document",
                  "Engineering Specification", "3D Model Reference"]
PIPE_MATERIALS = ["Carbon Steel", "Stainless Steel", "Composite", "RTP", "Other / Unknown"]

# Demonstration TAG prefixes only - NOT approved Waha conventions.
DEFAULT_TAG_PREFIXES = {
    "P": "Pump", "K": "Compressor", "SEP": "Separator", "E": "Heat Exchanger", "TK": "Tank",
    "M": "Motor", "G": "Generator", "F": "Filter", "VS": "Pressure Vessel",
    "V": "Valve", "CV": "Control Valve", "PRV": "Pressure-reducing Valve", "PSV": "Safety / Relief Valve",
    "PT": "Pressure Transmitter", "TT": "Temperature Transmitter", "FT": "Flow Transmitter",
    "LT": "Level Transmitter", "PI": "Pressure Indicator", "TI": "Temperature Indicator",
    "FCV": "Control Valve (instrument)", "PSH": "Pressure Switch High",
    "WH": "Wellhead", "L": "Line / Flowline",
}
DEFAULT_TAG_PATTERN = r"^[A-Z]{1,4}-\d{3,4}[A-Z]?$"


def ensure_dirs() -> None:
    for d in (DATA_DIR, SAMPLE_DIR, IMPORT_DIR, EXPORT_DIR, BACKUP_DIR):
        d.mkdir(parents=True, exist_ok=True)


def setup_logging() -> None:
    logging.basicConfig(level=getattr(logging, LOG_LEVEL.upper(), logging.INFO),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")


# ---- Phase 3: validation defaults (all editable in the Configuration page; stored in validation_rules.params) ----------
ASSET_CATEGORIES = ["Well", "Pipeline", "Equipment", "Valve", "Instrument"]
WELL_TYPES = ["Oil Producer", "Gas Producer", "Water Injector", "Gas Injector", "Observation"]
OBJECT_TYPES = ["Equipment", "Valve", "Instrument", "Line", "Structure"]
TYPE_LISTS = {"assets": ASSET_CATEGORIES, "wells": WELL_TYPES, "equipment": EQUIPMENT_TYPES, "valves": VALVE_TYPES,
              "instruments": INSTRUMENT_TYPES, "documents": DOCUMENT_TYPES, "model_objects": OBJECT_TYPES}
# TAG prefix -> allowed record types (demonstration conventions only)
PREFIX_TYPE_MAP = {
    "equipment": {"P": ["Pump"], "K": ["Compressor"], "SEP": ["Separator"], "E": ["Heat Exchanger"], "TK": ["Tank"], "M": ["Motor"],
                  "G": ["Generator"], "F": ["Filter"], "VS": ["Pressure Vessel"]},
    "valves": {"V": ["Gate", "Globe", "Ball", "Butterfly", "Check"], "CV": ["Control"], "PRV": ["Pressure-reducing"], "PSV": ["Safety / Relief"]},
    "instruments": {"PT": ["Pressure Transmitter"], "TT": ["Temperature Transmitter"], "FT": ["Flow Transmitter"], "LT": ["Level Transmitter"],
                    "PI": ["Pressure Indicator"], "TI": ["Temperature Indicator"], "FCV": ["Control Valve"], "PSH": ["Switch"]},
}
MANDATORY_FIELDS = {
    "assets": ["asset_tag", "asset_name", "category", "system", "status"],
    "wells": ["well_tag", "well_name", "well_type", "well_status", "service", "completion_reference"],
    "pipelines": ["line_tag", "from_equipment", "to_equipment", "fluid_service", "nominal_diameter_in", "pipe_material", "design_pressure",
                  "operating_pressure", "pressure_unit", "design_temperature", "operating_temperature", "temperature_unit", "pid_reference",
                  "line_list_reference"],
    "equipment": ["equipment_tag", "equipment_name", "equipment_type", "manufacturer", "design_pressure", "operating_pressure", "pressure_unit",
                  "design_temperature", "temperature_unit", "equipment_status", "datasheet_reference", "pid_reference"],
    "valves": ["valve_tag", "valve_type", "nominal_diameter_in", "pressure_class", "pressure_rating", "pressure_unit", "material", "service",
               "associated_line_tag", "pid_reference", "datasheet_reference", "operating_status"],
    "instruments": ["instrument_tag", "instrument_type", "measurement_service", "unit", "range_min", "range_max", "associated_equipment_tag",
                    "pid_reference", "datasheet_reference", "instrument_status"],
    "documents": ["document_id", "document_number", "document_title", "document_type", "revision", "document_status", "discipline", "issue_date"],
    "model_objects": ["model_object_id", "equipment_tag", "object_name", "object_type", "model_discipline", "associated_document", "model_status",
                      "last_validation_date"],
}
# Fields that are only mandatory when a condition holds (pipe materials do not share corrosion behaviour)
CONDITIONAL_MANDATORY = {"pipelines": {"corrosion_allowance_mm": {"pipe_material": ["Carbon Steel"]}}}


# ---- Phase 4: reconciliation and issue management (defaults; demonstration conventions) -------------------------------------
MODELED_CATEGORIES = ["Equipment", "Valve", "Instrument"]          # asset categories expected to have a 3D model object
EXTRACT_SOURCES = ["Equipment Datasheet", "Line List", "P&ID Tag List"]
RECON_TOLERANCE_PCT = 0.5                                           # numeric values closer than this (after unit conversion) are not a conflict
RECON_SEVERITY = {
    "Missing record": "High", "Unmatched TAG": "High", "Duplicate TAG (ambiguous match)": "High", "TAG spelling differs": "Low",
    "Conflicting description": "Medium", "Missing value": "Medium", "Different equipment type": "Medium", "Conflicting pressure rating": "High",
    "Conflicting temperature rating": "High", "Conflicting unit": "High", "Conflicting attribute": "Medium", "Conflicting location": "Medium",
    "Conflicting status": "Low", "Missing document reference": "Medium", "Incorrect document reference": "Medium", "Incorrect revision reference": "Medium",
    "Missing 3D object reference": "Medium", "Conflicting 3D reference": "Medium",
}
RECON_DECISIONS = ["Register value is correct", "Source document value is correct", "Custom correction", "Not a discrepancy (waived)", "Deferred"]
PRIORITY_BY_SEVERITY = {"Critical": "P1", "High": "P2", "Medium": "P3", "Low": "P4", "Info": "P4"}
SLA_DAYS = {"P1": 7, "P2": 14, "P3": 30, "P4": 60}                  # default target correction time per priority
CLOSED_STATUSES = ["Closed", "Rejected"]
ISSUE_TRANSITIONS = {
    "Open": ["Under Review", "Assigned", "Rejected"],
    "Under Review": ["Open", "Assigned", "Rejected"],
    "Assigned": ["In Progress", "Under Review", "Rejected"],
    "In Progress": ["Pending Verification", "Assigned"],
    "Pending Verification": ["Closed", "In Progress"],
    "Closed": ["Open"],            # re-open (history is kept)
    "Rejected": ["Open"],
}


# ---- Phase 5: Digital Twin data readiness (defaults; demonstration conventions, all editable on the Configuration page) ------
# This measures DATA readiness only: whether the asset register and the simulated 3D model object register agree.
# It is not 3D visualization and not live operational integration.
MODEL_STATUSES = ["Validated", "Under Review", "Draft"]            # recognised model object statuses
CATEGORY_OBJECT_TYPE = {"Equipment": "Equipment", "Valve": "Valve", "Instrument": "Instrument", "Pipeline": "Line", "Well": "Equipment"}
TWIN_STALE_DAYS = 180                                               # a model validation older than this many days is a warning
TWIN_POINTS = {"Ready": 100.0, "Ready with Warnings": 75.0, "Not Reviewed": 0.0, "Not Ready": 0.0}   # points per asset for the readiness score
TWIN_THRESHOLDS = {"max_not_ready_pct": 5.0, "max_not_reviewed_pct": 10.0, "min_ready_pct": 90.0}   # overall status rules
TWIN_SEVERITY = {"Blocker": "High", "Warning": "Medium", "Review": "Low"}                            # issue severity per finding level


# ---- Phase 7: access control (optional; off by default so the local demo needs no login) --------------------------------------------------
def auth_enabled() -> bool:
    """True when TWINREADY_AUTH is 1/true/on/yes. Read at call time so it can be switched without re-importing."""
    return os.environ.get("TWINREADY_AUTH", "").strip().lower() in ("1", "true", "on", "yes")


ROLES = ["Administrator", "Data Steward", "Reviewer", "Viewer"]
PERMISSIONS = {                      # permission -> roles that hold it (Administrator holds every permission)
    "view": ["Administrator", "Data Steward", "Reviewer", "Viewer"],             # dashboard, registers, validation, readiness (read)
    "report": ["Administrator", "Data Steward", "Reviewer", "Viewer"],           # build and download reports
    "import": ["Administrator", "Data Steward"],                                 # load files into registers
    "save_run": ["Administrator", "Data Steward"],                               # save validation runs, readiness assessments, snapshots
    "reconcile": ["Administrator", "Reviewer"],                                  # record reconciliation decisions
    "issues_manage": ["Administrator", "Data Steward"],                          # raise, edit, assign and work issues
    "issues_verify": ["Administrator", "Reviewer"],                              # verify, close or reject issues
    "configure": ["Administrator"],                                              # rules, weights, readiness settings, database tools
    "admin_users": ["Administrator"],                                            # manage users and roles
}
MIN_PASSWORD_LEN = 10
MAX_FAILED_LOGINS = 5
LOCKOUT_MINUTES = 10
PBKDF2_ITERATIONS = _env_int("TWINREADY_PBKDF2_ITERATIONS", 600000)
