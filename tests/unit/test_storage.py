import datetime as dt
import shutil
import sqlite3

import pytest

from mybalance import contract
from mybalance.db import MIGRATIONS, connect, migrate, schema_version, sync_registry
from mybalance.registry import DEFAULT_PATH, load_registry
from mybalance.store import Observation, add_observations, get_context, get_daily, wake_date

D1 = dt.date(2026, 3, 2)
D2 = dt.date(2026, 3, 3)


@pytest.fixture
def reg():
    return load_registry()


@pytest.fixture
def conn():
    c = connect(":memory:")
    yield c
    c.close()


# --- migrations (AC5) ---


def test_v1_database_upgrades_to_v2(tmp_path):
    path = tmp_path / "old.sqlite"
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE schema_version (version INTEGER NOT NULL)")
    c.executescript("BEGIN;" + MIGRATIONS[0] + "INSERT INTO schema_version VALUES (1);COMMIT;")
    c.execute(
        "INSERT INTO observation (date, metric_id, value, source) "
        "VALUES ('2026-01-01','steps',5,'csv')"
    )
    c.commit()
    c.close()
    c = connect(path)
    assert schema_version(c) == 2
    assert c.execute("SELECT COUNT(*) FROM observation").fetchone()[0] == 1
    assert c.execute("SELECT COUNT(*) FROM day_context").fetchone()[0] == 0


def test_fresh_db_is_created_at_v1(tmp_path):
    c = connect(tmp_path / "db.sqlite")
    assert schema_version(c) == len(MIGRATIONS) == 2
    tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {
        "metric_def",
        "observation",
        "import_log",
        "settings",
        "schema_version",
        "day_context",
    } <= tables


def test_rerunning_migrations_is_a_noop(tmp_path):
    path = tmp_path / "db.sqlite"
    c = connect(path)
    add_observations(c, [Observation(D1, "steps", 100)], "csv")
    c.close()
    c = connect(path)  # reopen runs migrate again
    assert migrate(c) == 2
    assert c.execute("SELECT COUNT(*) FROM schema_version").fetchone()[0] == 2
    assert c.execute("SELECT COUNT(*) FROM observation").fetchone()[0] == 1


def test_sync_registry_mirrors_yaml(conn, reg):
    sync_registry(conn, reg)
    sync_registry(conn, reg)
    assert conn.execute("SELECT COUNT(*) FROM metric_def").fetchone()[0] == 24
    row = conn.execute("SELECT ref_max, lag_days FROM metric_def WHERE id='hba1c'").fetchone()
    assert row == (5.7, 0)


# --- aggregation (AC3) ---


def test_steps_sum_and_bp_mean(conn, reg):
    add_observations(
        conn,
        [
            Observation(D1, "steps", 3000),
            Observation(D1, "steps", 4000),
            Observation(D1, "steps", 500),
            Observation(D1, "bp_systolic", 120),
            Observation(D1, "bp_systolic", 130),
        ],
        "csv",
    )
    df = get_daily(conn, reg, ["steps", "bp_systolic"])
    assert df.loc["2026-03-02", "steps"] == 7500
    assert df.loc["2026-03-02", "bp_systolic"] == 125


@pytest.mark.parametrize(
    "metric, values, expected",
    [
        ("sleep_score", [70, 82], 82),  # last
        ("resting_hr", [58, 62], 60),  # mean
        ("first_start", [600, 480, 540], 480),  # min
        ("last_end", [1020, 1140], 1140),  # max
        ("protein", [30, 40, 25], 95),  # sum
    ],
)
def test_aggregation_per_type(conn, reg, metric, values, expected):
    add_observations(conn, [Observation(D1, metric, v) for v in values], "csv")
    assert get_daily(conn, reg, [metric]).iloc[0][metric] == expected


def test_get_daily_shape_and_date_filter(conn, reg):
    add_observations(conn, [Observation(D1, "steps", 1), Observation(D2, "steps", 2)], "csv")
    df = get_daily(conn, reg, ["steps", "hba1c"], start=D2, end=D2)
    assert list(df.columns) == ["steps", "hba1c"]
    assert list(df.index.strftime("%Y-%m-%d")) == ["2026-03-03"]
    assert df.iloc[0]["hba1c"] != df.iloc[0]["hba1c"]  # NaN for missing sparse value


def test_get_daily_unknown_metric_raises(conn, reg):
    with pytest.raises(KeyError, match="unknown metric"):
        get_daily(conn, reg, ["not_a_metric"])


def test_get_daily_empty(conn, reg):
    assert get_daily(conn, reg, ["steps"]).empty


def test_get_context_returns_only_context_metrics(conn, reg):
    add_observations(
        conn, [Observation(D1, "meetings_count", 5), Observation(D1, "steps", 9)], "csv"
    )
    df = get_context(conn, reg)
    assert "steps" not in df.columns and df.loc["2026-03-02", "meetings_count"] == 5


# --- source priority (AC4) ---


def test_source_priority(conn, reg):
    add_observations(conn, [Observation(D1, "steps", 1000)], "sample")
    add_observations(conn, [Observation(D1, "steps", 2000)], "csv")
    add_observations(conn, [Observation(D1, "steps", 3000)], "apple_health")
    add_observations(conn, [Observation(D2, "steps", 4000)], "sample")
    df = get_daily(conn, reg, ["steps"])
    assert df.loc["2026-03-02", "steps"] == 3000  # apple_health beats csv and sample
    assert df.loc["2026-03-03", "steps"] == 4000  # only source that day
    add_observations(conn, [Observation(D1, "steps", 5000)], "manual")
    assert get_daily(conn, reg, ["steps"]).loc["2026-03-02", "steps"] == 5000


def test_source_priority_is_configurable(conn, reg):
    add_observations(conn, [Observation(D1, "steps", 1000)], "sample")
    add_observations(conn, [Observation(D1, "steps", 2000)], "csv")
    df = get_daily(conn, reg, ["steps"], source_priority=["sample", "csv"])
    assert df.iloc[0]["steps"] == 1000


def test_reimport_same_source_replaces_not_duplicates(conn, reg):
    add_observations(conn, [Observation(D1, "steps", 1000)], "csv")
    add_observations(conn, [Observation(D1, "steps", 1000)], "csv")
    assert get_daily(conn, reg, ["steps"]).iloc[0]["steps"] == 1000


# --- date convention ---


def test_sleep_is_dated_by_wake_up_date():
    # Monday night -> Tuesday morning counts as Tuesday.
    assert wake_date(dt.datetime(2026, 3, 3, 6, 45)) == dt.date(2026, 3, 3)


def test_lag_lets_monday_meetings_meet_tuesday_sleep(conn, reg):
    mon, tue = dt.date(2026, 3, 2), dt.date(2026, 3, 3)
    add_observations(conn, [Observation(mon, "last_end", 21 * 60)], "csv")
    add_observations(conn, [Observation(tue, "sleep_score", 62)], "csv")
    df = get_daily(conn, reg, ["last_end", "sleep_score"])
    lag = reg.get("sleep_score").lag_days
    shifted = df["sleep_score"].shift(-lag)
    assert shifted.loc["2026-03-02"] == 62 and df.loc["2026-03-02", "last_end"] == 1260


# --- new metric by config only (AC2) ---


def test_new_metric_by_config_only(tmp_path):
    cfg = tmp_path / "metrics.yaml"
    shutil.copy(DEFAULT_PATH, cfg)
    with cfg.open("a") as f:
        f.write(
            "  - {id: hrv, name: Heart rate variability, unit: ms, group: recovery, kind: daily,\n"
            "     aggregation: mean, meaningful_change: 5, good_direction: higher,\n"
            "     plausible_range: {min: 5, max: 300}, lag_days: 1}\n"
        )
    reg = load_registry(cfg)
    assert "hrv" in [m.id for m in reg.list(group="recovery")]
    c = connect(":memory:")
    sync_registry(c, reg)
    res = contract.parse_csv("date,metric_id,value\n2026-03-02,hrv,40\n2026-03-02,hrv,50\n", reg)
    contract.load(c, res, "csv")
    assert res.rows_loaded == 2
    assert get_daily(c, reg, ["hrv"]).iloc[0]["hrv"] == 45


def test_foreign_keys_on(conn):
    with pytest.raises(sqlite3.IntegrityError):
        add_observations(conn, [Observation(D1, "steps", 1)], "csv", import_id=999)
