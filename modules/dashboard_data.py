"""Calculations behind the dashboard charts (pure functions on frames, so they can be tested without Streamlit).

Every function returns a plain DataFrame (possibly empty - the page then explains why instead of drawing an empty chart).
Nothing here modifies data.
"""
from __future__ import annotations

import json
from datetime import datetime

import pandas as pd
from sqlalchemy import Engine

import config
from modules import quality_engine as qe

def to_local(ts: pd.Series) -> pd.Series:
    """Stored timestamps are naive UTC; issue dates and report weeks are local dates. Convert so the two are never compared directly."""
    t = pd.to_datetime(ts)
    if t.empty:
        return t
    return t.dt.tz_localize("UTC").dt.tz_convert(datetime.now().astimezone().tzinfo).dt.tz_localize(None)


OPEN_GROUP, CLOSED_GROUP = "Open", "Closed / rejected"


def quality_by(res: qe.EngineResult, weights: dict[str, float], by: str) -> pd.DataFrame:
    """Weighted overall quality score per value of ``by`` (field, facility, discipline, dataset, ...).
    Each row carries the record count and the number of records with a Critical/High finding, so a high score cannot hide serious problems."""
    key = {"field": "fields", "facility": "facilities", "area": "areas", "discipline": "disciplines", "dataset": "datasets", "record_type": "record_types"}[by]
    rows = []
    for v in sorted(res.records[by].dropna().unique()):
        sub = qe.apply_filters(res, qe.QualityFilters(**{key: [v]}))
        k = qe.summarize(sub, weights)
        if k.overall is not None:
            rows.append({by: v, "quality_score": round(k.overall, 2), "records": len(sub.records), "with_critical_or_high": k.records_with_critical_or_high,
                         "records_with_findings": k.records_with_any_finding})
    return pd.DataFrame(rows, columns=[by, "quality_score", "records", "with_critical_or_high", "records_with_findings"])


def issues_by(df: pd.DataFrame, col: str) -> pd.DataFrame:
    """Issue counts per ``col`` (severity, category, ...) split into open and closed/rejected."""
    if df.empty:
        return pd.DataFrame(columns=[col, "group", "issues"])
    g = df.assign(group=df["status"].map(lambda s: CLOSED_GROUP if s in config.CLOSED_STATUSES else OPEN_GROUP)).groupby([col, "group"]).size().reset_index(name="issues")
    if col == "severity":
        g[col] = pd.Categorical(g[col], [s for s in config.SEVERITIES if s in set(g[col])], ordered=True)
        g = g.sort_values(col)
    return g


def distribution(df: pd.DataFrame, col: str) -> pd.DataFrame:
    """Record counts per value of ``col`` (for example equipment by equipment_type); blanks are shown as 'Unspecified', not dropped."""
    if df.empty or col not in df:
        return pd.DataFrame(columns=[col, "count"])
    return df[col].fillna("Unspecified").value_counts().rename_axis(col).reset_index(name="count")


def quality_trend(engine: Engine) -> pd.DataFrame:
    """One row per saved validation run: overall score and each KPI (percent). Runs are the only source - nothing is invented or interpolated."""
    with engine.connect() as c:
        df = pd.read_sql("SELECT run_code, started_at, overall_score, kpis FROM validation_runs ORDER BY started_at, id", c)
    df["started_at"] = to_local(df["started_at"])
    rows = []
    for r in df.itertuples(index=False):
        k = r.kpis if isinstance(r.kpis, dict) else (json.loads(r.kpis) if isinstance(r.kpis, str) and r.kpis else {})
        row = {"run": r.run_code, "when": pd.to_datetime(r.started_at), "Overall": r.overall_score}
        row.update({name: (v or {}).get("score") for name, v in k.items()})
        rows.append(row)
    return pd.DataFrame(rows, columns=["run", "when", "Overall", *config.KPI_NAMES])


def readiness_trend(engine: Engine) -> pd.DataFrame:
    with engine.connect() as c:
        df = pd.read_sql("SELECT run_code, started_at, score, overall_status, in_scope, ready, ready_with_warnings, not_ready, not_reviewed FROM twin_readiness_runs ORDER BY started_at, id", c)
    df["started_at"] = to_local(df["started_at"])
    return df


def closure_series(issues: pd.DataFrame, freq: str = "W") -> pd.DataFrame:
    """Weekly issue flow and the cumulative correction closure rate.

    opened = issues identified in the period (rejected issues excluded, as in the headline closure rate);
    closed = issues that reached Closed in the period (by closure date);
    closure_rate_pct = cumulative closed / cumulative opened x 100 at the end of the period.
    """
    cols = ["period", "opened", "closed", "cum_opened", "cum_closed", "closure_rate_pct"]
    if issues.empty:
        return pd.DataFrame(columns=cols)
    valid = issues[issues["status"] != "Rejected"]
    opened = valid.dropna(subset=["date_identified"]).set_index("date_identified").resample(freq).size().rename("opened")
    cl = valid[valid["status"] == "Closed"].dropna(subset=["closure_date"])
    closed = cl.set_index("closure_date").resample(freq).size().rename("closed")
    df = pd.concat([opened, closed], axis=1).fillna(0).astype(int)
    if df.empty:
        return pd.DataFrame(columns=cols)
    df = df.reindex(pd.date_range(df.index.min(), df.index.max(), freq=df.index.freq or freq), fill_value=0)
    df["cum_opened"], df["cum_closed"] = df["opened"].cumsum(), df["closed"].cumsum()
    df["closure_rate_pct"] = (100 * df["cum_closed"] / df["cum_opened"].where(df["cum_opened"] > 0)).round(1)
    out = df.rename_axis("period").reset_index()
    return out[cols]
