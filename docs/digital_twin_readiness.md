# Digital Twin data readiness (Phase 5)

> Independent portfolio project, fictional data. **Data readiness only**: this does not render a 3D model and does not connect to any plant, historian or proprietary system.
> The 3D model object register is simulated sample data. All conventions below are demonstration defaults, not a Waha Oil Company standard.

## Question answered
Could the asset data be loaded into a Digital Twin environment without ambiguous, missing, duplicated or unreviewed model links?

## Matching
Assets of the configured scope (default **Equipment, Valve, Instrument**; other categories are counted as *out of scope*, not assessed) are matched to model objects on the **normalized TAG**
(upper case; spaces, hyphens and underscores ignored). Registers are never modified.

## Status of an asset (first rule that applies)
| Status | Rule |
|---|---|
| Not Ready | at least one enabled *Blocker* check fails |
| Not Reviewed | no blocker, but RDY-N01: model object is Draft or has no validation date |
| Ready with Warnings | reviewed, but at least one *Warning* check fails |
| Ready | every enabled check passes |

## Checks (levels B/W are editable; N01 is always a review gate)
| Code | Check | Default |
|---|---|---|
| RDY-B01 | No model object for asset (same finding as TWN-001) | Blocker |
| RDY-B02 | Ambiguous link: TAG duplicated in the asset register or carried by several objects | Blocker |
| RDY-B03 | Linked object's model object ID is used by more than one object (TWN-003) | Blocker |
| RDY-B04 | Incorrect TAG association: object type does not suit the asset category | Blocker |
| RDY-B05 | Incorrect TAG association: object field or facility differs from the asset | Blocker |
| RDY-B06 | Equipment register's 3D reference differs from the object carrying the TAG | Blocker |
| RDY-B07 | Asset has no TAG | Blocker |
| RDY-W01 | Model object has no associated document | Warning |
| RDY-W02 | Associated document is not in the document register | Warning |
| RDY-W03 | Associated document differs from the register's P&ID reference | Warning |
| RDY-W04 | TAG spelling differs (matches only after normalization) | Warning |
| RDY-W05 | Status not Validated and not Draft (for example Under Review) or unrecognised | Warning |
| RDY-W06 | Last validation older than the stale limit (default 180 days) | Warning |
| RDY-W07 | Model discipline differs from asset discipline | Warning |
| RDY-W08 | Model object exists but the equipment register has no 3D reference | Warning |
| RDY-N01 | Model object Draft or never validated | Review |
| RDY-M01 | Model object TAG not in the asset register (TWN-002) | Blocker (object side) |
| RDY-M02 | Model object ID used more than once (TWN-003) | Blocker (object side) |
| RDY-M03 | Model object has no TAG | Blocker (object side) |

When a link is ambiguous (B02) the attribute comparisons are skipped, because it is unknown which object is meant.

## Score and overall status
* **Score** = mean of points per assessed asset. Defaults: Ready 100, Ready with Warnings 75, Not Reviewed 0, Not Ready 0 (editable; must not increase as readiness worsens).
  The status counts, 3D coverage and number of assets with blockers are always shown beside it, so the average never hides Not Ready assets.
* **Overall status** (thresholds editable): Not Ready if Not Ready assets > 5 %; else Not Reviewed if Not Reviewed > 10 %; else Ready if Ready >= 90 % **and** no model object has a link problem;
  otherwise Ready with Warnings. With no model object register or no assessed assets the result is **Not Reviewed** with an explanation, never a score of 100.
* Every overall status carries a plain-language reason.

## Relationship to the quality KPIs
TWN-001 (asset without model object) is a validation rule and now feeds *Referential Integrity* when a model register exists; the readiness statuses and score are a separate assessment and are not part of the five KPIs.

## Persistence and issues
*Save readiness assessment* writes `twin_readiness_runs` and `twin_readiness_results` (with the settings used). *Create issues* raises one issue per finding (Blocker -> High, Warning -> Medium, Review -> Low), deduplicated while open.

## Limits
Readiness reads data only: it does not check geometry, coordinates, model file contents or live data. Approved corrections are recorded in issues, not applied to registers.
