"""Trend calculations for the Trends page (F1.2). Pure pandas, no Streamlit.

Rules (spec F1.2):
- Rolling average: trailing 7 days, needs at least 4 values.
- Baseline band: mean +/- 1 sd over the 90 days before the window starts, or the
  earliest 90 days of data when there is not enough history before the window.
  Needs at least 14 values.
- Change: last 7-day average vs the 7 days before it, both with at least 4 values.
  Coloured only when |change| >= the metric's meaningful_change.
"""

from __future__ import annotations

import datetime as dt
import math
import sqlite3
from dataclasses import dataclass, field

import pandas as pd

from mybalance.registry import Metric, Registry
from mybalance.store import get_daily, get_day_context

RANGES = {"1W": 7, "1M": 30, "3M": 90, "1Y": 365}
DEFAULT_RANGE = "3M"
ROLL_DAYS = 7
ROLL_MIN = 4
BASELINE_DAYS = 90
BASELINE_MIN = 14
SPARSE_LOGGING = 0.8  # a daily metric logged on fewer days than this is "sparsely logged"
GROUP_ORDER = ["recovery", "activity", "vitals", "labs", "nutrition", "work_context"]
GROUP_LABELS = {
    "recovery": "Recovery",
    "activity": "Activity",
    "vitals": "Vitals",
    "labs": "Labs",
    "nutrition": "Nutrition",
    "work_context": "Work context",
}


@dataclass
class Change:
    current: float
    previous: float
    delta: float
    status: str  # better | worse | neutral

    @property
    def arrow(self) -> str:
        if self.status == "neutral" and self.delta == 0:
            return "–"
        return "▲" if self.delta > 0 else "▼"


@dataclass
class MetricTrend:
    metric: Metric
    days: pd.DatetimeIndex
    values: pd.Series  # one entry per day in the window, NaN where missing
    rolling: pd.Series  # same index
    band: tuple[float, float] | None
    headline: float | None  # 7-day average (or latest reading for sparse metrics)
    headline_date: dt.date | None
    change: Change | None
    coverage: float  # share of days in the window with a value
    history_days: int  # days with a value, all time
    notes: list[str] = field(default_factory=list)

    @property
    def has_data(self) -> bool:
        return bool(self.values.notna().any())

    @property
    def sparse_logged(self) -> bool:
        return self.metric.kind == "daily" and self.has_data and self.coverage < SPARSE_LOGGING

    @property
    def short_history(self) -> bool:
        return self.history_days < BASELINE_MIN


def window(end: dt.date, days: int) -> tuple[dt.date, dt.date]:
    return end - dt.timedelta(days=days - 1), end


def daily_series(series: pd.Series, start: dt.date, end: dt.date) -> pd.Series:
    """Reindex to one entry per calendar day (NaN where missing)."""
    idx = pd.date_range(pd.Timestamp(start), pd.Timestamp(end), freq="D", name="date")
    return series.reindex(idx)


def rolling_average(series: pd.Series) -> pd.Series:
    """Trailing 7-day mean of a series with one entry per calendar day (NaN where
    missing). NaN unless at least 4 of the 7 days have a value."""
    return series.rolling(ROLL_DAYS, min_periods=ROLL_MIN).mean()


def baseline(series: pd.Series, window_start: dt.date) -> tuple[float, float] | None:
    """(mean - sd, mean + sd) over the 90 days before window_start, or the earliest
    90 days of data if there are not enough values before the window."""
    s = series.dropna()
    if len(s) < BASELINE_MIN:
        return None
    ws = pd.Timestamp(window_start)
    before = s[(s.index < ws) & (s.index >= ws - pd.Timedelta(days=BASELINE_DAYS))]
    if len(before) < BASELINE_MIN:
        first = s.index.min()
        before = s[s.index < first + pd.Timedelta(days=BASELINE_DAYS)]
    if len(before) < BASELINE_MIN:
        return None
    mean, sd = float(before.mean()), float(before.std(ddof=1))
    return mean - sd, mean + sd


def change(series: pd.Series, end: dt.date, metric: Metric) -> Change | None:
    s = series.dropna()
    e = pd.Timestamp(end)
    cur = s[(s.index > e - pd.Timedelta(days=7)) & (s.index <= e)]
    prev = s[(s.index > e - pd.Timedelta(days=14)) & (s.index <= e - pd.Timedelta(days=7))]
    if len(cur) < ROLL_MIN or len(prev) < ROLL_MIN:
        return None
    c, p = float(cur.mean()), float(prev.mean())
    return Change(c, p, c - p, change_status(metric, c - p))


def change_status(metric: Metric, delta: float) -> str:
    if metric.good_direction == "neutral" or abs(delta) < metric.meaningful_change:
        return "neutral"
    up_is_good = metric.good_direction == "higher"
    return "better" if (delta > 0) == up_is_good else "worse"


def build(metric: Metric, series: pd.Series, start: dt.date, end: dt.date) -> MetricTrend:
    """All numbers one metric card needs, for the window [start, end]."""
    series = series.dropna()
    values = daily_series(series, start, end)
    days = pd.DatetimeIndex(values.index)
    history = series[series.index <= pd.Timestamp(end)]
    rolling = rolling_average(daily_series(history, start - dt.timedelta(days=ROLL_DAYS - 1), end))
    rolling = rolling.reindex(days)
    coverage = float(values.notna().mean()) if len(values) else 0.0
    headline: float | None = None
    headline_date: dt.date | None = None
    chg: Change | None = None
    band = None
    in_win = values.dropna()
    if metric.kind == "sparse":
        if not in_win.empty:
            headline = float(in_win.iloc[-1])
            headline_date = in_win.index[-1].date()
    else:
        last7 = history[history.index > pd.Timestamp(end) - pd.Timedelta(days=7)]
        if not last7.empty:
            headline = float(last7.mean())
        elif not in_win.empty:
            headline = float(in_win.iloc[-7:].mean())
        chg = change(history, end, metric)
        if metric.kind == "daily":
            band = baseline(history, start)
    return MetricTrend(
        metric=metric,
        days=days,
        values=values,
        rolling=rolling,
        band=band,
        headline=headline,
        headline_date=headline_date,
        change=chg,
        coverage=coverage,
        history_days=int(history.notna().sum()),
    )


@dataclass
class TrendData:
    start: dt.date
    end: dt.date
    trends: list[MetricTrend]
    locations: pd.Series  # location per day in window ('' where unknown)
    context: pd.DataFrame  # meeting_hours, first_start, last_end per day in window

    def groups(self) -> list[tuple[str, list[MetricTrend]]]:
        out = []
        for g in GROUP_ORDER:
            ts = [t for t in self.trends if t.metric.group == g]
            if ts:
                out.append((GROUP_LABELS[g], ts))
        return out


def data_end(conn: sqlite3.Connection) -> dt.date | None:
    row = conn.execute("SELECT MAX(date) FROM observation").fetchone()
    return dt.date.fromisoformat(row[0]) if row and row[0] else None


def load(conn: sqlite3.Connection, registry: Registry, range_key: str) -> TrendData | None:
    """Everything the Trends page draws. None when no data is loaded.

    Metrics that never had data are left out; metrics with data outside the window
    still get a card (shown as "No data in this period")."""
    end = data_end(conn)
    if end is None:
        return None
    start, end = window(end, RANGES.get(range_key, RANGES[DEFAULT_RANGE]))
    wide = get_daily(conn, registry, start=None, end=end)
    trends = []
    for m in registry.list():
        if m.id not in wide.columns or wide[m.id].dropna().empty:
            continue
        trends.append(build(m, wide[m.id], start, end))
    days = pd.date_range(pd.Timestamp(start), pd.Timestamp(end), freq="D", name="date")
    loc = get_day_context(conn, start, end)
    if loc.empty:
        locations = pd.Series("", index=days)
    else:
        locations = loc["location"].reindex(days).fillna("")
    ctx_cols = [c for c in ("meeting_hours", "first_start", "last_end") if c in wide.columns]
    context = wide[ctx_cols].reindex(days)
    return TrendData(start, end, trends, locations, context)


def location_runs(locations: pd.Series) -> list[tuple[pd.Timestamp, pd.Timestamp, str]]:
    """Consecutive days at the same location: (first day, last day, location)."""
    runs: list[tuple[pd.Timestamp, pd.Timestamp, str]] = []
    for day, loc in locations.items():
        ts = pd.Timestamp(day)  # type: ignore[arg-type]
        if runs and runs[-1][2] == loc and runs[-1][1] + pd.Timedelta(days=1) == ts:
            runs[-1] = (runs[-1][0], ts, loc)
        else:
            runs.append((ts, ts, loc))
    return [r for r in runs if r[2]]


def fmt_time(minutes: float) -> str:
    """Minutes after midnight (may pass 24:00) to '9:40 PM'."""
    total = int(round(minutes)) % (24 * 60)
    h, m = divmod(total, 60)
    suffix = "AM" if h < 12 else "PM"
    return f"{(h % 12) or 12}:{m:02d} {suffix}"


def fmt_value(metric: Metric, value: float | None) -> str:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return "–"
    if metric.value_type == "time":
        return fmt_time(value)
    return f"{value:,.{metric.decimals}f}"


def fmt_delta(metric: Metric, delta: float) -> str:
    if metric.value_type == "time":
        mins = int(round(abs(delta)))
        return f"{mins // 60} h {mins % 60:02d} min" if mins >= 60 else f"{mins} min"
    return f"{abs(delta):,.{max(metric.decimals, 1 if abs(delta) < 1 else 0)}f}"
