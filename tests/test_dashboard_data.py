"""Phase 6: calculations behind the dashboard charts."""
import pandas as pd
import pytest

import config
from database.connection import session_scope
from modules import dashboard_data as dd
from modules import digital_twin as dt
from modules import issue_manager as im
from modules import quality_engine as qe
from services.settings_service import get_kpi_weights


def issues(rows):
    df = pd.DataFrame(rows, columns=["status", "severity", "category", "date_identified", "closure_date"])
    for c in ("date_identified", "closure_date"):
        df[c] = pd.to_datetime(df[c])
    return df.assign(priority="P2", responsible_party=None, target_date=pd.NaT)


def test_quality_by_matches_filtered_engine_and_keeps_serious_counts(seeded_engine):
    res = qe.run_engine(qe.load_frames(seeded_engine))
    w = config.DEFAULT_KPI_WEIGHTS
    for col, key in (("field", "fields"), ("discipline", "disciplines")):
        t = dd.quality_by(res, w, col)
        assert len(t) == res.records[col].nunique() and t["quality_score"].between(0, 100).all()
        for r in t.itertuples():
            sub = qe.apply_filters(res, qe.QualityFilters(**{key: [getattr(r, col)]}))
            k = qe.summarize(sub, w)
            assert r.quality_score == pytest.approx(round(k.overall, 2)) and r.records == len(sub.records) and r.with_critical_or_high == k.records_with_critical_or_high
    assert dd.quality_by(res, w, "field")["with_critical_or_high"].sum() > 0


def test_issues_by_splits_open_and_closed():
    df = issues([["Open", "High", "a", "2026-12-01", None], ["Closed", "High", "a", "2026-12-01", "2026-12-05"], ["Rejected", "Low", "b", "2026-12-01", None], ["Assigned", "Low", "b", "2026-12-02", None]])
    s = dd.issues_by(df, "severity")
    got = {(r.severity, r.group): r.issues for r in s.itertuples()}
    assert got == {("High", dd.OPEN_GROUP): 1, ("High", dd.CLOSED_GROUP): 1, ("Low", dd.OPEN_GROUP): 1, ("Low", dd.CLOSED_GROUP): 1}
    assert list(dict.fromkeys(s["severity"])) == ["High", "Low"]                     # severity order, not alphabetical
    assert dd.issues_by(df.iloc[0:0], "severity").empty


def test_distribution_keeps_blanks_visible():
    d = dd.distribution(pd.DataFrame({"equipment_type": ["Pump", "Pump", None, "Tank"]}), "equipment_type")
    assert dict(zip(d["equipment_type"], d["count"])) == {"Pump": 2, "Unspecified": 1, "Tank": 1}
    assert dd.distribution(pd.DataFrame(), "equipment_type").empty


def test_closure_series_arithmetic():
    df = issues([["Open", "High", "a", "2026-12-01", None],            # week ending 6 Dec
                 ["Closed", "High", "a", "2026-12-02", "2026-12-10"],  # opened wk1, closed wk2
                 ["Closed", "Low", "b", "2026-12-09", "2026-12-11"],   # opened wk2, closed wk2
                 ["Rejected", "Low", "b", "2026-12-09", None]])        # excluded everywhere
    s = dd.closure_series(df).set_index("period")
    assert list(s["opened"]) == [2, 1] and list(s["closed"]) == [0, 2]
    assert list(s["cum_opened"]) == [2, 3] and list(s["cum_closed"]) == [0, 2]
    assert list(s["closure_rate_pct"]) == [0.0, 66.7]
    assert dd.closure_series(df.iloc[0:0]).empty
    assert im.statistics(df.assign(overdue=False))["closure_rate"] == pytest.approx(100 * 2 / 3)        # same definition as the headline figure


def test_closure_series_fills_quiet_weeks():
    df = issues([["Closed", "High", "a", "2026-12-01", "2026-12-24"]])
    s = dd.closure_series(df)
    assert len(s) == 4 and s["closed"].sum() == 1 and s["cum_closed"].iloc[-1] == 1 and s["closure_rate_pct"].iloc[-1] == 100.0


def test_trends_come_only_from_saved_runs(seeded_engine):
    assert dd.quality_trend(seeded_engine).empty and dd.readiness_trend(seeded_engine).empty
    v = qe.run_validation(seeded_engine, "tester")
    dt.run_assessment(seeded_engine, "tester")
    t = dd.quality_trend(seeded_engine)
    assert len(t) == 1 and list(t.columns) == ["run", "when", "Overall", *config.KPI_NAMES] and t["Overall"].iloc[0] == pytest.approx(v["overall"])
    assert t[config.KPI_NAMES].iloc[0].between(0, 100).all()
    qe.run_validation(seeded_engine, "tester")
    assert len(dd.quality_trend(seeded_engine)) == 2 and len(dd.readiness_trend(seeded_engine)) == 1
