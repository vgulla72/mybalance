import json

import pytest

from mybalance import contract
from mybalance.db import connect
from mybalance.registry import load_registry
from mybalance.store import get_daily


@pytest.fixture
def reg():
    return load_registry()


CSV = """date,metric_id,value,source
2026-03-02,steps,4000,
2026-03-02,steps,3000,apple_health
2026-03-02,first_start,08:30,
2026-03-02,hba1c,5.4,
2026-03-02,steps,-5,
2026-03-02,mood,7,
03/02/2026,steps,100,
2026-03-02,resting_hr,abc,
2026-03-02,resting_hr,,
2026-03-02,first_start,8.30pm,
"""


def test_csv_loads_good_rows_and_explains_skips(reg):
    res = contract.parse_csv(CSV, reg)
    assert res.rows_read == 10 and res.rows_loaded == 4
    reasons = [s["reason"] for s in res.skipped]
    assert reasons[0].startswith("out of range: -5 not in 0 to 100000 steps")
    assert "unknown metric: mood" in reasons
    assert any(r.startswith("bad date") for r in reasons)
    assert any("expected a number" in r for r in reasons)
    assert "missing value" in reasons
    assert any("expected HH:MM" in r for r in reasons)
    assert res.skipped[0]["row"] == 6
    assert res.observations_by_source["csv"][1].value == 8 * 60 + 30
    assert {"csv", "apple_health"} == set(res.observations_by_source)


def test_csv_missing_header_column(reg):
    with pytest.raises(ValueError, match="missing column"):
        contract.parse_csv("date,value\n2026-03-02,1\n", reg)


def test_json_contract(reg):
    doc = {
        "observations": [
            {"date": "2026-03-02", "metric_id": "protein", "value": 40},
            {"date": "2026-03-02", "metric_id": "protein", "value": 30},
            {"date": "2026-03-02", "metric_id": "last_end", "value": "18:15"},
            "junk",
        ]
    }
    res = contract.parse_json(json.dumps(doc), reg)
    assert res.rows_read == 4 and res.rows_loaded == 3 and len(res.skipped) == 1


def test_json_bad_shape(reg):
    with pytest.raises(ValueError, match="observations"):
        contract.parse_json("[]", reg)


def test_load_writes_import_log_and_data(reg):
    conn = connect(":memory:")
    res = contract.parse_csv(CSV, reg)
    import_id = contract.load(conn, res, "csv", "my.csv")
    row = conn.execute(
        "SELECT source, file_name, rows_read, rows_loaded, rows_skipped, report_json "
        "FROM import_log WHERE id=?",
        (import_id,),
    ).fetchone()
    assert row[:5] == ("csv", "my.csv", 10, 4, 6)
    assert json.loads(row[5])["skipped_by_reason"]["unknown metric"] == 1
    # apple_health (3000) outranks csv (4000)
    assert get_daily(conn, reg, ["steps"]).iloc[0]["steps"] == 3000
