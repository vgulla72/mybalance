import textwrap

import pytest

from mybalance.registry import DEFAULT_PATH, RegistryError, load_registry

GOOD = """
  - {id: steps, name: Steps, unit: steps, group: activity, kind: daily, aggregation: sum,
     meaningful_change: 1500, good_direction: higher, plausible_range: {min: 0, max: 100000}}
"""


def write(tmp_path, body):
    p = tmp_path / "metrics.yaml"
    p.write_text("metrics:\n" + textwrap.dedent(body))
    return p


def test_shipped_registry_loads_all_v1_metrics():
    reg = load_registry(DEFAULT_PATH)
    assert len(reg) == 24
    assert {m.id for m in reg.list(group="labs")} == {"fasting_glucose", "hba1c"}
    assert len(reg.list(kind="context")) == 10
    assert reg.get("first_start").plausible_range.max == 23 * 60 + 59
    assert reg.get("sleep_score").lag_days == 1
    assert reg.get("meetings_count").lag_days is None
    assert reg.get("hba1c").reference_range.max == 5.7


def test_good_minimal_entry_gets_defaults(tmp_path):
    m = load_registry(write(tmp_path, GOOD)).get("steps")
    assert m.value_type == "number" and m.lag_days == 0 and m.decimals == 0


BAD_CASES = [
    ("aggregation: sum", "aggregation: median", "aggregation 'median' is not one of"),
    ("group: activity", "group: fitness", "group 'fitness'"),
    ("kind: daily", "kind: hourly", "kind 'hourly'"),
    ("good_direction: higher", "good_direction: up", "good_direction 'up'"),
    ("{min: 0, max: 100000}", "{min: 10, max: 5}", "min 10.0 is greater than max 5.0"),
    ("{min: 0, max: 100000}", "{min: 0}", "needs both min and max"),
    ("meaningful_change: 1500", "meaningful_change: 0", "greater than 0"),
    ("meaningful_change: 1500", "meaningful_change: lots", "must be a number"),
    ("id: steps", "id: Steps-Count", "lowercase"),
    ("unit: steps, ", "", "missing required field(s): unit"),
    ("unit: steps", "unit: steps, colour: red", "unknown field(s): colour"),
    ("kind: daily", "kind: context, lag_days: 1", "context metrics must have lag_days: null"),
]


@pytest.mark.parametrize("old, new, expected", BAD_CASES)
def test_bad_entries_fail_with_clear_message(tmp_path, old, new, expected):
    with pytest.raises(RegistryError) as err:
        load_registry(write(tmp_path, GOOD.replace(old, new)))
    assert expected in str(err.value)
    assert "steps" in str(err.value) or "Steps" in str(err.value)


def test_reference_range_outside_plausible_fails(tmp_path):
    body = GOOD.replace("plausible_range", "reference_range: {min: -1}, plausible_range")
    with pytest.raises(RegistryError, match="outside plausible_range"):
        load_registry(write(tmp_path, body))


def test_duplicate_ids_fail(tmp_path):
    with pytest.raises(RegistryError, match="defined more than once"):
        load_registry(write(tmp_path, GOOD + GOOD))


def test_missing_metrics_list_fails(tmp_path):
    p = tmp_path / "metrics.yaml"
    p.write_text("foo: 1\n")
    with pytest.raises(RegistryError, match="top-level 'metrics' list"):
        load_registry(p)


def test_time_metric_parses_hh_mm(tmp_path):
    body = """
  - {id: bedtime, name: Bedtime, unit: time, group: recovery, kind: daily, value_type: time,
     aggregation: last, meaningful_change: 30, good_direction: neutral,
     plausible_range: {min: "00:00", max: "23:59"}}
"""
    m = load_registry(write(tmp_path, body)).get("bedtime")
    assert m.parse_value("22:45") == 22 * 60 + 45
    with pytest.raises(ValueError):
        m.parse_value("48:00")
