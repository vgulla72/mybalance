"""F2.1 insight types on small hand-built datasets with known answers."""

import datetime as dt

import numpy as np
import pandas as pd
import pytest

from mybalance.db import connect
from mybalance.insights import EngineSettings, load_settings, run_frame
from mybalance.insights.engine import benjamini_hochberg
from mybalance.insights.settings import save_setting
from mybalance.registry import load_registry

REG = load_registry()
START = pd.Timestamp("2026-01-05")  # a Monday


def frames(n=140, loc=None, seed=0, **metrics):
    idx = pd.date_range(START, periods=n, freq="D", name="date")
    rng = np.random.default_rng(seed)
    daily = pd.DataFrame(index=idx)
    for mid, fn in metrics.items():
        daily[mid] = [fn(i, d) for i, d in enumerate(idx)] + rng.normal(0, 1, n)
    ctx = pd.DataFrame(index=idx)
    ctx["location"] = [loc(i, d) if loc else "seattle" for i, d in enumerate(idx)]
    ctx["timezone"] = "America/Los_Angeles"
    ctx["meeting_hours"] = 3.0
    ctx["first_start"] = 9 * 60.0
    ctx["last_end"] = 17 * 60.0
    return daily, ctx


def find(res, typ, metric, **cond):
    return [c for c in res.insights if c.type == typ and c.metric_id == metric
            and all(c.condition.get(k) == v for k, v in cond.items())]  # fmt: skip


def test_day_of_week():
    daily, ctx = frames(sleep_score=lambda i, d: 70 + (10 if d.dayofweek == 5 else 0))
    res = run_frame(daily, ctx, REG)
    hit = find(res, "day_of_week", "sleep_score", weekday="Sat", scope="seattle")
    assert hit and hit[0].difference == pytest.approx(10, abs=1.5) and hit[0].direction == "better"
    assert not find(res, "day_of_week", "sleep_score", weekday="Tue")


def test_schedule_applies_lag_for_sleep():
    # Late Mondays; the effect lands on Tuesday's sleep (wake-up date).
    daily, ctx = frames(sleep_score=lambda i, d: 75 - (8 if d.dayofweek == 1 else 0))
    ctx.loc[ctx.index.dayofweek == 0, "last_end"] = 23 * 60
    res = run_frame(daily, ctx, REG)
    hit = find(res, "schedule", "sleep_score", bucket="late_finish")
    assert hit and hit[0].condition["lag_days"] == 1
    assert hit[0].difference == pytest.approx(-8, abs=1)
    assert all(pd.Timestamp(d).dayofweek == 1 for d in hit[0].evidence_dates)


def test_schedule_without_lag_for_steps():
    daily, ctx = frames(steps=lambda i, d: 9000 - (2500 if d.dayofweek == 2 else 0))
    ctx.loc[ctx.index.dayofweek == 2, "meeting_hours"] = 6
    hit = find(run_frame(daily, ctx, REG), "schedule", "steps", bucket="heavy")
    assert hit and hit[0].condition["lag_days"] == 0
    assert hit[0].difference == pytest.approx(-2500, abs=50)


def korea_weeks(i, d):
    return "korea" if (i // 14) % 3 == 1 else "seattle"


def test_location_mean_and_travel_excluded():
    def loc(i, d):
        return "travel" if i % 14 == 0 and i else korea_weeks(i, d)

    daily, ctx = frames(loc=loc, steps=lambda i, d: 6000 if korea_weeks(i, d) == "korea" else 10000)
    daily.loc[ctx["location"] == "travel", "steps"] = 50_000  # would distort if not excluded
    res = run_frame(daily, ctx, REG)
    hit = find(res, "location", "steps", location="korea")
    assert hit and hit[0].difference == pytest.approx(-4000, abs=60)
    assert not find(res, "location", "steps", location="travel")


def test_location_consistency():
    rng = np.random.default_rng(1)
    daily, ctx = frames(loc=korea_weeks, steps=lambda i, d: 9000)
    noisy = ctx["location"] == "korea"
    daily.loc[noisy, "steps"] += rng.normal(0, 3000, noisy.sum())
    daily.loc[~noisy, "steps"] += rng.normal(0, 800, (~noisy).sum())
    hit = find(run_frame(daily, ctx, REG), "location", "steps", location="korea",
               measure="consistency")  # fmt: skip
    assert hit and hit[0].difference > 2.5 and hit[0].direction == "worse"


def test_location_change_jet_lag():
    def loc(i, d):
        return "travel" if i % 20 == 0 and i else ("korea" if (i // 20) % 2 else "seattle")

    def sleep(i, d):
        return 78 - (10 if i % 20 in (1, 2, 3) and i > 20 else 0)

    daily, ctx = frames(n=200, loc=loc, sleep_score=sleep)
    hit = find(run_frame(daily, ctx, REG), "location_change", "sleep_score")
    assert hit and hit[0].difference == pytest.approx(-10, abs=1)


def test_trend_drift_up():
    n = 160
    daily, ctx = frames(n=n, resting_hr=lambda i, d: 60 + max(0, i - (n - 42)) * 4 / 41)
    hit = find(run_frame(daily, ctx, REG), "trend", "resting_hr")
    assert hit and hit[0].difference == pytest.approx(4, abs=0.8) and hit[0].direction == "worse"


def test_no_trend_on_flat_data():
    daily, ctx = frames(n=160, resting_hr=lambda i, d: 60)
    assert not find(run_frame(daily, ctx, REG), "trend", "resting_hr")


def test_lab_direction():
    daily, ctx = frames(steps=lambda i, d: 8000)
    daily["hba1c"] = np.nan
    for day, v in (("2026-01-10", 5.4), ("2026-03-10", 5.6), ("2026-05-10", 5.8)):
        daily.loc[day, "hba1c"] = v
    hit = find(run_frame(daily, ctx, REG), "lab_direction", "hba1c")
    assert hit and hit[0].difference == pytest.approx(0.4)
    assert hit[0].condition["reference_status"] == "outside reference range"
    assert hit[0].condition["label"] == "reference, not diagnosis"
    daily.loc["2026-03-10", "hba1c"] = 5.9  # not monotonic
    assert not find(run_frame(daily, ctx, REG), "lab_direction", "hba1c")


def test_nutrition_uses_logged_days_only():
    daily, ctx = frames(calories=lambda i, d: 2300 + (400 if d.dayofweek == 0 else 0))
    ctx.loc[ctx.index.dayofweek == 0, "last_end"] = 23 * 60
    logged = (np.arange(len(daily)) % 3 == 0) | (daily.index.dayofweek == 0)
    daily.loc[~logged, "calories"] = np.nan  # unlogged days: no value, never zero
    hit = find(run_frame(daily, ctx, REG), "schedule", "calories", bucket="late_finish")
    assert hit and hit[0].n_in + hit[0].n_out == int(logged.sum())
    assert hit[0].difference == pytest.approx(400, abs=60)


def test_min_samples_rule():
    daily, ctx = frames(n=140, sleep_score=lambda i, d: 75)
    ctx.loc[ctx.index[:5], "last_end"] = 23 * 60  # only 5 late days
    daily.loc[daily.index[1:6], "sleep_score"] -= 15
    assert not find(run_frame(daily, ctx, REG), "schedule", "sleep_score", bucket="late_finish")


def test_noise_only_gives_no_insights():
    daily, ctx = frames(n=200, seed=3, sleep_score=lambda i, d: 75, steps=lambda i, d: 8000)
    rng = np.random.default_rng(5)
    daily["sleep_score"] += rng.normal(0, 6, len(daily))
    daily["steps"] += rng.normal(0, 2000, len(daily))
    assert run_frame(daily, ctx, REG).insights == []


def test_benjamini_hochberg():
    adj = benjamini_hochberg([0.01, 0.04, 0.03, 0.2])
    assert adj == pytest.approx([0.04, 0.0533333, 0.0533333, 0.2], rel=1e-4)


def test_thresholds_come_from_settings():
    conn = connect(":memory:")
    assert load_settings(conn) == EngineSettings()
    save_setting(conn, "late_finish_min", 21 * 60)
    save_setting(conn, "min_samples", 10)
    s = load_settings(conn)
    assert s.late_finish_min == 1260 and s.min_samples == 10 and s.alpha == 0.05
    with pytest.raises(KeyError):
        save_setting(conn, "nope", 1)


def test_late_cutoff_setting_changes_buckets():
    daily, ctx = frames(sleep_score=lambda i, d: 75 - (8 if d.dayofweek == 1 else 0))
    ctx.loc[ctx.index.dayofweek == 0, "last_end"] = 21 * 60 + 30
    assert not find(run_frame(daily, ctx, REG), "schedule", "sleep_score", bucket="late_finish")
    s = EngineSettings(late_finish_min=21 * 60)
    assert find(run_frame(daily, ctx, REG, s), "schedule", "sleep_score", bucket="late_finish")


def test_empty_input():
    empty = pd.DataFrame(index=pd.DatetimeIndex([], name="date"))
    assert run_frame(empty, empty, REG).insights == []


def test_insight_fields_match_spec():
    daily, ctx = frames(sleep_score=lambda i, d: 70 + (10 if d.dayofweek == 5 else 0))
    d = run_frame(daily, ctx, REG).insights[0].as_dict()
    for key in ("id", "type", "metric_id", "condition", "comparison", "mean_in", "mean_out",
                "difference", "unit", "direction", "n_in", "n_out", "p_value", "effect_size",
                "rank_score", "related_insight_ids", "evidence_dates"):  # fmt: skip
        assert key in d
    assert dt.date.fromisoformat(d["evidence_dates"][0])
