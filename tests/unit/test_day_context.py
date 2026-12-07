import datetime as dt

import pytest

from mybalance import contract
from mybalance.db import connect
from mybalance.store import DayContext, add_day_context, get_day_context

CSV = """date,location,timezone
2026-03-01,seattle,America/Los_Angeles
2026-03-02,travel,Asia/Seoul
2026-03-03,korea,Asia/Seoul
2026-03-03,korea,Asia/Seoul
2026-03-04,Korea!,Asia/Seoul
2026-03-05,india,Asia/Mumbai_Nowhere
03/06/2026,india,Asia/Kolkata
"""


def test_parse_locations_validates_rows():
    res = contract.parse_locations_csv(CSV)
    assert res.rows_read == 7 and len(res.days) == 3
    reasons = " | ".join(s["reason"] for s in res.skipped)
    for expected in ("duplicate date", "bad location", "unknown timezone", "bad date"):
        assert expected in reasons


def test_locations_header_required():
    with pytest.raises(ValueError, match="missing column"):
        contract.parse_locations_csv("date,location\n")


def test_load_and_read_day_context_with_priority():
    conn = connect(":memory:")
    contract.load_locations(conn, contract.parse_locations_csv(CSV), "sample", "locations.csv")
    add_day_context(conn, [DayContext(dt.date(2026, 3, 1), "india", "Asia/Kolkata")], "manual")
    df = get_day_context(conn)
    assert df.loc["2026-03-01", "location"] == "india"  # manual beats sample
    assert df.loc["2026-03-03", "timezone"] == "Asia/Seoul"
    assert len(get_day_context(conn, start=dt.date(2026, 3, 2))) == 2


def test_reimport_replaces():
    conn = connect(":memory:")
    d = dt.date(2026, 3, 1)
    add_day_context(conn, [DayContext(d, "seattle", "America/Los_Angeles")], "sample")
    add_day_context(conn, [DayContext(d, "korea", "Asia/Seoul")], "sample")
    assert get_day_context(conn).loc["2026-03-01", "location"] == "korea"


def test_get_context_includes_location_and_timezone():
    from mybalance.registry import load_registry
    from mybalance.store import Observation, add_observations, get_context

    conn = connect(":memory:")
    d = dt.date(2026, 3, 1)
    add_observations(conn, [Observation(d, "meetings_count", 4)], "sample")
    add_day_context(conn, [DayContext(d, "seattle", "America/Los_Angeles")], "sample")
    df = get_context(conn, load_registry())
    assert df.loc["2026-03-01", "meetings_count"] == 4
    assert df.loc["2026-03-01", "location"] == "seattle"
