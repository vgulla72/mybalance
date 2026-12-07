"""F0.3 acceptance tests for the sample data generator."""

import csv
import datetime as dt
import io
import json
import re
import time
from functools import cache
from zoneinfo import ZoneInfo

import pytest

from mybalance import contract
from mybalance.db import connect
from mybalance.generator import SCENARIOS, generate
from mybalance.generator.check import bucket_spread, frame, measure_effects
from mybalance.generator.core import EFFECTS
from mybalance.generator.outputs import write_all
from mybalance.registry import load_registry
from mybalance.store import get_daily

END = dt.date(2026, 12, 6)
KST = ZoneInfo("Asia/Seoul")


@cache
def ds(scenario="persona", seed=42):
    return generate(scenario, seed, 12, END)


@cache
def files(scenario="persona", seed=42, tmp=None):
    import tempfile
    from pathlib import Path

    out = Path(tempfile.mkdtemp()) / scenario
    write_all(ds(scenario, seed), out)
    return {p.name: p.read_bytes() for p in out.iterdir()}


# AC1 determinism
def test_same_seed_gives_identical_bytes(tmp_path):
    a = write_all(generate("persona", 42, 12, END), tmp_path / "a")
    b = write_all(generate("persona", 42, 12, END), tmp_path / "b")
    for pa, pb in zip(a, b, strict=True):
        assert pa.read_bytes() == pb.read_bytes(), pa.name


def test_different_seed_changes_values_not_patterns():
    assert ds("persona", 42).observations != ds("persona", 7).observations
    effects = measure_effects(ds("persona", 7))
    assert effects["P1"] == pytest.approx(EFFECTS["P1"], rel=0.1)
    assert effects["P2"] == pytest.approx(-4000, rel=0.1)


# AC2 import validation
@pytest.mark.parametrize("scenario", list(SCENARIOS))
def test_outputs_import_with_zero_rejections(scenario):
    reg = load_registry()
    f = files(scenario)
    res = contract.parse_csv(f["observations.csv"].decode(), reg)
    assert res.skipped == [] and res.rows_loaded > 3000
    loc = contract.parse_locations_csv(f["locations.csv"].decode())
    assert loc.skipped == [] and len(loc.days) == 365


def test_duplicate_readings_aggregate_on_import():
    reg = load_registry()
    d = ds()
    conn = connect(":memory:")
    contract.load(conn, contract.parse_csv(files()["observations.csv"].decode(), reg), "sample")
    counts: dict = {}
    for date, m, _ in d.observations:
        if m == "steps":
            counts[date] = counts.get(date, 0) + 1
    dup = [k for k, v in counts.items() if v > 1]
    assert dup, "expected some duplicate step readings"
    daily = get_daily(conn, reg, ["steps"])
    expected = frame(d)["steps"]
    for day in dup:
        assert daily.loc[day.isoformat(), "steps"] == expected[day]


# AC3 rotation
def test_each_quarter_has_the_rotation():
    days = ds().days
    blocks = [days[len(days) - 91 * (k + 1) : len(days) - 91 * k] for k in range(4)]
    for block in blocks:
        homes = [d.home for d in block]
        assert 11 <= homes.count("korea") <= 17
        assert 11 <= homes.count("india") <= 17
        assert 55 <= homes.count("seattle") <= 69  # ~2 months
    for prev, cur in zip(days, days[1:], strict=False):
        if prev.home != cur.home:
            assert cur.location == "travel"
        if cur.location == "travel":
            assert prev.home != cur.home


# AC4 meeting windows
def test_all_meetings_in_kst_business_hours_mon_fri():
    for m in ds().meetings:
        s, e = m.start.astimezone(KST), m.end.astimezone(KST)
        assert s.weekday() < 5 and s.date() == e.date()
        assert s.hour * 60 + s.minute >= 8 * 60
        assert e.hour * 60 + e.minute <= 18 * 60 + 30


def test_local_work_windows_match_persona():
    d = ds()
    by_loc: dict = {}
    for day in d.days:
        c = d.context[day.date]
        if c["meetings_count"]:
            by_loc.setdefault(day.location, []).append((day.date, c["first_start"], c["last_end"]))
    for date, first, last in by_loc["seattle"]:
        dst = ZoneInfo("America/Los_Angeles").utcoffset(
            dt.datetime(date.year, date.month, date.day, 12)
        )
        open_local = 16 * 60 if dst == dt.timedelta(hours=-7) else 15 * 60
        assert open_local <= first <= open_local + 60, date
        assert 18 * 60 <= last <= 23 * 60 + 45
    assert sum(last > 22 * 60 for _, _, last in by_loc["seattle"]) / len(by_loc["seattle"]) > 0.7
    for _, first, last in by_loc["korea"]:
        assert 8 * 60 <= first <= 9 * 60 and last <= 19 * 60
    for _, first, last in by_loc["india"]:
        assert 5 * 60 + 30 <= first <= 6 * 60 + 30 and 14 * 60 <= last <= 15 * 60


def test_seattle_dst_spot_check():
    d = ds()
    sea = [m for m in d.meetings if d.flags[m.local_date]["location"] == "seattle"]
    winter = [m for m in sea if m.local_date.month == 1]
    summer = [m for m in sea if m.local_date.month == 7]
    la = ZoneInfo("America/Los_Angeles")
    assert min(m.start.astimezone(la).hour for m in winter) == 15  # KST 8:00 = 3 PM PST
    assert min(m.start.astimezone(la).hour for m in summer) == 16  # = 4 PM PDT


def test_seattle_fri_sat_are_meeting_free():
    d = ds()
    for day in d.days:
        if day.location == "seattle" and day.date.weekday() in (4, 5):
            assert d.context[day.date]["meetings_count"] == 0


# AC5 planted patterns within 10%, control shows none
def test_planted_effects_measure_within_10_percent():
    got = measure_effects(ds())
    want = {
        "P1": EFFECTS["P1"], "P2": -4000, "P3": 3500 / 1500, "P4": EFFECTS["P4"],
        "P5_sleep": EFFECTS["P5_sleep"], "P5_rhr": EFFECTS["P5_rhr"], "P6": EFFECTS["P6"],
        "P7": EFFECTS["P7"], "P8": 0.4, "P9": EFFECTS["P9"],
    }  # fmt: skip
    for k, v in want.items():
        assert got[k] == pytest.approx(v, rel=0.1), k


@pytest.mark.parametrize("metric", ["sleep_score", "steps", "resting_hr", "calories"])
def test_control_has_no_bucket_differences(metric):
    half = load_registry().get(metric).meaningful_change / 2
    for bucket, spread in bucket_spread(ds("control"), metric).items():
        assert spread <= half, (bucket, spread)


def test_ground_truth_lists_patterns():
    gt = json.loads(files()["ground_truth.json"])
    ids = {p["id"] for p in gt["patterns"]}
    assert {"P1", "P2", "P3", "P4", "P5", "P6", "P7", "P8", "P9", "E1"} <= ids
    assert json.loads(files("control")["ground_truth.json"])["patterns"] == []


# AC6 nutrition
def test_nutrition_logging_rates_and_no_rows_on_unlogged_days():
    d = ds()
    nutrition = {"calories", "protein", "carbs", "fiber", "sat_fat", "unsat_fat"}
    food_days = {date for date, m, _ in d.observations if m in nutrition}
    for date, f in d.flags.items():
        assert (date in food_days) == f["food_logged"]
    rate = {}
    for loc in ("seattle", "korea", "india"):
        days = [f for f in d.flags.values() if f["location"] == loc]
        rate[loc] = sum(f["food_logged"] for f in days) / len(days)
    assert 0.30 <= rate["seattle"] <= 0.40
    assert rate["korea"] <= 0.08 and rate["india"] <= 0.08


def test_mfp_totals_match_observations():
    rows = list(csv.DictReader(io.StringIO(files()["mfp_nutrition.csv"].decode())))
    assert {r["Meal"] for r in rows} == {"Breakfast", "Lunch", "Dinner", "Snacks"}
    totals: dict = {}
    for r in rows:
        t = totals.setdefault(r["Date"], {"calories": 0.0, "protein": 0.0, "sat_fat": 0.0})
        t["calories"] += float(r["Calories"])
        t["protein"] += float(r["Protein (g)"])
        t["sat_fat"] += float(r["Saturated Fat"])
    obs = {(d.isoformat(), m): v for d, m, v in ds().observations}
    for date, t in totals.items():
        for m, v in t.items():
            assert obs[(date, m)] == pytest.approx(v, abs=0.11), (date, m)


# AC7 calendar formats agree
def test_ics_and_csv_describe_same_events():
    rows = list(csv.DictReader(io.StringIO(files()["calendar.csv"].decode())))
    ics = files()["calendar.ics"].decode()
    events = re.findall(
        r"UID:(.+?)\r\n.*?DTSTART;TZID=Asia/Seoul:(\d{8}T\d{6})\r\nDTEND;TZID=Asia/Seoul:"
        r"(\d{8}T\d{6})\r\nSUMMARY:(.+?)\r\n",
        ics,
        re.S,
    )
    assert len(events) == len(rows) == len(ds().meetings)
    for (uid, s, e, title), r in zip(events, rows, strict=True):
        assert uid == r["uid"] and title == r["title"]
        assert dt.datetime.fromisoformat(r["start"]).strftime("%Y%m%dT%H%M%S") == s
        assert dt.datetime.fromisoformat(r["end"]).strftime("%Y%m%dT%H%M%S") == e


# AC8 speed
def test_all_scenarios_generate_fast(tmp_path):
    t0 = time.perf_counter()
    for name in SCENARIOS:
        write_all(generate(name, 3, 12, END), tmp_path / name)
    assert time.perf_counter() - t0 < 10


# experiments
@pytest.mark.parametrize(
    "scenario, effect, low, high",
    [("exp_real_effect", 2000, 0.75, 1.0), ("exp_no_effect", 0, 0.75, 1.0),
     ("exp_low_adherence", 2000, 0.1, 0.45)],
)  # fmt: skip
def test_experiment_scenarios(scenario, effect, low, high):
    gt = ds(scenario).ground_truth["experiment"]
    assert gt["true_effect"] == effect and len(gt["eligible_days"]) >= 5
    assert low <= len(gt["adhered_days"]) / len(gt["eligible_days"]) <= high
    persona = frame(ds("persona"))["steps"]
    exp = frame(ds(scenario))["steps"]
    for day in gt["adhered_days"]:
        d = dt.date.fromisoformat(day)
        if d in persona.index and persona[d] == persona[d]:
            assert exp[d] - persona[d] == effect


def test_cli_writes_all_files(tmp_path):
    from mybalance.generator.__main__ import main

    main(["--scenario", "control", "--end-date", "2026-12-06", "--out", str(tmp_path), "--summary"])
    names = {p.name for p in (tmp_path / "control").iterdir()}
    assert names == {"observations.csv", "locations.csv", "calendar.csv", "calendar.ics",
                     "mfp_nutrition.csv", "ground_truth.json"}  # fmt: skip


# Addendum B: circadian timing
def test_timing_metrics_by_location():
    d = ds()
    f = frame(d)
    ok = ~f["travel"] & ~f["jetlag"]
    by = f[ok].groupby("home")[["bedtime", "wake_time"]].mean()
    assert by.loc["korea", "bedtime"] == pytest.approx(23 * 60, abs=20)
    assert by.loc["india", "wake_time"] == pytest.approx(5 * 60 + 15, abs=20)
    sea_late = f[ok & (f["home"] == "seattle") & f["late_prev"]]["bedtime"]
    assert 24 * 60 <= sea_late.mean() <= 25 * 60 + 30  # ~0:30-1:30 AM after late finishes
    meals = {m for _, m, _ in d.observations if m in ("first_meal_time", "last_meal_time")}
    assert meals == {"first_meal_time", "last_meal_time"}
    for date, m, _ in d.observations:
        if m in ("first_meal_time", "last_meal_time"):
            assert d.flags[date]["food_logged"]
    assert "rhythm" in d.ground_truth


def test_bedtime_after_midnight_written_as_hh_over_24():
    text = files()["observations.csv"].decode()
    assert any(line.split(",")[1] == "bedtime" and int(line.split(",")[2][:2]) >= 24
               for line in text.splitlines()[1:])  # fmt: skip
