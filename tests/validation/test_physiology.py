"""The sample metrics move together the way they do in real people (see
docs/sample-data-physiology.md for the sources behind each number)."""

import datetime as dt
from functools import cache

import numpy as np
import pandas as pd
import pytest

from mybalance.generator import generate
from mybalance.generator.check import frame

END = dt.date(2026, 12, 6)


@cache
def df(scenario="persona", seed=42) -> pd.DataFrame:
    d = frame(generate(scenario, seed, 12, END))
    d.index = pd.to_datetime(d.index)
    return d


def sleep_hours(d: pd.DataFrame) -> pd.Series:
    return (d["wake_time"] + 24 * 60 - d["bedtime"]) / 60


@pytest.mark.parametrize("scenario", ["persona", "control"])
def test_sleep_times_match_sleep_score(scenario):
    d = df(scenario).dropna(subset=["sleep_score", "bedtime", "wake_time"])
    hours = sleep_hours(d)
    assert hours.between(3.5, 10.5).all()
    assert np.corrcoef(d["sleep_score"], hours)[0, 1] > 0.85
    # score 80 is about 7.5 h; each hour less is about 8 points
    slope = np.polyfit(hours, d["sleep_score"], 1)[0]
    assert 6 < slope < 10


@pytest.mark.parametrize("scenario", ["persona", "control"])
def test_worse_sleep_comes_with_higher_resting_hr(scenario):
    d = df(scenario).dropna(subset=["sleep_score", "resting_hr"])
    r = np.corrcoef(d["sleep_score"], d["resting_hr"])[0, 1]
    assert -0.6 < r < -0.2


def test_resting_hr_varies_like_real_wearable_data():
    d = df()
    sd = d.loc[~d["travel"] & (d["drift"] == 0), "resting_hr"].std()
    assert 2.0 <= sd <= 3.5  # Quer et al. 2020: average within-person sd ~3 bpm


def test_blood_pressure_is_coherent():
    d = df().dropna(subset=["bp_systolic", "bp_diastolic"])
    sys_, dia = d["bp_systolic"], d["bp_diastolic"]
    assert np.corrcoef(sys_, dia)[0, 1] > 0.5
    pulse = sys_ - dia
    assert pulse.between(25, 65).all()
    short = sleep_hours(d) < 6.5
    assert sys_[short].mean() > sys_[~short].mean() + 1.0


def test_fasting_glucose_tracks_hba1c():
    d = generate("persona", 42, 12, END)
    obs = pd.DataFrame(d.observations, columns=["date", "metric", "value"])
    a1c = obs[obs.metric == "hba1c"].set_index("date")["value"]
    fpg = obs[obs.metric == "fasting_glucose"].set_index("date")["value"]
    first, last = fpg[fpg.index <= a1c.index[1]], fpg[fpg.index >= a1c.index[-2]]
    assert last.mean() > first.mean()  # HbA1c rose 5.4 -> 5.8, so fasting glucose rose too
    assert fpg.between(80, 115).all()


def test_vo2_max_falls_when_resting_hr_rises():
    d = generate("persona", 42, 12, END)
    obs = pd.DataFrame(d.observations, columns=["date", "metric", "value"])
    vo2 = obs[obs.metric == "vo2_max"].set_index("date")["value"]
    rhr = obs[obs.metric == "resting_hr"].groupby("date")["value"].mean()
    rhr30 = pd.Series(rhr.values, index=pd.to_datetime(rhr.index)).rolling("30D").mean()
    both = pd.DataFrame(
        {"rhr30": rhr30.reindex(pd.to_datetime(vo2.index)).values, "vo2": vo2.values}
    ).dropna()
    assert np.corrcoef(both["rhr30"], both["vo2"])[0, 1] < -0.5


@pytest.mark.parametrize("scenario", ["persona", "control"])
def test_meals_fit_inside_the_waking_day(scenario):
    d = df(scenario)
    m = d.dropna(subset=["first_meal_time", "wake_time"])
    assert (m["first_meal_time"] >= m["wake_time"]).all()
    nxt_bed = d["bedtime"].shift(-1)
    m = d.dropna(subset=["last_meal_time"]).join(nxt_bed.rename("next_bed")).dropna()
    assert (m["last_meal_time"] < m["next_bed"]).all()
