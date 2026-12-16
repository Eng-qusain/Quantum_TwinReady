# User guide

## Registers
Browse via the sidebar: search, filter by field/facility/type, download filtered CSV, inspect a record. *Configuration* shows the hierarchy,
rules, reference lists, KPI weights and database tools (reset requires typing RESET; a SQLite backup is made first).

## Data Import
1. **Upload** a `.csv`, `.xlsx` or `.xls` file (drag and drop). Files are checked for type, size (default 25 MB), signature and safety; they are never executed.
   `.xls` needs the optional `xlrd` package.
2. **Preview** the first rows and the column profile (empty counts, detected types). CSV encoding and delimiter are detected automatically
   (UTF-8, then Windows-1256 Arabic, then others); you can override the encoding. Excel: choose the worksheet.
3. **Map columns.** The target dataset and mappings are suggested from the column names (e.g. `TAG_NO` -> `equipment_tag`, `EQUIP_NAME` -> `equipment_name`,
   `P_AND_ID` -> `pid_reference`). Adjust as needed. Unmapped columns are not lost: every original column is kept in the stored source record.
4. **Dry run.** Shows what will be imported, rejected and warned about. Nothing is written yet.
5. **Confirm and import.** One transaction: either everything is saved or nothing is. A copy of the original file is kept in `data/imports/`.
6. **Import history** lists every batch (including Failed ones) with the rejected-record report (Excel/CSV).

### Imports and the asset register
Each import goes into the register you choose (for example Mechanical Equipment). It does **not** add the items to the Asset Register, which is a separate master list
(import it separately; the Data Reconciliation page reports equipment that is missing from the asset register). Dashboard counts such as "Total assets"
therefore change only when you import into the Asset Register itself; the TAG Validation page counts every register.

### What is rejected vs. warned
* **Rejected** (kept in `source_records` with the reason, never silently dropped): empty rows, values that cannot be stored in their typed field
  (e.g. `12 bar` as a number, `31/02/2025` as a date, text longer than the column), exact duplicate rows.
* **Warned but imported** (so TAG validation can report them): missing TAG, duplicate TAGs in the file or database, TAG whitespace,
  unknown units, unknown field/facility/area, formula-like text (stored as inert text).
* Normalization: `N/A`, `null`, `-` etc. become empty; dates are read **day-first** and stored ISO; unit spellings are standardized (`BAR` -> `bar`).
  TAG text is never trimmed or case-changed on import.

## TAG Validation and data quality
* The page re-runs all enabled rules on the current data (read-only) every time you open it. **Save validation run** stores that run and its findings
  (`validation_runs`, `validation_results`) for the audit trail and for creating issues.
* **KPI cards**: Completeness, Validity, Uniqueness, Consistency, Referential Integrity and the weighted overall score. Hover for the formula and the counts.
  A KPI shows *n/a* when nothing could be checked. The caption under the cards shows how many records have findings, so a high percentage cannot hide problems.
* **Filters** (expander): register, field, facility, area, discipline, record type, import batch, load date. They scope every KPI and table.
* **Tabs**: all findings (search, filter, CSV/Excel download; each row has TAG, rule, severity, description, recommended correction and timestamp), summary by rule,
  missing/duplicate lists, mandatory-attribute completeness, and the formulas.
* **Configuration > Validation rules**: enable/disable rules and set severity, edit the TAG pattern (with a live test box), the prefix list and the mandatory
  fields per register. **Configuration > KPI weights**: set and save the weights. All changes are validated and audit-logged; results update immediately.
* Findings can be raised as managed issues (assignment, status and closure are on the Issue Management page).

## Data Reconciliation
* Pick the comparisons (all six by default). The page shows exception counts, a summary by type and comparison, and the exceptions with **register value and source value side by side**.
* **Review an exception**: select it, read what differs and the recommended action, then record a decision and (if needed) the approved correction. Nothing in the registers is changed.
* **Create issue** for one exception, or for all exceptions currently shown (with a confirmation).
* The **exception report** can be downloaded as Excel or CSV.
* To compare your own datasheets, line lists or P&ID tag lists, import them under *Data Import* with target *Document Extracts* (try `data/sample/legacy_datasheet_extracts.csv`
  after importing `legacy_equipment_export.csv`).

## Issue Management
* **Issue register**: filter, search, download. **Issue detail and workflow**: edit details, move the issue along the workflow (the page tells you what each step needs), add comments and
  read the complete history. **Create issues**: from validation findings (by severity/rule, with a count of what would be created) or manually. **Statistics**: open/overdue/closure rate and charts.
* Closing needs an approved correction, evidence and a verifier who is not the responsible party. Rejecting or re-opening needs a reason. Issues are never deleted.
* Set your name in the sidebar (*Working as*); it is recorded in the history.
* A database upgraded from an earlier phase contains no document extracts. Until you import some (or reset to the sample data), the datasheet / line-list / P&ID comparisons report every
  register record as missing; the page shows a warning in that case.

## Digital Twin Readiness
Measures **data** readiness only: do the asset register and the simulated 3D model object register agree? No 3D model is shown and nothing is connected to a plant or external system.
* Header tiles: overall readiness, score, assets assessed, 3D coverage, assets with blockers, count per status. The caption states *why* the overall status is what it is.
* **Filters** (field, facility, category, discipline) recompute every number for the selection.
* **Assets** tab: status per asset with the blockers and warnings in words; pick an asset to see each failed check and its recommended correction. Excel/CSV download.
* **Model objects** tab: link state of each object (Linked, Orphan, No TAG) and duplicate model object IDs.
* **Checks and issues** tab: every check with its failing-record count (checks that find nothing show 0), the findings, and bulk issue creation (confirmation required; duplicates skipped).
* **History and method** tab: *Save readiness assessment* stores the run and per-asset results; the decision rules are written out.
* **Configuration > Digital Twin readiness**: scope, check levels (Blocker / Warning), enable/disable, points per status, overall thresholds, stale-validation days. Changes are audited.
See `digital_twin_readiness.md` for the rules and formulas.

## Executive Dashboard
* Headline tiles (assets, TAGs, valid and duplicate TAGs, missing attributes, unmatched documents and 3D objects, open and closed issues, overall score, reconciliation, readiness).
* Charts: KPI scores; data quality by **field** and by **discipline** (hover shows how many records have Critical/High findings); findings by severity; managed issues by **severity** and by **category** (open vs closed);
  equipment by **equipment type**; assets by field and category; **quality trend** and readiness trend; **correction closure rate**.
* The trend charts use only saved runs: press *Save snapshot* (saves one validation run and one readiness assessment; registers are not changed). With no saved runs the page says so - nothing is simulated.
* Closure rate = closed / (all issues - rejected), accumulated week by week (weeks end on Sunday), shown with weekly opened and closed counts.

## Reports
1. Pick one of the eight reports, optionally open *Scope and filters* (field, facility, import batch, date range; *Week ending* for the weekly summary) and press **Build selected report**.
2. Review the preview (KPIs, applied rules, recommended actions, the first 50 rows of each detail section) and download **Excel** or **PDF**. **Build all eight reports (ZIP)** produces every report in both formats.
3. The scope line of each report states which filters were applied; filters that do not apply to a report (for example import batch for reconciliation) are named as not applicable.
4. Every generation is written to the audit log and listed under *Recently generated*. Reports never change data.
See `reports.md` for what each report contains.

## Signing in and roles (when access control is on)
With `TWINREADY_AUTH=1` the app shows a sign-in form first. Your role decides what you can do; actions you may not perform are disabled and pages you may not open say so.
| Role | Can do |
|---|---|
| Administrator | everything, including Configuration, users, database tools |
| Data Steward | import data, save validation runs / readiness assessments / snapshots, raise and work issues, build reports |
| Reviewer | record reconciliation decisions, verify, close or reject issues, build reports |
| Viewer | read everything, build and download reports |
The sidebar shows who you are, lets you change your password and sign out. Names such as "Run by", "Reviewed by" and "Working as" are filled from your login and cannot be typed, so the audit trail shows who really did each step.
Five wrong passwords lock an account for 10 minutes. Administrators manage users under **Configuration > Users and access**.

## Backups
**Configuration > Database > Back up now** writes a backup and lists recent ones. *Reset database* always backs up first and is refused if it cannot. Restore steps are in `deployment.md`.

## Known limits
Registers are read-only tables (changes come from imports and corrections made in the source system); approved corrections are recorded in reviews and issues but not applied to registers; reports are snapshots; PDF reports cut very long tables at a stated row limit (Excel holds every row);
access control is enforced in the user interface layer only. All rules and TAG conventions are demonstration examples.
