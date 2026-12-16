# Data reconciliation and issue management

All data here is fictional demonstration data; severities, SLAs and workflow rules are demonstration conventions.

## 1. Reconciliation

Reconciliation compares a **register** with another **source** and reports every difference as an *exception*, with both values side by side.
It never changes a register. Reference data from documents (datasheets, line lists, P&ID tag lists) is held as **document extracts** (import target
*Document Extracts*), so it can be compared without being merged.

| Comparison | Left | Right |
|---|---|---|
| Equipment Register vs Equipment Datasheets | equipment | extracts, source *Equipment Datasheet* |
| Pipeline Register vs Line List | pipelines | extracts, source *Line List* |
| Equipment Register vs P&ID | equipment | extracts, source *P&ID Tag List*, class Equipment |
| Instrument Index vs P&ID | instruments | extracts, source *P&ID Tag List*, class Instrument |
| Asset Register vs 3D Model Objects | assets of category Equipment, Valve, Instrument | model objects |
| Asset Register vs Detailed Registers | assets | wells, pipelines, equipment, valves, instruments |

**Matching.** Records are matched on the normalized TAG (case, spaces, hyphens, underscores ignored). A TAG that occurs more than once on either side is reported once as
*Duplicate TAG (ambiguous match)* and its attributes are not compared. Whitespace-only differences are left to validation rule TAG-004.

**Numbers.** Values are compared after unit conversion with a tolerance of 0.5 %. Different units are a *Conflicting unit* exception (Low if the values are
equivalent after conversion, High if not); the numbers are then not reported a second time.

**Exception types and default severity:** Missing record (High); Unmatched TAG (High); Duplicate TAG (ambiguous match) (High); TAG spelling differs (Low); Conflicting description (Medium); Missing value (Medium); Different equipment type (Medium); Conflicting pressure rating (High); Conflicting temperature rating (High); Conflicting unit (High); Conflicting attribute (Medium); Conflicting location (Medium); Conflicting status (Low); Missing document reference (Medium); Incorrect document reference (Medium); Incorrect revision reference (Medium); Missing 3D object reference (Medium); Conflicting 3D reference (Medium).

**Exception key.** Each exception has a stable key built from comparison + type + TAG + attribute (not the values), so a review stays attached to the same discrepancy.
If the values change after a review, the status becomes *Re-review needed*.

**Review.** For each exception the reviewer records one of: Register value is correct, Source document value is correct, Custom correction, Not a discrepancy (waived,
comment required), Deferred. The decision, approved value, comment, reviewer and time are stored in `reconciliation_reviews` and audit-logged. The registers are not changed:
the approved correction is *recorded*, and is carried into an issue as its proposed correction.

**Report.** *Exception report* gives the side-by-side layout as Excel (frozen header, filters) or CSV.

## 2. Issues

An issue can be raised from a validation finding, a reconciliation exception, or manually. Issues raised from the same finding/exception are not duplicated while one is still open;
if the problem returns after closure a new issue is created and the old one stays in history.

**Defaults.** Priority follows severity (Critical P1, High P2, Medium P3, Low P4). Target date = date identified + SLA
(P1 7 days, P2 14 days, P3 30 days, P4 60 days).

**Workflow.**

| From | Allowed next |
|---|---|
| Open | Under Review, Assigned, Rejected |
| Under Review | Open, Assigned, Rejected |
| Assigned | In Progress, Under Review, Rejected |
| In Progress | Pending Verification, Assigned |
| Pending Verification | Closed, In Progress |
| Closed | Open |
| Rejected | Open |

Required at each step: *Assigned / In Progress* - responsible party; *Pending Verification* - proposed correction; *Closed* - approved correction, evidence and a verifier
(*reviewed by*) who is a different person from the responsible party; *Rejected* and *re-open* - a reason. A refused step changes nothing.

**Audit trail.** Every creation, field change, comment and status change writes an `issue_history` row (who, when, old -> new, comment). Issues and history are never
deleted: the application has no delete function and a database-session guard refuses any attempt. Closed or rejected issues are read-only until re-opened with a reason.

**Statistics.** Open, overdue (past target date and not closed/rejected), closed, rejected, closure rate = closed / (all - rejected), average days to close, and breakdowns by status,
severity, category and responsible party.

## 3. Typical flow
1. Import registers (Data Import), then their datasheets / line list / P&ID tag lists as *Document Extracts*.
2. Run *TAG Validation* and *Data Reconciliation*.
3. Review exceptions and record approved corrections; raise issues (single, filtered, or all shown).
4. In *Issue Management*: assign, work, send for verification, verify and close (or reject).
5. Re-run validation/reconciliation to confirm the problem is gone.
