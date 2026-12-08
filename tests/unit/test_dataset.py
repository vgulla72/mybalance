"""F1.1 backend: imports, validation rules, sample load, summary, history, reset, templates."""

import datetime as dt
import json
import socket
from pathlib import Path

import pytest

from mybalance import dataset as D
from mybalance.db import connect
from mybalance.generator import generate
from mybalance.generator.outputs import observations_csv
from mybalance.registry import DEFAULT_PATH, load_registry

FIX = Path(__file__).resolve().parents[1] / "fixtures"
TODAY = dt.date(2026, 12, 6)


@pytest.fixture
def reg():
    return load_registry()


@pytest.fixture
def conn():
    c = connect(":memory:")
    yield c
    c.close()


@pytest.fixture
def no_network(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("network access attempted")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def test_mixed_file_reports_every_reason(conn, reg, no_network):
    rep = D.import_file(conn, reg, "mixed.csv", (FIX / "mixed.csv").read_bytes(), TODAY)
    assert (rep.rows_read, rep.rows_loaded, rep.rows_skipped) == (12, 6, 6)
    reasons = dict((k, len(v)) for k, v in rep.by_reason())
    assert reasons == {"Unknown metric": 2, "Out of range": 1, "Invalid date": 1,
                       "Not a number": 1, "Future date": 1}  # fmt: skip
    assert rep.unknown_ids() == {"caffeine_cups": 1, "stress": 1}
    assert rep.duplicates == 1  # two step readings on 2026-03-02
    steps = next(r for r in rep.per_metric if r["metric_id"] == "steps")
    assert steps["rows"] == 3 and steps["first_date"] == "2026-03-02"


def test_generator_observations_import_with_zero_skipped(conn, reg, no_network):
    data = observations_csv(generate("persona", 42, 12, TODAY)).encode()
    rep = D.import_file(conn, reg, "observations.csv", data, TODAY)
    assert rep.rows_skipped == 0 and rep.rows_loaded > 4000


@pytest.mark.parametrize(
    "data, message",
    [
        (b"", "This file is empty."),
        (b"Date,Type,Amount,Unit\n1,2,3,4\n",
         "missing the required columns date, metric_id and value. We found: Date, Type, Amount"),
        (b"{not json", "isn't valid CSV or JSON"),
        (b"\xff\xfe\x00bad", "isn't valid CSV or JSON"),
        (b'<?xml version="1.0"?><HealthData locale="en_US">', "Apple Health export"),
        (b"PK\x03\x04zipdata", "Apple Health export"),
    ],
)  # fmt: skip
def test_rejected_file_changes_nothing(conn, reg, data, message):
    D.import_file(conn, reg, "good.csv", (FIX / "mixed.csv").read_bytes(), TODAY)
    before = D.counts(conn)[0]
    with pytest.raises(D.ImportRejected) as err:
        D.import_file(conn, reg, "bad.csv", data, TODAY)
    assert message in str(err.value)
    assert D.counts(conn)[0] == before
    h = D.history(conn)[0]
    assert h["name"] == "bad.csv" and h["rows_skipped"] == "Rejected"


def test_json_and_locations_upload(conn, reg):
    rep = D.import_file(conn, reg, "t.json", D.template_json(reg).encode(), TODAY)
    assert rep.rows_skipped == 0
    loc = D.import_file(conn, reg, "where.csv", D.locations_template().encode(), TODAY)
    assert loc.kind == "locations" and loc.rows_loaded == 5


def test_load_sample_fast_and_replaces_only_sample(conn, reg, no_network):
    import time

    D.import_file(conn, reg, "mixed.csv", (FIX / "mixed.csv").read_bytes(), TODAY)
    file_rows = conn.execute("SELECT COUNT(*) FROM observation WHERE source='file'").fetchone()[0]
    t0 = time.perf_counter()
    D.load_sample(conn, reg, "persona", end=TODAY)
    assert time.perf_counter() - t0 < 5
    n1 = conn.execute("SELECT COUNT(*) FROM observation WHERE source='sample'").fetchone()[0]
    D.load_sample(conn, reg, "control", end=TODAY)
    n2 = conn.execute("SELECT COUNT(*) FROM observation WHERE source='sample'").fetchone()[0]
    assert n1 > 4000 and n2 > 4000
    assert D.has_sample(conn) == "Test: no patterns"
    assert conn.execute("SELECT COUNT(*) FROM observation WHERE source='file'").fetchone()[0] == (
        file_rows
    )
    assert D.dataset_label(conn) == "Sample · Test: no patterns + mixed.csv"


def test_summary_after_sample(conn, reg):
    assert D.summary(conn, reg).empty
    D.load_sample(conn, reg, "persona", end=TODAY)
    s = D.summary(conn, reg)
    assert s.start == TODAY - dt.timedelta(days=364) and s.end == TODAY
    assert s.metrics_with_data == s.metrics_tracked == len(reg)
    assert dict(s.locations)["seattle"] > 200
    groups = {g["Group"]: g for g in s.groups}
    assert groups["Nutrition"]["Coverage"].startswith("Sporadic")
    assert "Seattle" in groups["Nutrition"]["Coverage"]
    assert groups["Work location"]["With data"] == "1 of 1"


def test_summary_lists_groups_without_data(conn, reg):
    D.import_file(conn, reg, "mixed.csv", (FIX / "mixed.csv").read_bytes(), TODAY)
    groups = {g["Group"]: g for g in D.summary(conn, reg).groups}
    assert groups["Labs"]["With data"] == "0 of 2"
    assert groups["Labs"]["Coverage"].startswith("No data yet")
    assert groups["Work location"]["Coverage"].startswith("No data yet")


def test_history_and_clear_all(conn, reg):
    D.load_sample(conn, reg, "persona", end=TODAY)
    D.import_file(conn, reg, "mixed.csv", (FIX / "mixed.csv").read_bytes(), TODAY)
    h = D.history(conn)
    assert [x["source"] for x in h] == ["File", "Sample"]
    assert h[0]["rows_read"] == 12 and h[0]["rows_loaded"] == 6 and h[0]["rows_skipped"] == 6
    assert D.ImportReport.from_json(h[0]["report"]).rows_skipped == 6
    D.set_flag(conn, "disclaimer_ack")
    D.clear_all(conn)
    assert D.counts(conn) == (0, 0)
    assert D.summary(conn, reg).empty
    assert D.get_flag(conn, "disclaimer_ack")  # settings survive a reset


@pytest.mark.parametrize("make", ["csv", "json", "week"])
def test_templates_import_cleanly(conn, reg, make):
    data = {"csv": D.template_csv(reg), "json": D.template_json(reg),
            "week": D.sample_week_csv()}[make]  # fmt: skip
    rep = D.import_file(conn, reg, f"template.{'json' if make == 'json' else 'csv'}",
                        data.encode(), TODAY)  # fmt: skip
    assert rep.rows_skipped == 0 and rep.rows_loaded > 0
    if make == "csv":
        assert rep.rows_loaded == 2 * len(reg)


def test_new_registry_metric_appears_in_template(tmp_path):
    cfg = tmp_path / "metrics.yaml"
    cfg.write_text(DEFAULT_PATH.read_text() + (
        "  - {id: hrv, name: HRV, unit: ms, group: recovery, kind: daily, aggregation: mean,\n"
        "     meaningful_change: 5, good_direction: higher, plausible_range: {min: 5, max: 300}}\n"
    ))  # fmt: skip
    reg = load_registry(cfg)
    assert ",hrv," in D.template_csv(reg)
    assert "hrv" in json.dumps(json.loads(D.template_json(reg)))
    assert "hrv,HRV,ms" in D.metrics_reference_csv(reg)
    rep = D.import_file(connect(":memory:"), reg, "t.csv", D.template_csv(reg).encode(), TODAY)
    assert rep.rows_skipped == 0


def test_disclaimer_flag(conn):
    assert not D.get_flag(conn, "disclaimer_ack")
    D.set_flag(conn, "disclaimer_ack")
    assert D.get_flag(conn, "disclaimer_ack")
