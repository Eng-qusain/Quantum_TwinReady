# Validation rules and KPIs

All rules are **demonstration conventions** for a fictional operating company; they are not approved Waha Oil Company tagging or engineering standards.
Rules, severities, the TAG pattern, prefixes and mandatory fields are stored in the database (`validation_rules`, `app_settings`) and edited under
*Configuration*. Every change is validated and written to the audit log. Rules never modify data; they only report.

## How a rule works
Each rule returns (a) the records it **checked** (the denominator) and (b) the records that **failed**. KPIs are built from these two sets, so a
disabled rule simply drops out and a KPI with nothing to check shows *n/a*, never 100 %.

## TAG normalization
`canonical_tag()` trims, upper-cases, turns `_ . / space` into `-` and inserts a missing hyphen (`p103` -> `P-103`). Duplicate detection and reference
matching compare normalized keys (no spaces, hyphens or case). The TAG stored in the database is never rewritten.

## Rule catalogue
| Code | Name | KPI category | Default severity | What it checks | Implemented |
|---|---|---|---|---|---|
| TAG-001 | Missing TAG | Completeness | Critical | Record has no TAG. | yes |
| TAG-002 | Duplicate TAG | Uniqueness | High | TAG occurs more than once (after normalization). Domain registers are compared with each other; the asset register is compared within itself. | yes |
| TAG-003 | Invalid characters | Validity | Medium | TAG contains characters outside A-Z, a-z, 0-9 and '-'. | yes |
| TAG-004 | Leading/trailing spaces | Validity | Low | TAG has leading or trailing whitespace. | yes |
| TAG-005 | Incorrect naming pattern | Validity | Medium | Canonical form of the TAG does not match the configured pattern. | yes |
| TAG-006 | Unexpected TAG prefix | Validity | Medium | Prefix is not in the configured prefix list. | yes |
| TAG-007 | Inconsistent naming convention | Consistency | Low | TAG is written differently from its canonical form (case, separator, missing hyphen). | yes |
| TAG-008 | Missing functional class | Completeness | Medium | Equipment/instrument/valve/document type is blank. | yes |
| TAG-009 | Missing description | Completeness | Medium | Name/description is blank. | yes |
| TAG-010 | Invalid equipment type | Validity | Medium | Type is not in the configured list. | yes |
| TAG-011 | Invalid field/facility assignment | Validity | High | Field/facility/area is missing or inconsistent with the hierarchy. | yes |
| TAG-012 | Broken equipment relationship | Referential Integrity | High | Referenced equipment/line TAG does not exist. | yes |
| TAG-013 | TAG prefix does not match type | Consistency | Medium | TAG prefix implies a different equipment/valve/instrument type than recorded. | yes |
| ATT-001 | Missing unit | Completeness | Medium | Value present but engineering unit is blank. | yes |
| ATT-002 | Invalid pressure/temperature value | Validity | High | Non-positive design pressure/rating, negative pressure, or operating value above design value. | yes |
| ATT-003 | Invalid instrument range | Validity | Medium | Range minimum is not below range maximum. | yes |
| ATT-004 | Missing mandatory attribute | Completeness | Medium | Other configured mandatory fields are blank. | yes |
| ATT-005 | Invalid or inconsistent unit | Validity | Medium | Unit is not recognised or does not suit the measurement service. | yes |
| REF-001 | Unknown P&ID reference | Referential Integrity | High | P&ID reference not found in the document register (or is not a P&ID). | yes |
| REF-002 | Missing datasheet link | Completeness | Medium | Datasheet reference is blank. | yes |
| REF-003 | Unknown datasheet reference | Referential Integrity | Medium | Datasheet reference not found in the document register. | yes |
| REF-004 | Unknown 3D model reference | Referential Integrity | Medium | 3D model reference not found in the model object register. | yes |
| CON-001 | Reference differs in naming | Consistency | Low | Reference resolves to a TAG only after normalization (written differently in the two records). | yes |
| CON-002 | Associated record in a different field | Consistency | Medium | Associated equipment/line belongs to a different field. | yes |
| TWN-001 | Asset without model object | Referential Integrity | Medium | Asset in scope (default Equipment, Valve, Instrument) has no 3D model object carrying its TAG. Only evaluated once a model object register exists. | yes |
| TWN-002 | Model object without asset | Referential Integrity | High | Model object TAG not found in the asset register. | yes |
| TWN-003 | Duplicate model identifier | Uniqueness | High | Model object ID is used by more than one object. | yes |

Scope notes
* TAG-002: the five domain registers (wells, pipelines, equipment, valves, instruments) are compared with each other; the asset register is compared within itself.
* TAG-011 requires field + facility + area for the six registers, field for documents and model objects, and checks facility/area belong to the stated parent.
* ATT-004 lists blank mandatory fields not already reported by a more specific rule (TAG, name, type, datasheet, unit), so a blank cell is not reported twice.
  The corrosion allowance is mandatory only for carbon-steel lines (different pipe materials do not share corrosion behaviour).
* TAG-012 treats a reference as resolved if it matches after normalization; CON-001 then reports that the two records spell the TAG differently.

## KPI formulas
| KPI | Formula | Level |
|---|---|---|
| Completeness | populated mandatory cells / required mandatory cells x 100 | cell |
| Validity | (records checked - records failing any validity rule) / records checked x 100 | record |
| Uniqueness | (records checked for duplicates - records in a duplicate) / records checked x 100 | record |
| Consistency | (records checked - records failing any consistency rule) / records checked x 100 | record |
| Referential Integrity | (records with references - records with a broken/unknown reference) / records with references x 100 | record |

Overall score = weighted mean of the KPIs that could be evaluated (weights re-normalised over them). Default weights: Completeness 25 %, Validity 25 %,
Uniqueness 20 %, Consistency 15 %, Referential Integrity 15 %. The failing-record counts are always shown next to every percentage.

## Filters
Register, field, facility, area, discipline, record type, import batch and load-date range. Filters scope the *inputs* of every KPI (checked and failing
records, mandatory cells), not just the displayed table.

## Detection guarantee
`data/sample/defect_manifest.csv` lists every deliberately injected defect with the rule expected to catch it. `tests/test_quality.py` fails if any is missed.

* TWN-001 scope is the `categories` parameter of the rule (edit on Configuration > Digital Twin readiness). Digital Twin readiness statuses and the `RDY-xxx` checks are documented in `digital_twin_readiness.md`.
