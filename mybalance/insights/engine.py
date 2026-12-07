"""Insight engine v1.

Six insight types (day of week, schedule, location, location change, trend, lab
direction). Every candidate must pass the reporting rules: size >= the metric's
meaningful_change, >= min_samples per group, significant after Benjamini-Hochberg
across the whole run, and overlap control between schedule and location insights.
"""

from __future__ import annotations

import datetime as dt
import math
import sqlite3
import warnings
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd
from scipy import stats

from mybalance.insights.settings import EngineSettings, load_settings
from mybalance.registry import Metric, Registry
from mybalance.store import get_context, get_daily

WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
TRAVEL = "travel"


@dataclass
class Insight:
    id: str
    type: str  # day_of_week | schedule | location | location_change | trend | lab_direction
    metric_id: str
    condition: dict[str, Any]
    comparison: str
    mean_in: float
    mean_out: float
    difference: float  # in metric units; for consistency insights, the sd ratio
    unit: str
    direction: str  # better | worse | neutral
    n_in: int
    n_out: int
    p_value: float | None  # Benjamini-Hochberg adjusted
    effect_size: float  # Cohen's d (consistency: log sd ratio)
    rank_score: float = 0.0
    related_insight_ids: list[str] = field(default_factory=list)
    evidence_dates: list[str] = field(default_factory=list)
    measure: str = "mean"  # mean | consistency
    p_raw: float | None = None
    passes_size: bool = False

    def as_dict(self) -> dict[str, Any]:
        d = self.__dict__.copy()
        d.pop("p_raw")
        d.pop("passes_size")
        return d


# ---------------------------------------------------------------- data prep


def prepare(daily: pd.DataFrame, context: pd.DataFrame, s: EngineSettings) -> pd.DataFrame:
    """One row per calendar date: metric values plus context flags."""
    idx = daily.index.union(context.index)
    if len(idx) == 0:
        return pd.DataFrame()
    full = pd.date_range(idx.min(), idx.max(), freq="D", name="date")
    f = daily.reindex(full)
    ctx = context.reindex(full)
    f["location"] = ctx.get("location", pd.Series(index=full, dtype=object)).fillna("unknown")
    f["weekday"] = full.dayofweek
    hours = ctx.get("meeting_hours", pd.Series(index=full, dtype=float)).fillna(0.0)
    f["meeting_hours"] = hours
    last_end = ctx.get("last_end", pd.Series(index=full, dtype=float))
    first = ctx.get("first_start", pd.Series(index=full, dtype=float))
    f["travel"] = f["location"] == TRAVEL
    f["b_light"] = hours < s.light_hours
    f["b_medium"] = (hours >= s.light_hours) & (hours <= s.heavy_hours)
    f["b_heavy"] = hours > s.heavy_hours
    f["b_late"] = last_end.fillna(0) > s.late_finish_min
    f["b_early"] = first.fillna(1440) < s.early_start_min
    # location changes: a travel day, or a new location without a travel day
    since = np.full(len(f), 10_000)
    stint = np.zeros(len(f), int)
    prev_loc, count, sid = None, 10_000, 0
    for i, loc in enumerate(f["location"]):
        if loc == TRAVEL:
            count, sid, prev_loc = 0, sid + 1, TRAVEL
            since[i], stint[i] = 0, sid
            continue
        if prev_loc not in (None, TRAVEL, loc):
            count, sid = 0, sid + 1
            count = 1  # first day in a new place without a travel day counts as day 1
        elif prev_loc == TRAVEL:
            count = 1
        else:
            count += 1
        since[i], stint[i], prev_loc = count, sid, loc
    f["days_since_move"] = since
    f["stint"] = stint
    f["jetlag"] = (since >= 1) & (since <= s.jetlag_days) & ~f["travel"]
    return f


def _analysable(reg: Registry) -> list[Metric]:
    return [m for m in reg.list() if m.kind != "context" and m.group != "labs"]


# ---------------------------------------------------------------- statistics


def _welch(a: np.ndarray, b: np.ndarray) -> tuple[float, float]:
    if len(a) < 2 or len(b) < 2:
        return float(a.mean() - b.mean()) if len(a) and len(b) else 0.0, 1.0
    if a.std() == 0 and b.std() == 0:
        return float(a.mean() - b.mean()), 0.0 if a.mean() != b.mean() else 1.0
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        t = stats.ttest_ind(a, b, equal_var=False)
    return float(a.mean() - b.mean()), float(t.pvalue)


def _stratified(groups: list[tuple[np.ndarray, np.ndarray]]) -> tuple[float, float]:
    """Inverse-variance weighted difference across strata (e.g. locations), so a
    schedule effect is measured within each place. Returns (estimate, p)."""
    usable = [(a, b) for a, b in groups if len(a) >= 2 and len(b) >= 2]
    if not usable:
        return 0.0, 1.0
    if len(usable) == 1:
        return _welch(*usable[0])
    num = den = 0.0
    for a, b in usable:
        var = max(float(a.var(ddof=1) / len(a) + b.var(ddof=1) / len(b)), 1e-12)
        num += (a.mean() - b.mean()) / var
        den += 1 / var
    est, se = num / den, math.sqrt(1 / den)
    p = float(2 * stats.norm.sf(abs(est / se)))
    return float(est), p


def _cohen_d(a: np.ndarray, b: np.ndarray) -> float:
    if len(a) < 2 or len(b) < 2:
        return 0.0
    sp = math.sqrt(((len(a) - 1) * a.var(ddof=1) + (len(b) - 1) * b.var(ddof=1))
                   / (len(a) + len(b) - 2))  # fmt: skip
    return float((a.mean() - b.mean()) / sp) if sp else 0.0


def benjamini_hochberg(p: list[float]) -> list[float]:
    n = len(p)
    if n == 0:
        return []
    order = np.argsort(p)
    ranked = np.array(p)[order] * n / (np.arange(n) + 1)
    adj = np.minimum.accumulate(ranked[::-1])[::-1]
    out = np.empty(n)
    out[order] = np.minimum(adj, 1.0)
    return out.tolist()


def _direction(m: Metric, diff: float) -> str:
    if m.good_direction == "neutral" or diff == 0:
        return "neutral"
    return "better" if (diff > 0) == (m.good_direction == "higher") else "worse"


def _dates(index: pd.Index) -> list[str]:
    return [d.strftime("%Y-%m-%d") for d in index]


# ---------------------------------------------------------------- candidate builders


def _mean_insight(
    m: Metric, typ: str, cond: dict, comparison: str, ins: pd.Series, outs: pd.Series,
    strata: pd.Series | None = None, evidence: pd.Index | None = None,
) -> Insight:  # fmt: skip
    ins, outs = ins.dropna(), outs.dropna()
    a, b = ins.to_numpy(float), outs.to_numpy(float)
    if strata is not None:
        groups = [
            (ins[strata.reindex(ins.index) == k].to_numpy(float),
             outs[strata.reindex(outs.index) == k].to_numpy(float))
            for k in sorted(set(strata.dropna()))
        ]  # fmt: skip
        diff, p = _stratified(groups)
    else:
        diff, p = _welch(a, b)
    cid = f"{typ}:{m.id}:" + ",".join(f"{k}={v}" for k, v in cond.items())
    return Insight(
        id=cid, type=typ, metric_id=m.id, condition=cond, comparison=comparison,
        mean_in=float(a.mean()) if len(a) else math.nan,
        mean_out=float(b.mean()) if len(b) else math.nan,
        difference=diff, unit=m.unit, direction=_direction(m, diff), n_in=len(a), n_out=len(b),
        p_value=None, p_raw=p, effect_size=_cohen_d(a, b),
        evidence_dates=_dates(evidence if evidence is not None else ins.index),
        passes_size=abs(diff) >= m.meaningful_change,
    )  # fmt: skip


def day_of_week(f: pd.DataFrame, m: Metric, s: EngineSettings) -> list[Insight]:
    base = f[~f["travel"] & ~f["jetlag"]]
    out = []
    scopes = [("all", base)] + [
        (loc, base[base["location"] == loc]) for loc in sorted(base["location"].unique())
    ]
    for scope, df in scopes:
        y = df[m.id]
        for k in range(7):
            sel = df["weekday"] == k
            out.append(_mean_insight(
                m, "day_of_week", {"weekday": WEEKDAYS[k], "scope": scope},
                f"other days ({scope})", y[sel], y[~sel],
                strata=df["location"] if scope == "all" else None,
            ))  # fmt: skip
    return out


SCHEDULE_BUCKETS = (("light", "b_light"), ("medium", "b_medium"), ("heavy", "b_heavy"),
                    ("late_finish", "b_late"), ("early_start", "b_early"))  # fmt: skip


def schedule(f: pd.DataFrame, m: Metric, s: EngineSettings) -> list[Insight]:
    lag = m.lag_days or 0
    y = f[m.id].shift(-lag)  # outcome on date d+lag aligned to workday d
    out_loc = f["location"].shift(-lag)
    out_ok = (~f["travel"].shift(-lag, fill_value=True).astype(bool)
              & ~f["jetlag"].shift(-lag, fill_value=True).astype(bool) & ~f["travel"])  # fmt: skip
    df = f[out_ok]
    out = []
    for name, col in SCHEDULE_BUCKETS:
        sel = df[col]
        ins, outs = y[df.index][sel], y[df.index][~sel]
        evidence = ins.dropna().index + pd.Timedelta(days=lag)
        c = _mean_insight(
            m, "schedule", {"bucket": name, "lag_days": lag}, "other days",
            ins, outs, evidence=evidence,
        )  # fmt: skip
        within = {
            loc: (ins[out_loc[ins.index] == loc].dropna().to_numpy(float),
                  outs[out_loc[outs.index] == loc].dropna().to_numpy(float))
            for loc in sorted(set(out_loc[ins.dropna().index].dropna()))
        }  # fmt: skip
        c._within = {k: _welch(a, b) for k, (a, b) in within.items()}  # type: ignore[attr-defined]
        # Significance: bucket vs rest (spec). Size: adjusted for where you were, when
        # enough days in each place allow it, so a location difference isn't counted.
        usable = [(a, b) for a, b in within.values()
                  if len(a) >= s.min_samples and len(b) >= s.min_samples]  # fmt: skip
        if usable and sum(len(a) for a, _ in usable) >= 0.5 * c.n_in:
            adj, _ = _stratified(usable)
            c.condition["unadjusted_difference"] = round(c.difference, 3)
            c.difference, c.direction = adj, _direction(m, adj)
            c.passes_size = abs(adj) >= m.meaningful_change
        out.append(c)
    return out


def location(f: pd.DataFrame, m: Metric, s: EngineSettings) -> list[Insight]:
    df = f[~f["travel"] & ~f["jetlag"] & (f["location"] != "unknown")]
    locs = sorted(df["location"].unique())
    if len(locs) < 2:
        return []
    out = []
    y = df[m.id]
    for loc in locs:
        sel = df["location"] == loc
        out.append(_mean_insight(m, "location", {"location": loc}, "other locations",
                                 y[sel], y[~sel]))  # fmt: skip
        if m.group == "activity" and m.kind == "daily":
            out.append(_consistency(m, df, loc, s))
    return out


def _consistency(m: Metric, df: pd.DataFrame, loc: str, s: EngineSettings) -> Insight:
    """How variable a metric is in one location vs the others, measured on each
    day's deviation from its own location's mean (Brown-Forsythe test)."""
    y = df[m.id].dropna()
    dev = y - y.groupby(df.loc[y.index, "location"]).transform("mean")
    sel = df.loc[y.index, "location"] == loc
    a, b = dev[sel].to_numpy(float), dev[~sel].to_numpy(float)
    if len(a) >= 2 and len(b) >= 2 and (a.std() or b.std()):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            p = float(stats.levene(a, b, center="median").pvalue)
        ratio = float(a.std(ddof=1) / b.std(ddof=1)) if b.std() else math.inf
    else:
        p, ratio = 1.0, 1.0
    return Insight(
        id=f"location:{m.id}:location={loc},measure=consistency", type="location",
        metric_id=m.id, condition={"location": loc, "measure": "consistency"},
        comparison="other locations", mean_in=float(y[sel].mean()), mean_out=float(y[~sel].mean()),
        difference=ratio, unit="x sd", direction="worse" if ratio > 1 else "better",
        n_in=len(a), n_out=len(b), p_value=None, p_raw=p,
        effect_size=float(math.log(ratio)) if ratio > 0 else 0.0,
        evidence_dates=_dates(y[sel].index), measure="consistency",
        passes_size=ratio >= s.consistency_ratio or ratio <= 1 / s.consistency_ratio,
    )  # fmt: skip


def location_change(f: pd.DataFrame, m: Metric, s: EngineSettings) -> list[Insight]:
    df = f[~f["travel"] & (f["location"] != "unknown")]
    sel = df["jetlag"]
    later = df["days_since_move"] > s.jetlag_days
    # only stints that started with a move (not the first stint of the data)
    moved = df["stint"] > 0
    y = df[m.id]
    return [_mean_insight(
        m, "location_change", {"days_after_move": f"1-{s.jetlag_days}"},
        f"day {s.jetlag_days + 1}+ of the same stay",
        y[sel & moved], y[later & moved], strata=df["location"],
    )]  # fmt: skip


def trend(f: pd.DataFrame, m: Metric, s: EngineSettings) -> list[Insight]:
    df = f[~f["travel"] & ~f["jetlag"]]
    y = df[m.id].dropna()
    if y.empty:
        return []
    # remove each location's typical level so a stay abroad isn't read as a trend
    loc = df.loc[y.index, "location"]
    adj = y - y.groupby(loc).transform("mean") + y.mean()
    end = f.index.max()
    recent = adj[adj.index > end - pd.Timedelta(days=s.trend_recent_days)]
    base_end = end - pd.Timedelta(days=s.trend_recent_days)
    baseline = adj[(adj.index <= base_end)
                   & (adj.index > base_end - pd.Timedelta(days=s.trend_baseline_days))]  # fmt: skip
    ins = _mean_insight(m, "trend", {"window": f"last {s.trend_recent_days} days"},
                        f"previous {s.trend_baseline_days} days", recent, baseline)  # fmt: skip
    if len(recent) >= 3 and len(baseline) >= 3:
        span = s.trend_recent_days + s.trend_baseline_days
        start, slope, change = _hinge_fit(y, loc, end, span)
        ins.difference, ins.direction = change, _direction(m, change)
        ins.condition["change_started"] = start.strftime("%Y-%m-%d")
        ins.condition["slope_per_week"] = round(slope * 7, 3)
        ins.passes_size = abs(change) >= m.meaningful_change
    return [ins]


def _hinge_fit(
    y: pd.Series, loc: pd.Series, end: pd.Timestamp, span: int
) -> tuple[pd.Timestamp, float, float]:
    """Fit each location's level plus a straight-line change that starts on an
    unknown day within the last `span` days and runs to `end`. Picks the start that
    fits best; returns (start, slope per day, change by end)."""
    t = (y.index - end).days.to_numpy(float)  # days before end (<= 0)
    v = y.to_numpy(float)
    dummies = pd.get_dummies(loc).to_numpy(float)
    best = (float("inf"), 0.0, 0.0, 0.0)
    for tau in range(max(int(t.min()), -span) + 14, -6):
        x = np.maximum(0.0, t - tau)
        X = np.column_stack([dummies, x])
        coef, *_ = np.linalg.lstsq(X, v, rcond=None)
        sse = float(((X @ coef - v) ** 2).sum())
        if sse < best[0]:
            best = (sse, float(tau), float(coef[-1]), float(coef[-1] * -tau))
    _, best_tau, slope, change = best
    return end + pd.Timedelta(days=best_tau), slope, change


def lab_direction(daily: pd.DataFrame, m: Metric) -> Insight | None:
    if m.id not in daily:
        return None
    y = daily[m.id].dropna()
    if len(y) < 3:
        return None
    last3 = y.iloc[-3:]
    steps = np.diff(last3.to_numpy(float))
    if not ((steps > 0).all() or (steps < 0).all()):
        return None
    diff = float(last3.iloc[-1] - last3.iloc[0])
    if abs(diff) < m.meaningful_change:
        return None
    ref = m.reference_range
    latest = float(last3.iloc[-1])
    status = None
    if ref:
        outside = (ref.min is not None and latest < ref.min) or (
            ref.max is not None and latest > ref.max
        )
        status = "outside reference range" if outside else "within reference range"
    return Insight(
        id=f"lab_direction:{m.id}", type="lab_direction", metric_id=m.id,
        condition={"readings": [[d.strftime("%Y-%m-%d"), float(v)] for d, v in last3.items()],
                   "reference_range": [ref.min, ref.max] if ref else None,
                   "reference_status": status, "label": "reference, not diagnosis"},
        comparison="first of the last 3 readings", mean_in=latest, mean_out=float(last3.iloc[0]),
        difference=diff, unit=m.unit, direction=_direction(m, diff), n_in=3, n_out=0,
        p_value=None, effect_size=0.0, evidence_dates=_dates(last3.index),
        rank_score=abs(diff) / m.meaningful_change, passes_size=True,
    )  # fmt: skip


# ---------------------------------------------------------------- run


@dataclass
class EngineResult:
    insights: list[Insight]
    candidates: list[Insight]
    n_tests: int


def _min_samples_ok(c: Insight, s: EngineSettings) -> bool:
    return c.n_in >= s.min_samples and c.n_out >= s.min_samples


def run_frame(
    daily: pd.DataFrame, context: pd.DataFrame, reg: Registry, s: EngineSettings | None = None
) -> EngineResult:
    s = s or EngineSettings()
    f = prepare(daily, context, s)
    if f.empty:
        return EngineResult([], [], 0)
    cands: list[Insight] = []
    for m in _analysable(reg):
        if m.id not in f or f[m.id].notna().sum() < 2 * s.min_samples:
            continue
        for builder in (day_of_week, schedule, location, location_change, trend):
            cands += builder(f, m, s)
    tested = [c for c in cands if c.p_raw is not None and _min_samples_ok(c, s)]
    raw = [1.0 if c.p_raw is None else c.p_raw for c in tested]  # p can be exactly 0.0
    for c, p in zip(tested, benjamini_hochberg(raw), strict=True):
        c.p_value = p
    reported = [
        c for c in tested if c.p_value is not None and c.p_value < s.alpha and c.passes_size
    ]
    for m in reg.list(group="labs"):
        lab = lab_direction(daily, m)
        if lab:
            reported.append(lab)
    reported = _dedupe_weekdays(reported)
    reported = _overlap_control(reported, s)
    _rank(reported, f, reg, s)
    reported.sort(key=lambda c: -c.rank_score)
    return EngineResult(reported, cands, len(tested))


def _dedupe_weekdays(ins: list[Insight]) -> list[Insight]:
    """If a weekday effect holds within a location, drop the same effect in the
    all-locations scope when it is no larger (it's the same finding)."""
    local = {(c.metric_id, c.condition["weekday"]): c for c in ins
             if c.type == "day_of_week" and c.condition["scope"] != "all"}  # fmt: skip
    out = []
    for c in ins:
        if c.type == "day_of_week" and c.condition["scope"] == "all":
            twin = local.get((c.metric_id, c.condition["weekday"]))
            if twin and abs(twin.difference) >= abs(c.difference):
                twin.related_insight_ids.append(c.id)
                continue
        out.append(c)
    return out


def _overlap_control(ins: list[Insight], s: EngineSettings) -> list[Insight]:
    """A schedule and a location insight on the same metric that explain mostly the
    same days: keep the larger, list the other as related."""
    drop: set[str] = set()
    sched = [c for c in ins if c.type == "schedule"]
    locs = [c for c in ins if c.type == "location" and c.measure == "mean"]
    for a in sched:
        for b in locs:
            if a.metric_id != b.metric_id or b.id in drop or a.id in drop:
                continue
            ea, eb = set(a.evidence_dates), set(b.evidence_dates)
            jac = len(ea & eb) / len(ea | eb) if ea | eb else 0
            if jac >= s.overlap_jaccard:
                # re-test the schedule effect within that location
                within = getattr(a, "_within", {}).get(b.condition["location"])
                if within is not None:
                    diff, p = within
                    a.condition["within_location"] = {
                        "location": b.condition["location"], "difference": round(diff, 3),
                        "p_value": round(p, 4),
                        "holds": bool(diff * a.difference > 0 and p < s.alpha),
                    }  # fmt: skip
                keep, other = (a, b) if abs(a.difference) >= abs(b.difference) else (b, a)
                keep.related_insight_ids.append(other.id)
                drop.add(other.id)
    return [c for c in ins if c.id not in drop]


def _rank(ins: list[Insight], f: pd.DataFrame, reg: Registry, s: EngineSettings) -> None:
    total = len(f)
    for c in ins:
        if c.type == "lab_direction":
            continue
        y = f[c.metric_id].dropna()
        if c.measure == "consistency":
            score = abs(math.log(c.difference)) * 2 if c.difference > 0 else 0.0
        else:
            sd = float(y.std()) or 1.0
            score = abs(c.difference) / sd
        if c.type in ("schedule", "location"):
            score *= s.schedule_boost
        coverage = min(1.0, len(y) / (0.5 * total)) if total else 0.0
        c.rank_score = round(score * coverage, 4)


def run(conn: sqlite3.Connection, reg: Registry, s: EngineSettings | None = None,
        start: dt.date | None = None, end: dt.date | None = None) -> EngineResult:  # fmt: skip
    s = s or load_settings(conn)
    metrics = [m.id for m in reg.list() if m.kind != "context"]
    daily = get_daily(conn, reg, metrics, start, end)
    context = get_context(conn, reg, start, end)
    return run_frame(daily, context, reg, s)
