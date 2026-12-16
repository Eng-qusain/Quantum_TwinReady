import pandas as pd
import pytest

from services import scoring


def ev(rows):  # (dataset, id, category)
    return pd.DataFrame([{"dataset": d, "record_id": i, "rule_code": "X", "category": c} for d, i, c in rows])


def fd(rows):
    return pd.DataFrame([{"record_table": d, "record_id": i, "rule_code": "X", "category": c, "severity": s} for d, i, c, s in rows],
                        columns=["record_table", "record_id", "rule_code", "category", "severity"])


def cells(rows):
    return pd.DataFrame([{"dataset": "a", "record_id": i, "required": r, "filled": f} for i, r, f in rows], columns=["dataset", "record_id", "required", "filled"])


W = {"Completeness": 0.25, "Validity": 0.25, "Uniqueness": 0.2, "Consistency": 0.15, "Referential Integrity": 0.15}


def test_formulas_with_transparent_counts():
    e = ev([("a", i, "Validity") for i in range(1, 11)] + [("a", i, "Uniqueness") for i in range(1, 5)])
    f = fd([("a", 1, "Validity", "High"), ("a", 2, "Validity", "Low"), ("a", 3, "Uniqueness", "Critical")])
    r = scoring.compute_kpis(e, f, cells([(1, 10, 9), (2, 10, 10)]), W)
    k = {x.name: x for x in r.kpis}
    assert k["Completeness"].score == 95.0 and (k["Completeness"].numerator, k["Completeness"].denominator, k["Completeness"].failing) == (19, 20, 1)
    assert k["Validity"].score == 80.0 and k["Validity"].failing == 2 and k["Validity"].denominator == 10
    assert k["Uniqueness"].score == 75.0
    assert k["Consistency"].score is None and k["Referential Integrity"].score is None   # nothing evaluated -> not applicable, not 100%
    assert r.records_with_critical_or_high == 2 and r.records_with_any_finding == 3


def test_overall_is_weighted_mean_over_applicable_kpis_only():
    e = ev([("a", 1, "Validity"), ("a", 2, "Validity")])
    f = fd([("a", 1, "Validity", "Low")])
    r = scoring.compute_kpis(e, f, cells([(1, 2, 2)]), W)           # Completeness 100, Validity 50
    assert r.weights_used == pytest.approx({"Completeness": 0.5, "Validity": 0.5})
    assert r.overall == pytest.approx(75.0)
    r2 = scoring.compute_kpis(e, f, cells([(1, 2, 2)]), {**W, "Completeness": 0.0, "Validity": 1.0})
    assert r2.overall == pytest.approx(50.0)


def test_problems_are_not_averaged_away():
    # one record is wrong in 1 of 100: score looks great, but the failing count is still reported
    e = ev([("a", i, "Uniqueness") for i in range(100)])
    f = fd([("a", 0, "Uniqueness", "High")])
    k = scoring.compute_kpis(e, f, cells([]), W).kpis[2]
    assert k.score == 99.0 and k.failing == 1


def test_empty_input_gives_no_score():
    r = scoring.compute_kpis(ev([]), fd([]), cells([]), W)
    assert r.overall is None and all(k.score is None for k in r.kpis)


def test_weight_validation():
    with pytest.raises(ValueError):
        scoring.validate_weights({**W, "Validity": -1})
    with pytest.raises(ValueError):
        scoring.validate_weights({k: 0 for k in W})
    assert scoring.status_band(96) == "Good" and scoring.status_band(None) == "Not assessed" and scoring.status_band(50) == "Poor"
