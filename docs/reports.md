# Reports (Phase 6)

> Independent portfolio project, fictional data. Reports read data only and never change a register. Rules and TAG conventions are demonstration examples, not an approved Waha standard.

## What every report contains
Title - generation date and time - dataset / import batch - scope and filters (and which of them the report applied) - applied validation rules and settings - summary KPIs with how to read them -
detailed exceptions with record identifiers (record table, record ID, TAG) - recommended actions (priority, records affected, action).

## Formats
* **Excel (XlsxWriter, Arial):** a *Summary* sheet (everything above except the detail) with a sheet index, then one sheet per detail section with an **auto-filter**, a **frozen header row**,
  number and date formats (integers `#,##0`, IDs `0`, scores `0.0`, dates `yyyy-mm-dd`) and **conditional formatting** (severity colours, status colours, data bars on scores, highlighted overdue and duplicate flags).
  Cells are written only as text or numbers - never as formulas - so text such as `=1+1` or `@cmd` from an import stays inert. Text over 32,000 characters is cut and marked `[truncated]`.
* **PDF (ReportLab, A4 landscape):** the same content. Long tables show the first N rows and say "Showing the first N of M rows in the Excel report; it holds all of them". Text is escaped, so `P&ID <b>` prints literally.
  Uses DejaVu Sans when installed (better character coverage), otherwise Helvetica; non-Latin text (for example Arabic) is preserved in Excel but may not render in the PDF.

## The eight reports
| Report | Key sheets | Scope filters applied |
|---|---|---|
| Engineering Asset Register | Summary by category, Asset register (with findings count and worst severity), Assets with findings, then Wells, Pipelines, Equipment, Valves, Instruments, Documents, Model objects (Excel) | field, facility, import batch, dates |
| TAG Validation Report | Rule summary (zeros shown), TAG findings, Duplicate TAGs; naming pattern and prefixes listed | field, facility, batch, dates |
| Data Quality Assessment | KPI summary (formula, passed, checked, failing, weight), quality by field / discipline / register, findings by rule, all findings | field, facility, batch, dates |
| Engineering Reconciliation Report | Summary, side-by-side Exceptions with review status, Review decisions | field, facility |
| Missing and Duplicate Data Report | Missing attributes, Missing or unmatched references, Duplicate TAGs, Duplicate model IDs | field, facility, batch, dates |
| Digital Twin Readiness Report | Readiness by field and category, Asset readiness, Findings, Model object link problems, Check summary; states it is data readiness only | field, facility |
| Data Issue Register | Issue register (all fields), Summary, Overdue issues, Issue history (Excel) | field, facility, date identified |
| Weekly Data Quality Summary | KPI snapshot, Top findings, Issues opened, Issues closed, Validation runs | field, facility, batch (quality), issue dates; *week ending* |

Recommended actions are generated from the data: one per failing rule or exception type, worst severity first, with the number of records affected (for example "P2, 36 records: ATT-004 ...").

## Weekly summary
The week is the seven days ending on the chosen date. "Change vs last saved run" compares the current score with the latest validation run saved **before** the week began and shows n/a when there is none.

## Dashboard
See the user guide: field and discipline quality, issue severity and category, equipment distribution, trend over saved runs (never simulated) and correction closure rate.

## Time and scope notes
* Timestamps are stored in UTC. A report's *Generated* line shows local time with its UTC offset; the weekly summary and the dashboard trend convert saved-run times to local time so a run saved just after local midnight falls in the right week.
  Finding timestamps in the report sheets are labelled `validated_at_utc`.
* An **import batch** limits every register to the records that batch loaded. The asset master list only contains records imported into it, so a batch scope that loaded only equipment shows the equipment but no assets.

## Size and speed
Tested on a database of about 36,000 records: loading the data takes about 6 seconds and building all eight reports in both formats about 30 seconds (the largest Excel file is about 6 MB). Reports are built in memory.

## Limits
Report values are a snapshot at generation time (Excel cells are values, not live formulas). Reports of a very large database are built in memory. Approved corrections are recorded in issues and reviews but are not applied to registers.
