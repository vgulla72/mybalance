"""myBalance Streamlit entry point. Run from the repo root with: streamlit run app/Home.py"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = Path(__file__).resolve().parent
for p in (str(ROOT), str(APP)):
    if p not in sys.path:
        sys.path.insert(0, p)

import streamlit as st  # noqa: E402
from common import shell  # noqa: E402

from mybalance import APP_NAME  # noqa: E402

st.set_page_config(page_title=APP_NAME, page_icon="⚖️", layout="wide")

V = APP / "views"
pages = {
    "Overview": [st.Page(V / "home.py", title="Home", icon=":material/home:", default=True)],
    "Explore": [
        st.Page(V / "trends.py", title="Trends · soon", icon=":material/show_chart:"),
        st.Page(V / "insights.py", title="Insights · soon", icon=":material/lightbulb:"),
    ],
    "Act": [st.Page(V / "suggestions.py", title="Suggestions · soon", icon=":material/flag:")],
    "Manage": [st.Page(V / "data.py", title="Data", icon=":material/database:")],
}
nav = st.navigation(pages)
shell()
nav.run()
