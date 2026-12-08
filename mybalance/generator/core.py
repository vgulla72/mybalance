"""Generate one scenario of the multi-timezone persona in memory."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from mybalance.generator.rotation import TIMEZONES, Day, build_rotation, is_holiday
from mybalance.workcontext import LocalEvent, local_metrics

KST = ZoneInfo("Asia/Seoul")
KST_OPEN, KST_CLOSE = 8 * 60, 18 * 60 + 30  # all meetings within 8:00-18:30 KST, Mon-Fri

MEETING_TITLES = (
    "Team sync", "1:1", "Design review", "Planning", "Customer call", "Leadership staff",
    "Roadmap review", "Hiring loop", "Vendor sync", "All hands", "Ops review", "Deep dive",
)  # fmt: skip

# Baselines: (mean, sd) before planted effects. Seattle sleep is 80 before the
# late-finish effect (P1), which brings its observed average to ~72.
PERSONA = {
    "sleep_score": {"seattle": (80, 6), "korea": (80, 5), "india": (74, 6)},
    "steps": {"seattle": (10000, 1500), "korea": (6000, 1500), "india": (8000, 3500)},
    "resting_hr": {"seattle": (60, 2), "korea": (60, 2), "india": (60, 2)},
}
CONTROL = {
    "sleep_score": {loc: (76, 6) for loc in TIMEZONES},
    "steps": {loc: (8500, 2000) for loc in TIMEZONES},
    "resting_hr": {loc: (60, 2) for loc in TIMEZONES},
}

EFFECTS = {
    "P1": -10.0,  # sleep after a workday ending after 10 PM local
    "P4": 3.0,  # resting HR after a workday starting before 7 AM local
    "P5_sleep": -10.0,  # jet lag: 3 days after each move
    "P5_rhr": 3.0,
    "P6": -2000.0,  # steps on a heavy meeting day (> 5 h)
    "P7": 4.0,  # resting HR drift over the last 6 weeks
    "P9": 350.0,  # calories on logged Seattle days that end after 10 PM
    "travel_sleep": -10.0,  # disrupted sleep on the travel day itself
    "travel_steps": -3000.0,
    # Physiology (2026-12-08): the nights P1 and travel disturb also raise next-morning
    # resting HR, as short or late sleep does in real wearable data.
    "P1_rhr": 1.0,
    "travel_rhr": 2.0,
}
# How the metrics move together (see docs/sample-data-physiology.md for sources).
PHYSIOLOGY: dict[str, Any] = {
    "sleep_hours_at_80": 7.5,  # sleep score 80 ~ 7.5 h asleep (score is mostly duration)
    "sleep_points_per_hour": 8.0,  # one hour less sleep ~ 8 points lower
    "sleep_hours_sd": 0.25,
    "rhr_sleep_corr": -0.35,  # a worse night than usual comes with a higher resting HR
    # BP and glucose calibrated to NHANES 2017-18, adults 35-55 (scripts/calibrate_nhanes.py)
    "bp_sys": 122.0, "bp_dia": 78.0,  # typical home reading; NHANES men 35-55: 124/79
    "bp_per_lost_hour": (2.0, 1.5),  # (sys, dia) per hour of sleep below 7.5 h, next morning
    "bp_per_rhr_bpm": (0.12, 0.12),  # per bpm of resting HR above 60 (NHANES: 0.11 / 0.12)
    "bp_per_1000_steps": (-0.8, -0.5),  # 7-day average steps vs 8,000
    "bp_drift": (2.0, 1.5),  # stress/deconditioning in the last 6 weeks (with P7)
    "bp_shared_sd": 5.0, "bp_sys_sd": 3.0, "bp_dia_sd": 2.5, "bp_dia_share": 0.55,
    "bp_second_reading": (0.0, 0.0),  # NHANES: 2nd reading = 1st on average (-0.2 / +0.2)
    "bp_repeat_sd": 3.5,  # NHANES: reading-to-reading sd within a sitting, 3.5 / 3.4 mmHg
    # fasting glucose vs HbA1c; NHANES non-diabetic medians: 100 at 5.4-5.6%, 105 at 5.8-6.0%
    "fpg_at_5_4": 99.0, "fpg_per_a1c_point": 12.0, "fpg_sd": 5.0,
    "vo2_at_rhr_60": 42.0,  # VO2 max scales with 1/resting HR (Uth et al. 2004)
    "vo2_per_1000_steps": 0.3, "vo2_sd": 0.3,
    "meal_after_wake": 20, "meal_before_bed": 45,  # minutes
}  # fmt: skip
HBA1C_RISING = (5.4, 5.6, 5.8)
# Addendum B: typical local timing by location (minutes after midnight; bedtime may
# pass 24:00). Seattle bedtime after a late finish follows the last meeting instead.
RHYTHM = {
    "seattle": {"bedtime": 24 * 60, "wake_time": 8 * 60 + 30,
                "first_meal_time": 9 * 60 + 30, "last_meal_time": 22 * 60 + 30},
    "korea": {"bedtime": 23 * 60, "wake_time": 6 * 60 + 45,
              "first_meal_time": 7 * 60 + 30, "last_meal_time": 19 * 60 + 30},
    "india": {"bedtime": 22 * 60 + 30, "wake_time": 5 * 60 + 15,
              "first_meal_time": 6 * 60 + 30, "last_meal_time": 20 * 60},
}  # fmt: skip
LATE_WIND_DOWN = 75  # minutes from last meeting to bed after a late finish
DRIFT_DAYS = 42  # P7: resting HR rises linearly over the last 6 weeks


@dataclass(frozen=True)
class Scenario:
    name: str
    effects: bool
    experiment: dict[str, float] | None = None  # {"effect": steps, "adherence": share}


SCENARIOS = {
    "persona": Scenario("persona", True),
    "control": Scenario("control", False),
    "exp_real_effect": Scenario("exp_real_effect", True, {"effect": 2000, "adherence": 0.9}),
    "exp_no_effect": Scenario("exp_no_effect", True, {"effect": 0, "adherence": 0.9}),
    "exp_low_adherence": Scenario("exp_low_adherence", True, {"effect": 2000, "adherence": 0.3}),
}


@dataclass
class Meeting:
    uid: str
    title: str
    start: dt.datetime  # KST-aware
    end: dt.datetime
    local_date: dt.date


@dataclass
class Dataset:
    scenario: str
    seed: int
    start: dt.date
    end: dt.date
    days: list[Day]
    meetings: list[Meeting]
    context: dict[dt.date, dict[str, float]]
    observations: list[tuple[dt.date, str, float]]
    meals: list[dict[str, Any]]
    ground_truth: dict[str, Any]
    flags: dict[dt.date, dict[str, Any]] = field(default_factory=dict)


def _rng(seed: int, stream: str) -> np.random.Generator:
    """Independent, reproducible random stream per purpose, shared by all scenarios."""
    return np.random.default_rng([seed, *stream.encode()])


def _local_to_kst(date: dt.date, minutes: int, tz: str) -> dt.datetime:
    local = dt.datetime.combine(date, dt.time()) + dt.timedelta(minutes=minutes)
    return local.replace(tzinfo=ZoneInfo(tz)).astimezone(KST)


def _kst_minutes_to_local(kst_date: dt.date, minutes: int, tz: str) -> tuple[dt.date, int]:
    t = (dt.datetime.combine(kst_date, dt.time(), KST) + dt.timedelta(minutes=minutes)).astimezone(
        ZoneInfo(tz)
    )
    return t.date(), t.hour * 60 + t.minute


def _plan_window(day: Day, rng: np.random.Generator) -> tuple[dt.date, int, int] | None:
    """Return (korea_date, first_start, last_end) in local minutes, or None if no meetings."""
    if day.location == "travel":
        return None
    kd = day.date + dt.timedelta(days=1) if day.location == "seattle" else day.date
    if kd.weekday() >= 5 or is_holiday("korea", kd) or is_holiday(day.location, day.date):
        return None
    tz = day.timezone
    _, open_local = _kst_minutes_to_local(kd, KST_OPEN, tz)
    if day.location == "seattle":
        # Seattle: KST 8:00 is 3 PM (PST) / 4 PM (PDT). ~80% of days run to 11 PM-midnight;
        # ~20% end by 8 PM (light KST afternoons).
        first = open_local + int(rng.choice([0, 0, 30, 60]))
        late = rng.random() < 0.8
        last = (
            int(rng.integers(23 * 60, 23 * 60 + 46))
            if late
            else int(rng.integers(18 * 60, 20 * 60 + 1))
        )
    elif day.location == "korea":
        first = int(rng.choice([8 * 60, 8 * 60 + 30, 9 * 60]))
        last = int(rng.integers(17 * 60, KST_CLOSE + 1))
    else:  # india: KST 8:00 = 4:30 AM IST; day starts ~6 AM, ends 2-3 PM (KST 18:30 = 3 PM)
        first = int(rng.choice([5 * 60 + 30, 6 * 60, 6 * 60 + 30]))
        last = int(rng.integers(14 * 60, 15 * 60 + 1))
    first, last = 5 * round(first / 5), 5 * round(last / 5)
    return kd, first, last


def _place_meetings(first: int, last: int, rng: np.random.Generator) -> list[tuple[int, int]]:
    window = last - first
    n = int(rng.integers(3, 9))
    heavy = rng.random() < 0.25
    total = int(rng.uniform(5.25, 7.0) * 60) if heavy else int(rng.uniform(1.5, 4.75) * 60)
    total = min(total, int(window * 0.85))
    n = max(1, min(n, total // 15))
    cuts: Any = (
        np.sort(rng.choice(np.arange(1, total // 15), size=n - 1, replace=False)) if n > 1 else []
    )
    bounds = [0, *[int(c) * 15 for c in cuts], (total // 15) * 15]
    durations = [b - a for a, b in zip(bounds, bounds[1:], strict=False)]
    free = window - sum(durations)
    if n == 1:
        return (
            [(last - durations[0], last)] if rng.random() < 0.5 else [(first, first + durations[0])]
        )
    zero = rng.random(n - 1) < 0.35
    if zero.all():
        zero[int(rng.integers(0, n - 1))] = False
    weights = np.where(zero, 0.0, rng.uniform(0.2, 1.0, n - 1))
    gaps = np.floor(weights / weights.sum() * free / 5) * 5
    gaps[np.argmax(weights)] += free - gaps.sum()
    out, t = [], first
    for i, d in enumerate(durations):
        out.append((t, t + d))
        t += d + (int(gaps[i]) if i < n - 1 else 0)
    return out


def _balanced_noise(
    rng: np.random.Generator, groups: list[str], features: np.ndarray, present: np.ndarray
) -> np.ndarray:
    """Standard-normal noise made orthogonal, within each location, to every condition
    and calendar feature (weekday, schedule, travel, jet lag, drift), then scaled to
    sd 1. Every day still varies realistically, but no bucket's average is shifted
    by chance, so planted effects measure exactly and the control shows none."""
    return _orthogonalize(rng.standard_normal(len(groups)), groups, features, present)


def _orthogonalize(
    z: np.ndarray, groups: list[str], features: np.ndarray, present: np.ndarray
) -> np.ndarray:
    """Residualize z against the features within each group and rescale to sd 1."""
    out = np.zeros_like(z)
    for g in dict.fromkeys(groups):
        idx = np.flatnonzero((np.array(groups) == g) & present)
        if len(idx) < 3:
            continue
        X = np.column_stack([np.ones(len(idx)), features[idx]])
        beta, *_ = np.linalg.lstsq(X, z[idx], rcond=None)
        r = z[idx] - X @ beta
        out[idx] = r / (r.std() or 1.0)
    return out


def generate(
    scenario: str = "persona", seed: int = 42, months: int = 12, end: dt.date | None = None
) -> Dataset:
    sc = SCENARIOS[scenario]
    end = end or dt.date.today()
    start = end - dt.timedelta(days=round(months * 365 / 12) - 1)
    days = build_rotation(start, end, _rng(seed, "rotation"))
    dates = [d.date for d in days]
    by_date = {d.date: d for d in days}
    n = len(days)

    # --- calendar (same for every scenario) ---
    cal_rng = _rng(seed, "calendar")
    meetings: list[Meeting] = []
    context: dict[dt.date, dict[str, float]] = {}
    for day in days:
        plan = _plan_window(day, cal_rng)
        if day.location != "travel" and by_date.get(day.date + dt.timedelta(days=1)):
            if by_date[day.date + dt.timedelta(days=1)].location == "travel":
                plan = None  # no meetings the day before a flight
        zero = {"meetings_count": 0.0, "meeting_hours": 0.0, "back_to_back_blocks": 0.0,
                "workday_outside_hours": 0.0}  # fmt: skip
        if plan is None:
            context[day.date] = zero
            continue
        _, first, last = plan
        local_events = []
        for a, b in _place_meetings(first, last, cal_rng):
            s, e = (
                _local_to_kst(day.date, a, day.timezone),
                _local_to_kst(day.date, b, day.timezone),
            )
            title = str(cal_rng.choice(MEETING_TITLES))
            uid = f"{s:%Y%m%dT%H%M}-{len(meetings)}@mybalance.sample"
            meetings.append(Meeting(uid, title, s, e, day.date))
            local_events.append(LocalEvent(day.date, a, b, day.timezone))
        context[day.date] = local_metrics(local_events)

    # --- per-day condition flags ---
    move_idx = [i for i, d in enumerate(days) if d.location == "travel"]
    jetlag = np.zeros(n, bool)
    for i in move_idx:
        jetlag[i + 1 : i + 4] = True
    travel = np.array([d.location == "travel" for d in days])
    home = [d.home for d in days]
    late = np.array([context[d].get("last_end", 0) > 22 * 60 for d in dates])
    early = np.array([context[d].get("first_start", 1440) < 7 * 60 for d in dates])
    heavy = np.array([context[d]["meeting_hours"] > 5 for d in dates])
    late_prev = np.concatenate([[False], late[:-1]])
    early_prev = np.concatenate([[False], early[:-1]])
    drift = np.zeros(n)
    drift[-DRIFT_DAYS:] = np.linspace(0, 1, DRIFT_DAYS)

    # --- experiment (last 4 weeks, Korea-stint weekdays) ---
    exp_days: list[dt.date] = []
    adhered: list[dt.date] = []
    if sc.experiment:
        exp_start = end - dt.timedelta(days=27)
        exp_days = [
            d.date
            for d in days
            if d.date >= exp_start and d.location == "korea" and d.date.weekday() < 5
        ]
        arng = _rng(seed, f"adherence-{scenario}")
        k = round(sc.experiment["adherence"] * len(exp_days))
        picked = set(arng.choice(len(exp_days), size=k, replace=False).tolist())
        adhered = [d for i, d in enumerate(exp_days) if i in picked]
    adhered_set = set(adhered)

    eff = sc.effects
    base = PERSONA if eff else CONTROL
    observations: list[tuple[dt.date, str, float]] = []
    miss_rng = _rng(seed, "missing")

    weekday = np.array([[d.weekday() == k for k in range(6)] for d in dates], float)
    features = np.column_stack(
        [weekday, travel, jetlag, late, late_prev, early_prev, heavy, drift > 0, drift]
    ).astype(float)
    groups = ["travel" if t else h for t, h in zip(travel, home, strict=True)]

    series: dict[str, np.ndarray] = {}  # daily value (NaN when not measured)
    expected: dict[str, np.ndarray] = {}  # value without day-to-day noise
    noise: dict[str, np.ndarray] = {}

    def daily(metric: str, value_fn, couple: tuple[np.ndarray, float] | None = None) -> None:
        present = miss_rng.random(n) >= 0.05
        z = _balanced_noise(_rng(seed, f"noise-{metric}"), groups, features, present)
        if couple is not None:  # correlate with another metric's day-to-day noise
            other, rho = couple
            z = _orthogonalize(rho * other + np.sqrt(1 - rho**2) * z, groups, features, present)
        noise[metric] = z
        vals, exp = np.full(n, np.nan), np.zeros(n)
        dup_rng = _rng(seed, f"dup-{metric}")
        for i in range(n):
            mean, sd = base[metric][home[i]]
            exp[i] = value_fn(i, mean)
            if not present[i]:
                continue
            v = exp[i] + sd * z[i]
            if metric == "steps":
                v = max(0.0, round(v))
                vals[i] = v
                if dup_rng.random() < 0.02:  # occasional duplicate (split) readings
                    part = round(v * 0.4)
                    observations.append((dates[i], metric, float(part)))
                    v -= part
            else:
                v = round(min(max(v, 0), 100) if metric == "sleep_score" else v)
                vals[i] = v
            observations.append((dates[i], metric, float(v)))
        series[metric], expected[metric] = vals, exp

    def sleep_fn(i: int, mean: float) -> float:
        if not eff:
            return mean
        return (mean + EFFECTS["P1"] * late_prev[i] + EFFECTS["P5_sleep"] * jetlag[i]
                + EFFECTS["travel_sleep"] * travel[i])  # fmt: skip

    def steps_fn(i: int, mean: float) -> float:
        v = mean
        if eff:
            v += EFFECTS["P6"] * heavy[i] + EFFECTS["travel_steps"] * travel[i]
        if sc.experiment and dates[i] in adhered_set:
            v += sc.experiment["effect"]
        return v

    def rhr_fn(i: int, mean: float) -> float:
        if not eff:
            return mean
        return (mean + EFFECTS["P4"] * early_prev[i] + EFFECTS["P5_rhr"] * jetlag[i]
                + EFFECTS["P7"] * drift[i] + EFFECTS["P1_rhr"] * late_prev[i]
                + EFFECTS["travel_rhr"] * travel[i])  # fmt: skip

    PH = PHYSIOLOGY
    daily("sleep_score", sleep_fn)
    daily("steps", steps_fn)
    daily("resting_hr", rhr_fn, couple=(-noise["sleep_score"], -PH["rhr_sleep_corr"]))

    def filled(metric: str) -> np.ndarray:
        return np.where(np.isnan(series[metric]), expected[metric], series[metric])

    sleep, rhr = filled("sleep_score"), filled("resting_hr")
    hours_rng = _rng(seed, "sleep-hours")
    sleep_hours = np.clip(
        PH["sleep_hours_at_80"] + (sleep - 80) / PH["sleep_points_per_hour"]
        + PH["sleep_hours_sd"] * hours_rng.standard_normal(n), 3.5, 10.5,
    )  # fmt: skip
    steps7 = pd.Series(series["steps"]).rolling(7, min_periods=3).mean()
    steps7 = steps7.fillna(np.nanmean(series["steps"])).to_numpy()

    # --- sparse labs and vitals, derived from the same days' physiology ---
    lab = _rng(seed, "labs")
    hba1c_idx = [n - 15 - 91 * k for k in range(4) if n - 15 - 91 * k >= 0][::-1]
    hba1c = []
    for k, i in enumerate(hba1c_idx):
        rank_from_end = len(hba1c_idx) - k
        if eff and rank_from_end <= 3:
            v = HBA1C_RISING[3 - rank_from_end]
        else:
            v = round(5.4 + 0.05 * lab.standard_normal(), 1) if eff else 5.5
        observations.append((dates[i], "hba1c", v))
        hba1c.append((dates[i], v))
    # HbA1c reflects ~3 months of glucose, so between readings it moves smoothly.
    a1c_daily = np.interp(np.arange(n), hba1c_idx, [v for _, v in hba1c])
    for i, d in enumerate(dates):
        if d.day == 15:
            past = slice(max(0, i - 29), i + 1)
            rhr30 = float(np.nanmean(series["resting_hr"][past]))
            steps30 = float(np.nanmean(series["steps"][past]))
            vo2 = (PH["vo2_at_rhr_60"] * 60 / rhr30 + PH["vo2_per_1000_steps"]
                   * (steps30 - 8500) / 1000 + PH["vo2_sd"] * lab.standard_normal())  # fmt: skip
            observations.append((d, "vo2_max", round(vo2, 1)))
    # Blood pressure: 2-3 home readings a week. Day-to-day noise is balanced against the
    # calendar features (like the daily metrics) so chance alone cannot create a pattern.
    bp_days: list[int] = []
    week_start = 0
    while week_start < n:
        week = list(range(week_start, min(week_start + 7, n)))
        k = min(len(week), int(lab.integers(2, 4)))
        bp_days += sorted(int(i) for i in lab.choice(week, size=k, replace=False))
        week_start += 7
    on = np.zeros(n, bool)
    on[bp_days] = True

    def bp_noise(stream: str) -> np.ndarray:
        return _balanced_noise(_rng(seed, stream), groups, features, on)

    z_shared, z_sys, z_dia = bp_noise("bp-shared"), bp_noise("bp-sys"), bp_noise("bp-dia")
    for i in bp_days:
        lost = max(0.0, 7.5 - float(sleep_hours[i]))
        state = np.array(PH["bp_per_lost_hour"]) * lost
        state += np.array(PH["bp_per_rhr_bpm"]) * (rhr[i] - 60)
        state += np.array(PH["bp_per_1000_steps"]) * (steps7[i] - 8000) / 1000
        state += np.array(PH["bp_drift"]) * drift[i] * eff
        shared = PH["bp_shared_sd"] * z_shared[i]
        sys_v = PH["bp_sys"] + state[0] + shared + PH["bp_sys_sd"] * z_sys[i]
        dia_v = PH["bp_dia"] + state[1] + PH["bp_dia_share"] * shared + PH["bp_dia_sd"] * z_dia[i]
        observations.append((dates[i], "bp_systolic", float(round(sys_v))))
        observations.append((dates[i], "bp_diastolic", float(round(dia_v))))
        if lab.random() < 0.1:  # a second reading a few minutes later
            d_sys, d_dia = PH["bp_second_reading"]
            rsd = PH["bp_repeat_sd"]
            observations.append(
                (dates[i], "bp_systolic", float(round(sys_v + d_sys + rsd * lab.standard_normal())))
            )
            observations.append(
                (
                    dates[i],
                    "bp_diastolic",
                    float(round(dia_v + d_dia + rsd * lab.standard_normal())),
                )
            )
    # Fasting glucose every 4-8 weeks follows HbA1c. Its noise is made free of any
    # time trend, so only a real HbA1c change moves it.
    fpg_days = []
    i = int(lab.integers(0, 21))
    while i < n:
        fpg_days.append(i)
        i += int(lab.integers(28, 57))
    zf = lab.standard_normal(len(fpg_days))
    if len(fpg_days) >= 3:
        X = np.column_stack([np.ones(len(fpg_days)), np.array(fpg_days, float)])
        zf = zf - X @ np.linalg.lstsq(X, zf, rcond=None)[0]
        zf = zf / (zf.std() or 1.0)
    for i, z in zip(fpg_days, zf, strict=True):
        fpg = PH["fpg_at_5_4"] + PH["fpg_per_a1c_point"] * (a1c_daily[i] - 5.4) + PH["fpg_sd"] * z
        observations.append((dates[i], "fasting_glucose", float(round(fpg))))

    # --- nutrition: sporadic in Seattle (~35% of days, streaks of 2-5), rare elsewhere ---
    food = _rng(seed, "food")
    logged = np.zeros(n, bool)
    seattle_idx = [i for i in range(n) if home[i] == "seattle" and not travel[i]]
    target = round(0.35 * len(seattle_idx))
    tries = 0
    while logged[seattle_idx].sum() < target and tries < 10000:
        tries += 1
        start_i = int(food.choice(seattle_idx))
        length = int(food.integers(2, 6))
        for j in range(start_i, min(start_i + length, n)):
            if home[j] == "seattle" and not travel[j] and logged[seattle_idx].sum() < target:
                logged[j] = True
    for loc in ("korea", "india"):
        abroad = [i for i in range(n) if home[i] == loc and not travel[i]]
        for i in food.choice(abroad, size=round(0.05 * len(abroad)), replace=False):
            logged[i] = True
    # Few logged days abroad, so balance calories in one pooled fit with location dummies.
    loc_dummies = np.array([[h == "korea", h == "india"] for h in home], float)
    cal_z = _balanced_noise(
        _rng(seed, "noise-calories"), ["all"] * n, np.column_stack([features, loc_dummies]), logged
    )
    meals: list[dict[str, Any]] = []
    for i in map(int, np.flatnonzero(logged)):
        kcal = 2300 + 300 * cal_z[i]
        if eff and home[i] == "seattle" and late[i]:
            kcal += EFFECTS["P9"]
        meals += _split_meals(dates[i], kcal, food)
    totals: dict[dt.date, dict[str, float]] = {}
    for m in meals:
        t = totals.setdefault(m["date"], {})
        for metric_id, col in NUTRIENT_COLUMNS.items():
            t[metric_id] = round(t.get(metric_id, 0.0) + m[col], 1)
    for d, t in sorted(totals.items()):
        for metric_id, v in t.items():
            observations.append((d, metric_id, v))

    # --- timing (Addendum B): bedtime / wake dated by wake-up date; meals on logged days.
    # Bedtime comes from the evening's schedule; wake time = bedtime + that night's sleep.
    trng = _rng(seed, "timing")
    timing_missing = trng.random(n) < 0.05
    bed = np.zeros(n)
    for i in range(n):
        r = RHYTHM[home[i]]
        shift = float(trng.uniform(60, 180)) if (jetlag[i] or travel[i]) else 0.0
        if home[i] == "seattle" and late_prev[i] and i > 0:
            b_ = context[dates[i - 1]]["last_end"] + LATE_WIND_DOWN + 20 * trng.standard_normal()
        else:
            b_ = r["bedtime"] + 30 * trng.standard_normal()
        bed[i] = round(b_ + shift)
    wake = np.clip(np.round(bed + sleep_hours * 60 - 24 * 60), 3 * 60, 14 * 60)
    for i in range(n):
        if timing_missing[i]:
            continue
        observations.append((dates[i], "bedtime", float(bed[i])))
        observations.append((dates[i], "wake_time", float(wake[i])))
        if logged[i]:
            r = RHYTHM[home[i]]
            sd = 60 if home[i] == "india" else 30  # India: irregular meals
            meal_first = max(r["first_meal_time"] + sd * trng.standard_normal(),
                             wake[i] + PH["meal_after_wake"])  # fmt: skip
            meal_last = r["last_meal_time"] + sd * trng.standard_normal()
            if i + 1 < n:  # finish eating before that night's bedtime
                meal_last = min(meal_last, bed[i + 1] - PH["meal_before_bed"])
            meal_last = max(meal_last, meal_first + 240)
            observations.append((dates[i], "first_meal_time", float(round(meal_first))))
            observations.append((dates[i], "last_meal_time", float(round(meal_last))))

    # --- work context as observations (local time) ---
    for d in dates:
        for metric_id, v in context[d].items():
            observations.append((d, metric_id, v))
    observations.sort(key=lambda o: (o[0], o[1]))

    flags = {
        dates[i]: {
            "location": days[i].location, "home": home[i], "travel": bool(travel[i]),
            "jetlag": bool(jetlag[i]), "late": bool(late[i]), "late_prev": bool(late_prev[i]),
            "early_prev": bool(early_prev[i]), "heavy": bool(heavy[i]),
            "drift": float(drift[i]), "food_logged": bool(logged[i]),
            "experiment": dates[i] in set(exp_days), "adhered": dates[i] in adhered_set,
        }
        for i in range(n)
    }  # fmt: skip
    gt = _ground_truth(sc, seed, start, end, days, flags, hba1c, exp_days, adhered)
    return Dataset(
        scenario, seed, start, end, days, meetings, context, observations, meals, gt, flags
    )


MEAL_SHARES = {"Breakfast": 0.22, "Lunch": 0.33, "Dinner": 0.35, "Snacks": 0.10}
NUTRIENT_COLUMNS = {
    "calories": "Calories",
    "protein": "Protein (g)",
    "carbs": "Carbohydrates (g)",
    "fiber": "Fiber",
    "sat_fat": "Saturated Fat",
    "unsat_fat": "Unsaturated Fat",
}


def _split_meals(date: dt.date, kcal: float, rng: np.random.Generator) -> list[dict[str, Any]]:
    shares = np.array(list(MEAL_SHARES.values())) * rng.uniform(0.85, 1.15, 4)
    shares /= shares.sum()
    out = []
    for meal, share in zip(MEAL_SHARES, shares, strict=True):
        c = kcal * share
        fat = c * rng.uniform(0.32, 0.40) / 9
        sat = fat * rng.uniform(0.28, 0.38)
        poly = fat * 0.25
        mono = fat - sat - poly
        out.append({
            "date": date, "Meal": meal, "Calories": float(round(c)),
            "Fat (g)": round(fat, 1), "Saturated Fat": round(sat, 1),
            "Polyunsaturated Fat": round(poly, 1), "Monounsaturated Fat": round(mono, 1),
            "Unsaturated Fat": round(round(poly, 1) + round(mono, 1), 1),
            "Carbohydrates (g)": round(c * rng.uniform(0.42, 0.50) / 4, 1),
            "Fiber": round(25 * share * rng.uniform(0.7, 1.3), 1),
            "Protein (g)": round(c * rng.uniform(0.16, 0.21) / 4, 1),
            "Sodium (mg)": float(round(c * 1.4)), "Sugar": round(c * 0.05 / 4, 1),
        })  # fmt: skip
    return out


def _dates(flags: dict[dt.date, dict[str, Any]], key: str, lag: int = 0) -> list[str]:
    return [(d + dt.timedelta(days=lag)).isoformat() for d, f in flags.items() if f[key]
            and d + dt.timedelta(days=lag) in flags]  # fmt: skip


def _ground_truth(sc, seed, start, end, days, flags, hba1c, exp_days, adhered) -> dict[str, Any]:
    stints: list[dict[str, str]] = []
    for d in days:
        if not stints or stints[-1]["home"] != d.home:
            stints.append({"home": d.home, "timezone": d.timezone, "start": d.date.isoformat(),
                           "end": d.date.isoformat()})  # fmt: skip
        stints[-1]["end"] = d.date.isoformat()
    patterns: list[dict[str, Any]] = []
    if sc.effects:
        E = EFFECTS
        patterns = [
            {"id": "P1", "metric": "sleep_score", "effect": E["P1"], "lag_days": 1,
             "condition": "previous local workday ended after 22:00",
             "dates": [d for d in _dates(flags, "late_prev")]},
            {"id": "P2", "metric": "steps", "effect": -4000.0, "lag_days": 0,
             "condition": "working from Korea (vs Seattle)",
             "dates": [d.isoformat() for d, f in flags.items() if f["location"] == "korea"]},
            {"id": "P3", "metric": "steps", "effect": 3500 / 1500, "effect_type": "sd_ratio",
             "lag_days": 0, "condition": "working from India (sd vs Seattle)",
             "dates": [d.isoformat() for d, f in flags.items() if f["location"] == "india"]},
            {"id": "P4", "metric": "resting_hr", "effect": E["P4"], "lag_days": 1,
             "condition": "previous local workday started before 07:00",
             "dates": _dates(flags, "early_prev")},
            {"id": "P5", "metric": "sleep_score,resting_hr",
             "effect": {"sleep_score": E["P5_sleep"], "resting_hr": E["P5_rhr"]}, "lag_days": 0,
             "condition": "first 3 days after a travel day", "dates": _dates(flags, "jetlag")},
            {"id": "P6", "metric": "steps", "effect": E["P6"], "lag_days": 0,
             "condition": "meeting hours > 5 that local day", "dates": _dates(flags, "heavy")},
            {"id": "P7", "metric": "resting_hr", "effect": E["P7"], "lag_days": 0,
             "condition": f"linear drift over the last {DRIFT_DAYS} days",
             "dates": [d.isoformat() for d, f in flags.items() if f["drift"] > 0]},
            {"id": "P8", "metric": "hba1c", "effect": round(HBA1C_RISING[-1] - HBA1C_RISING[0], 1),
             "lag_days": 0, "condition": "last 3 quarterly readings rising",
             "values": [[d.isoformat(), v] for d, v in hba1c[-3:]]},
            {"id": "P9", "metric": "calories", "effect": E["P9"], "lag_days": 0,
             "condition": "logged Seattle day whose workday ends after 22:00",
             "dates": [d.isoformat() for d, f in flags.items()
                       if f["food_logged"] and f["home"] == "seattle" and f["late"]]},
            {"id": "P1b", "metric": "resting_hr", "effect": E["P1_rhr"], "lag_days": 1,
             "condition": "previous local workday ended after 22:00 (short night)",
             "dates": _dates(flags, "late_prev")},
            {"id": "E1", "metric": "sleep_score,steps", "effect": "emergent", "lag_days": 0,
             "condition": "Seattle Fri/Sat are meeting-free (meetings follow Korea Mon-Fri)"},
            {"id": "travel", "metric": "sleep_score,steps,resting_hr",
             "effect": {"sleep_score": E["travel_sleep"], "steps": E["travel_steps"],
                        "resting_hr": E["travel_rhr"]},
             "lag_days": 0, "condition": "travel day", "dates": _dates(flags, "travel")},
        ]  # fmt: skip
    exp = None
    if sc.experiment:
        exp = {
            "suggestion": "Walk 2,000 more steps on Korea-stint weekdays",
            "metric": "steps", "start": (end - dt.timedelta(days=27)).isoformat(),
            "end": end.isoformat(), "true_effect": sc.experiment["effect"],
            "adherence_target": sc.experiment["adherence"],
            "eligible_days": [d.isoformat() for d in exp_days],
            "adhered_days": [d.isoformat() for d in adhered],
        }  # fmt: skip
    return {
        "scenario": sc.name, "seed": seed, "start": start.isoformat(), "end": end.isoformat(),
        "baselines": PERSONA if sc.effects else CONTROL, "effects_on": sc.effects,
        "physiology": PHYSIOLOGY,
        "stints": stints, "patterns": patterns, "experiment": exp,
        "rhythm": {"typical_minutes_by_location": RHYTHM, "late_finish_wind_down": LATE_WIND_DOWN,
                   "jetlag_shift_minutes": [60, 180], "noise_sd_minutes": 30,
                   "india_meal_noise_sd_minutes": 60},
    }  # fmt: skip
