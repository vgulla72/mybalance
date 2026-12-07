from pathlib import Path

from streamlit.testing.v1 import AppTest

HOME = Path(__file__).resolve().parents[2] / "app" / "Home.py"


def test_home_page_shows_name_and_disclaimer():
    at = AppTest.from_file(str(HOME)).run(timeout=30)
    assert not at.exception
    assert at.title[0].value == "myBalance"
    assert "not a medical device" in at.info[0].value
