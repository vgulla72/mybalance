"""F2.2 Insights page flows with Streamlit AppTest."""

import datetime as dt

import pytest
from test_home import ack, start, texts

from mybalance import dataset
from mybalance import feed as F
from mybalance.db import connect, migrate, sync_registry
from mybalance.insights import engine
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


def headlines(at):
    return [m.value for m in at.markdown if "class='mb-ins-head'" in str(m.value)]


def see_buttons(at):
    return [b for b in at.button if b.label == "See the chart"]


def test_no_data_points_to_data_page(db):
    ack(db)
    at = start("views/insights.py")
    assert at.title[0].value == "Insights"
    assert at.info[0].value.startswith("There's no data yet.")


def test_short_history_message(db):
    ack(db)
    c = connect(db)
    end = dt.date.today()
    rows = "\n".join(f"{end - dt.timedelta(days=i)},steps,{8000 + i}," for i in range(20))
    dataset.import_file(
        c, load_registry(), "short.csv", f"date,metric_id,value,source\n{rows}\n".encode()
    )
    c.close()
    at = start("views/insights.py")
    assert "Insights need about 6 to 8 weeks of data, you have 20 days." in texts(at)
    assert not headlines(at)


def test_no_insights_state(db, monkeypatch):
    seed(db, "control")
    monkeypatch.setattr(engine, "run", lambda conn, reg, *a, **k: engine.EngineResult([], [], 9))
    at = start("views/insights.py")
    assert "Nothing stands out right now, which is good news." in texts(at)


def test_persona_top5_cards_and_show_more(db):
    seed(db)
    at = start("views/insights.py")
    assert "Based on 365 days," in texts(at)
    heads = headlines(at)
    assert len(heads) == F.TOP_N
    assert len(see_buttons(at)) == F.TOP_N
    assert len(at.get("plotly_chart")) == F.TOP_N
    assert "Reference range, not a diagnosis." in texts(at)  # HbA1c lab card in top 5
    more = next(b for b in at.button if b.label.startswith("Show ") and b.label.endswith("more"))
    n_more = int(more.label.split()[1])
    more.click().run()
    assert len(headlines(at)) == F.TOP_N + n_more


def test_filter_shows_only_that_type(db):
    seed(db)
    at = start("views/insights.py")
    at.get("button_group")[0].set_value("Day of week").run()
    heads = headlines(at)
    assert heads and all("days" in h for h in heads)
    assert "Day of week" in texts(at)


def test_see_the_chart_opens_trends_focused(db):
    seed(db)
    at = start("views/insights.py")
    see_buttons(at)[1].click().run()  # Korea steps (location → 1Y)
    assert not at.exception, at.exception
    focus = at.session_state["trend_focus"]
    assert focus["metric"] == "steps" and focus["range"] == "1Y" and focus["dates"]
    # AppTest does not follow switch_page; open Trends with the same session state
    at.switch_page("views/trends.py").run()
    assert at.title[0].value == "Trends"
    assert at.get("button_group")[0].value == "1Y"
    assert len(at.get("plotly_chart")) == 1
    assert "From Insights: You walk" in texts(at)
    next(b for b in at.button if b.label == "Show all metrics").click().run()
    assert len(at.get("plotly_chart")) == 24
