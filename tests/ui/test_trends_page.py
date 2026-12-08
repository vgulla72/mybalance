"""F1.2 Trends page flows with Streamlit AppTest."""

import datetime as dt

import pytest
from test_home import ack, start, texts

from mybalance import dataset
from mybalance.db import connect, migrate, sync_registry
from mybalance.registry import load_registry


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = tmp_path / "ui.sqlite"
    monkeypatch.setenv("MYBALANCE_DB", str(path))
    return path


def seed(db, scenario="persona"):
    reg = load_registry()
    c = connect(db)
    migrate(c)
    sync_registry(c, reg)
    dataset.load_sample(c, reg, scenario)
    c.close()
    ack(db)


def charts(at):
    return at.get("plotly_chart")


def test_no_data_points_to_data_page(db):
    ack(db)
    at = start("views/trends.py")
    assert at.title[0].value == "Trends"
    assert at.info[0].value.startswith("There's no data to chart yet.")
    assert not charts(at)


def test_persona_shows_all_groups_default_3m(db):
    seed(db)
    at = start("views/trends.py")
    assert not at.exception
    assert [e.label for e in at.expander] == [
        "Recovery", "Activity", "Vitals", "Labs", "Nutrition", "Work context",
    ]  # fmt: skip
    seg = at.get("button_group")[0]
    assert seg.value == "3M"
    assert len(charts(at)) == 24
    body = texts(at)
    assert "Logged on" in body and "averages use logged days only" in body
    assert "7-day average" in body


@pytest.mark.parametrize("key", ["1W", "1M", "1Y"])
def test_range_switch_redraws(db, key):
    seed(db)
    at = start("views/trends.py")
    at.get("button_group")[0].set_value(key).run()
    assert not at.exception, at.exception
    if key == "1W":
        assert "No data in this period" in texts(at)  # labs are every few months
    else:
        assert charts(at)


def test_locations_toggle_and_tooltip(db):
    seed(db)
    at = start("views/trends.py")
    import json

    def fig(i=0):
        return json.loads(charts(at)[i].proto.spec)

    on = fig()
    shapes_on = len(on["layout"].get("shapes", []))
    assert shapes_on > 0
    hover = on["data"][-1]["customdata"]
    assert any("Meetings" in h for h in hover)
    assert any(name in h for h in hover for name in ("Seattle", "Korea", "India"))
    at.toggle(key="show_locations").set_value(False).run()
    assert len(fig()["layout"].get("shapes", [])) < shapes_on


def test_short_history_caption(db):
    reg = load_registry()
    c = connect(db)
    migrate(c)
    sync_registry(c, reg)
    today = dt.date.today()
    rows = "date,metric_id,value\n" + "".join(
        f"{today - dt.timedelta(days=d)},sleep_score,{75 + d % 3}\n" for d in range(10)
    )
    dataset.import_file(c, reg, "short.csv", rows.encode())
    c.close()
    ack(db)
    at = start("views/trends.py")
    assert "Baseline needs 2+ weeks of data. Showing 10 days so far." in texts(at)
