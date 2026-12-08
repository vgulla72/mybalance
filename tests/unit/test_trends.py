"""F1.2 trend calculations, checked against plain reference calculations."""

import datetime as dt
import time

import numpy as np
import pandas as pd
import pytest

from mybalance import dataset, trends
from mybalance.db import connect, migrate, sync_registry
from mybalance.registry import load_registry
from mybalance.store import get_day_context

END = dt.date(2026, 6, 30)


@pytest.fixture(scope="module")
def reg():
    return load_registry()


@pytest.fixture(scope="module")
def persona(tmp_path_factory, reg):
    path = tmp_path_factory.mktemp("trends") / "t.sqlite"
    conn = connect(path)
    migrate(conn)
    sync_registry(conn, reg)
    dataset.load_sample(conn, reg, "persona", end=END)
    yield conn
    conn.close()


def series(values, start=dt.date(2026, 1, 1)):
    idx = pd.date_range(pd.Timestamp(start), periods=len(values), freq="D", name="date")
    return pd.Series(values, index=idx, dtype=float)


def test_rolling_average_matches_reference_and_needs_four_values():
    vals = [10, 12, np.nan, 14, 16, np.nan, np.nan, 20, np.nan, np.nan, np.nan, np.nan, 8, 9]
    s = series(vals)
    got = trends.rolling_average(s)
    for i in range(len(vals)):
        window = [v for v in vals[max(0, i - 6) : i + 1] if not np.isnan(v)]
        want = round(sum(window) / len(window), 1) if len(window) >= 4 else None
        if want is None:
            assert np.isnan(got.iloc[i]), i
        else:
            assert round(got.iloc[i], 1) == want, i


def test_baseline_uses_prior_90_days():
    rng = np.random.default_rng(1)
    vals = rng.normal(70, 5, 200)
    s = series(vals)
    start = s.index[150].date()
    lo, hi = trends.baseline(s, start)
    prior = vals[60:150]
    assert round(lo, 1) == round(prior.mean() - prior.std(ddof=1), 1)
    assert round(hi, 1) == round(prior.mean() + prior.std(ddof=1), 1)


def test_baseline_falls_back_to_earliest_90_days_and_needs_14_values():
    vals = list(range(30))
    s = series(vals)
    lo, hi = trends.baseline(s, s.index[5].date())  # only 5 days before the window
    arr = np.array(vals, dtype=float)
    assert round((lo + hi) / 2, 1) == round(arr.mean(), 1)
    assert trends.baseline(series(list(range(13))), dt.date(2026, 3, 1)) is None


def test_change_indicator_colours(reg):
    steps, rhr, carbs = reg.get("steps"), reg.get("resting_hr"), reg.get("carbs")
    s = series([8000] * 7 + [10000] * 7)
    end = s.index[-1].date()
    c = trends.change(s, end, steps)
    assert c.delta == 2000 and c.status == "better"
    c = trends.change(series([60] * 7 + [63] * 7), end, rhr)
    assert c.status == "worse"  # resting heart rate going up is worse
    c = trends.change(series([60] * 7 + [61] * 7), end, rhr)
    assert c.status == "neutral"  # below meaningful_change (2 bpm)
    c = trends.change(series([200] * 7 + [300] * 7), end, carbs)
    assert c.status == "neutral"  # neutral metric is never coloured
    assert trends.change(series([1, np.nan, np.nan, np.nan, np.nan, 6, 7] * 2), end, steps) is None


def test_every_metric_with_data_gets_a_card_in_its_group(persona, reg):
    data = trends.load(persona, reg, "3M")
    ids = {t.metric.id for t in data.trends}
    assert ids == set(reg.ids)  # persona has data for all 24 metrics
    groups = [g for g, _ in data.groups()]
    assert groups == ["Recovery", "Activity", "Vitals", "Labs", "Nutrition", "Work context"]
    for t in data.trends:
        assert trends.GROUP_LABELS[t.metric.group] in groups


def test_nutrition_is_sparsely_logged_with_coverage(persona, reg):
    data = trends.load(persona, reg, "1Y")
    cal = next(t for t in data.trends if t.metric.id == "calories")
    assert cal.sparse_logged
    assert 0.1 < cal.coverage < 0.6
    assert round(cal.coverage, 3) == round(cal.values.notna().mean(), 3)
    steps = next(t for t in data.trends if t.metric.id == "steps")
    assert not steps.sparse_logged


@pytest.mark.parametrize("key,days", list(trends.RANGES.items()))
def test_range_sets_window(persona, reg, key, days):
    data = trends.load(persona, reg, key)
    assert data.end == END
    assert (data.end - data.start).days + 1 == days
    for t in data.trends:
        assert len(t.days) == days


def test_location_bands_match_day_context(persona, reg):
    data = trends.load(persona, reg, "1Y")
    ctx = get_day_context(persona, data.start, data.end)["location"]
    for first, last, loc in trends.location_runs(data.locations):
        for day in pd.date_range(first, last, freq="D"):
            assert ctx.loc[day] == loc
    runs = trends.location_runs(data.locations)
    covered = sum((last - first).days + 1 for first, last, _ in runs)
    assert covered == ctx.reindex(data.locations.index).notna().sum()


def test_metric_without_data_in_range_still_listed(persona, reg):
    data = trends.load(persona, reg, "1W")
    hba1c = next(t for t in data.trends if t.metric.id == "hba1c")
    assert not hba1c.has_data  # labs are every few months


def test_short_history(reg, tmp_path):
    conn = connect(tmp_path / "s.sqlite")
    migrate(conn)
    sync_registry(conn, reg)
    rows = "date,metric_id,value\n" + "".join(
        f"2026-06-{d:02d},sleep_score,{70 + d}\n" for d in range(1, 11)
    )
    dataset.import_file(conn, reg, "s.csv", rows.encode(), today=END)
    data = trends.load(conn, reg, "3M")
    (t,) = data.trends
    assert t.short_history and t.history_days == 10 and t.band is None


def test_formatting(reg):
    assert trends.fmt_time(21 * 60 + 40) == "9:40 PM"
    assert trends.fmt_time(25 * 60 + 30) == "1:30 AM"
    assert trends.fmt_time(0) == "12:00 AM"
    assert trends.fmt_value(reg.get("steps"), 6180.4) == "6,180"
    assert trends.fmt_value(reg.get("hba1c"), 5.83) == "5.8"
    assert trends.fmt_delta(reg.get("bedtime"), -89) == "1 h 29 min"


def test_loads_a_year_quickly(persona, reg):
    t0 = time.perf_counter()
    trends.load(persona, reg, "1Y")
    assert time.perf_counter() - t0 < 2
