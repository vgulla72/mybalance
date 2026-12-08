"""F1.1 UI flows with Streamlit AppTest, each on its own temporary database."""

import sqlite3
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[2]
HOME = str(ROOT / "app" / "Home.py")
FIX = ROOT / "tests" / "fixtures"
TIMEOUT = 60


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = tmp_path / "ui.sqlite"
    monkeypatch.setenv("MYBALANCE_DB", str(path))
    return path


def ack(db):
    from mybalance.dataset import set_flag
    from mybalance.db import connect

    c = connect(db)
    set_flag(c, "disclaimer_ack")
    c.close()


def start(page=None):
    at = AppTest.from_file(HOME, default_timeout=TIMEOUT).run()
    if page:
        at.switch_page(page).run()
    assert not at.exception, at.exception
    return at


def texts(at):
    out = []
    for kind in ("markdown", "caption", "info", "success", "warning", "error", "title",
                 "subheader"):  # fmt: skip
        out += [str(e.value) for e in getattr(at, kind)]
    return "\n".join(out)


def test_first_run_shows_empty_home_and_disclaimer(db):
    at = start()
    assert at.title[0].value == "See how your work week shapes your health"
    assert "Your data is stored only on this computer." in texts(at)
    assert "It is not medical advice." in texts(at)
    btn = next(b for b in at.button if b.label == "I understand")
    btn.click().run()
    assert "Your data is stored only on this computer." not in texts(at)
    assert sqlite3.connect(db).execute(
        "SELECT value FROM settings WHERE key='disclaimer_ack'"
    ).fetchone() == ("true",)


def test_load_sample_then_home_shows_loaded_state(db):
    ack(db)
    at = start("views/data.py")
    at.button(key="load_sample").click().run()
    assert not at.exception
    assert any("Loaded Sample professional" in s.value for s in at.success)
    at.switch_page("views/home.py").run()
    assert at.title[0].value == "Home"
    labels = [m.label for m in at.metric]
    assert labels == ["Date range", "Days of data", "Metrics with data", "Last import"]
    assert at.metric[2].value == "24"
    assert "Where you worked" in texts(at)
    assert "Sample professional (Seattle / Korea / India)" in texts(at)


def test_reloading_sample_asks_to_replace(db):
    ack(db)
    at = start("views/data.py")
    at.button(key="load_sample").click().run()
    at.run()
    assert any("already have sample data" in w.value for w in at.warning)
    assert not at.radio, "test datasets stay hidden by default"
    at.toggle[0].set_value(True).run()
    at.radio(key="scenario").set_value("control").run()
    at.button(key="load_sample").click().run()
    replace = [b for b in at.button if b.label == "Replace"]
    assert replace, "expected the replace dialog"
    replace[0].click().run()
    assert any("Loaded Test: no patterns" in s.value for s in at.success)


def upload(at, name):
    data = (FIX / name).read_bytes()
    at.file_uploader(key="upload").upload(name, data, "text/csv").run()
    at.button(key="do_import").click().run()
    assert not at.exception, at.exception
    return at


def test_import_mixed_file_shows_report(db):
    ack(db)
    at = upload(start("views/data.py"), "mixed.csv")
    assert any("6 of 12 rows loaded; 6 skipped" in w.value for w in at.warning)
    assert [m.value for m in at.metric[:3]] == ["12", "6", "6"]
    labels = [e.label for e in at.expander]
    for reason in ("Unknown metric · 2 rows", "Out of range · 1 rows", "Invalid date · 1 rows",
                   "Not a number · 1 rows", "Future date · 1 rows"):  # fmt: skip
        assert reason in labels
    assert "`caffeine_cups` (1 rows)" in texts(at)


def test_malformed_file_rejected_without_changes(db):
    ack(db)
    at = upload(start("views/data.py"), "mixed.csv")
    before = sqlite3.connect(db).execute("SELECT COUNT(*) FROM observation").fetchone()[0]
    at = upload(at, "malformed.csv")
    err = at.error[0].value
    assert "We couldn't import malformed.csv" in err
    assert "Nothing was imported, and your existing data was not changed." in err
    after = sqlite3.connect(db).execute("SELECT COUNT(*) FROM observation").fetchone()[0]
    assert before == after > 0


def test_history_lists_imports_and_clear_all_needs_typed_confirmation(db):
    ack(db)
    at = start("views/data.py")
    at.button(key="load_sample").click().run()
    at = upload(at, "mixed.csv")
    at = upload(at, "malformed.csv")
    df = at.dataframe(key="history").value
    assert list(df["Source"]) == ["File", "File", "Sample"]
    assert list(df["Skipped"])[:2] == ["Rejected", "6"]
    at.button(key="clear_all").click().run()
    delete = next(b for b in at.button if b.label == "Delete everything")
    assert delete.disabled
    at.text_input[0].set_value("delete").run()
    assert next(b for b in at.button if b.label == "Delete everything").disabled
    at.text_input[0].set_value("DELETE").run()
    next(b for b in at.button if b.label == "Delete everything").click().run()
    assert sqlite3.connect(db).execute("SELECT COUNT(*) FROM observation").fetchone()[0] == 0
    at = start()
    assert at.title[0].value == "See how your work week shapes your health"


def test_coming_soon_pages(db):
    ack(db)
    for p, title in (("views/trends.py", "Trends"), ("views/insights.py", "Insights"),
                     ("views/suggestions.py", "Suggestions")):  # fmt: skip
        at = start(p)
        assert at.title[0].value == title
        assert at.info[0].value.startswith("Coming soon.")


def test_template_downloads_present(db):
    ack(db)
    at = start("views/data.py")
    labels = [b.label for b in at.get("download_button")]
    for label in ("Download CSV template", "JSON", "Locations", "Metrics reference", "Sample week"):
        assert label in labels
