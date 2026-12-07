"""myBalance Streamlit entry point. Run with: streamlit run app/Home.py"""

import streamlit as st

from mybalance import APP_NAME, DISCLAIMER, __version__

st.set_page_config(page_title=APP_NAME, page_icon="⚖️", layout="wide")

st.title(APP_NAME)
st.write("Hello myBalance. Your health, schedule and food data in one place.")
st.info(DISCLAIMER)
st.caption(f"Version {__version__}")
