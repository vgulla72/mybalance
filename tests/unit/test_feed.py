"""F2.2 wording layer: one headline template per insight type, rounding, strength labels."""

import datetime as dt
import re

import pytest

from mybalance import dataset
from mybalance import feed as F
from mybalance.db import connect, migrate, sync_registry
from mybalance.insights import EngineSettings, run
from mybalance.insights.engine import Insight
from mybalance.registry import load_registry

REG = load_registry()
S = EngineSettings()
END = dt.date(2026, 12, 10)


def ins(typ, metric, diff, cond, mean_in=70.0, mean_out=None, p=0.001, n_in=30, n_out=200,
        direction="worse", measure="mean"):  # fmt: skip
    return Insight(
        id=f"{typ}:{metric}:{cond}", type=typ, metric_id=metric, condition=cond,
        comparison="other days", mean_in=mean_in,
        mean_out=mean_out if mean_out is not None else mean_in - diff, difference=diff,
        unit=REG.get(metric).unit, direction=direction, n_in=n_in, n_out=n_out, p_value=p,
        effect_size=0.8, rank_score=1.0, measure=measure,
    )  # fmt: skip


CASES = [
    (ins("location", "steps", -3912, {"location": "korea"}, 5526, 9438),
     "You walk 3,900 fewer steps a day when working from Korea."),
    (ins("location", "steps", 1.83, {"location": "india", "measure": "consistency"},
         measure="consistency"),
     "Your steps are much less consistent in India."),
    (ins("schedule", "sleep_score", -9.6, {"bucket": "late_finish", "lag_days": 1}),
     "After days ending past 10 PM, your sleep score is 10 points lower."),
    (ins("schedule", "steps", -1940, {"bucket": "heavy", "lag_days": 0}, 7200),
     "On days with 5+ hours of meetings, you walk 1,900 fewer steps a day."),
    (ins("location_change", "sleep_score", -8.7, {"window": "first_3_days"}),
     "For 3 days after a move, your sleep score is 9 points lower."),
    (ins("day_of_week", "sleep_score", 6.7, {"weekday": "Sun", "scope": "seattle"},
         direction="better"),
     "Sundays are your best sleep score days in Seattle (+7 vs other days)."),
    (ins("trend", "resting_hr", 3.6, {"window": "last_30_days", "change_started": "2026-10-22"}),
     "Resting heart rate is up 4 bpm over the last 7 weeks."),
    (ins("lab_direction", "hba1c", 0.4,
         {"readings": [("2026-05-28", 5.4), ("2026-08-27", 5.6), ("2026-11-26", 5.8)]}),
     "HbA1c has risen across your last 3 readings (5.4 → 5.6 → 5.8%)."),
]  # fmt: skip


@pytest.mark.parametrize("c,expected", CASES, ids=[c.type + c.measure for c, _ in CASES])
def test_headline_per_type(c, expected):
    h = F.headline(c, REG, S, END)
    assert h == expected
    assert F.word_count(h) <= 15


def test_late_cutoff_follows_settings():
    c = ins("schedule", "sleep_score", -9.6, {"bucket": "late_finish", "lag_days": 1})
    s = EngineSettings(late_finish_min=21 * 60 + 30)
    assert F.headline(c, REG, s, END).startswith("After days ending past 9:30 PM,")


def test_rounding():
    assert F.num(REG.get("steps"), 3912) == "3,900"
    assert F.num(REG.get("calories"), 2647) == "2,650"
    assert F.num(REG.get("protein"), 122.6) == "123"
    assert F.num(REG.get("resting_hr"), 61.4) == "61"
    assert F.num(REG.get("hba1c"), 5.84) == "5.8"


def test_strength_labels():
    assert F.strength(ins("location", "steps", -1, {}, p=0.001)) == "strong evidence"
    assert F.strength(ins("location", "steps", -1, {}, p=0.001, n_in=12)) == "moderate evidence"
    assert F.strength(ins("location", "steps", -1, {}, p=0.03)) == "moderate evidence"
    assert F.strength(ins("location", "steps", -1, {}, p=0.2)) == "early signal"


def test_evidence_line():
    c = CASES[0][0]
    assert F.evidence(c, REG, S) == (
        "Korea 5,500 vs elsewhere 9,400 steps · 30 vs 200 days · strong evidence"
    )
    lag = F.evidence(CASES[2][0], REG, S)
    assert lag.startswith("Next mornings ") and "vs other mornings" in lag


@pytest.fixture(scope="module")
def persona():
    conn = connect(":memory:")
    migrate(conn)
    sync_registry(conn, REG)
    dataset.load_sample(conn, REG, "persona", end=END)
    res = run(conn, REG)
    yield conn, F.build_cards(res.insights, res.candidates, REG, S, END)
    conn.close()


def test_persona_cards(persona):
    _, cards = persona
    assert [c.insight.rank_score for c in cards] == sorted(
        (c.insight.rank_score for c in cards), reverse=True
    )
    top = cards[: F.TOP_N]
    tags = {c.tag for c in top}
    assert {"Location", "Schedule"} <= tags  # acceptance criterion 1
    for c in cards:
        assert F.word_count(c.headline) <= 15, c.headline
        assert c.tag in F.FILTERS
        assert c.strength
        assert not re.search(r"\d\.\d{2,}", c.headline), c.headline  # rounded numbers
        assert (c.note == F.LAB_NOTE) == (c.tag == "Lab")
        assert F.details(c.insight)


def test_filters(persona):
    _, cards = persona
    assert F.filter_cards(cards, "All") == cards
    loc = F.filter_cards(cards, "Location")
    assert loc and all(c.tag == "Location" for c in loc)
    assert sum(len(F.filter_cards(cards, f)) for f in F.FILTERS[1:]) == len(cards)


def test_chart_range(persona):
    _, cards = persona
    for c in cards:
        assert c.chart_range() == ("3M" if c.tag in ("Trend", "Schedule", "Day of week")
                                   else "1Y")  # fmt: skip


def test_data_version_changes_with_settings(persona):
    conn, _ = persona
    from mybalance.insights.settings import save_setting

    before = F.data_version(conn)
    save_setting(conn, "late_finish_min", 21 * 60)
    assert F.data_version(conn) != before
    conn.execute("DELETE FROM settings WHERE key LIKE 'engine.%'")
    assert F.data_version(conn) == before
