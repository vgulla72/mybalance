"""Shared app pieces: database connection, sidebar footer, first-run disclaimer, formatting."""

from __future__ import annotations

import datetime as dt
import os
import sqlite3
from pathlib import Path

import streamlit as st

from mybalance import dataset
from mybalance.db import DEFAULT_DB, connect, sync_registry
from mybalance.registry import Registry, load_registry

DISCLAIMER_SHORT = "myBalance helps you notice patterns. It is not medical advice."
DISCLAIMER_FLAG = "disclaimer_ack"
VIEWS = Path(__file__).resolve().parent / "views"
COLORS = {"seattle": "#DCE7F5", "korea": "#E9E3F4", "india": "#F5ECDD", "travel": "#E6EAEE"}
CSS = """
<style>
div[data-testid="stSidebarUserContent"] .mb-footer {color:#5B6672;font-size:0.85rem;}
div[data-testid="stVerticalBlockBorderWrapper"] {border-radius: 8px;}
div[data-testid="stMetricValue"] {font-size: 1.6rem;}
</style>
"""


def db_path() -> str:
    return os.environ.get("MYBALANCE_DB", str(DEFAULT_DB))


def get_conn() -> sqlite3.Connection:
    """A fresh connection per script run (SQLite is local and cheap to open)."""
    conn = connect(db_path())
    return conn


@st.cache_resource
def get_registry() -> Registry:
    return load_registry()


def page(name: str) -> str:
    return str(VIEWS / name)


def shell() -> None:
    """Runs on every page: CSS, sidebar footer, first-run disclaimer."""
    st.markdown(CSS, unsafe_allow_html=True)
    conn = get_conn()
    try:
        sync_registry(conn, get_registry())
        label = dataset.dataset_label(conn)
        acked = dataset.get_flag(conn, DISCLAIMER_FLAG)
    finally:
        conn.close()
    with st.sidebar:
        st.caption(f"**Dataset:** {label}")
        st.caption(DISCLAIMER_SHORT)
    if not acked:
        disclaimer_dialog()


@st.dialog("Before you start", dismissible=False)
def disclaimer_dialog() -> None:
    st.write(
        "myBalance helps you notice patterns between your schedule and your health numbers. "
        "It does not diagnose or treat anything, and its suggestions are small habits, not "
        "medical advice."
    )
    st.write("Talk to your doctor about your lab values and any health concerns.")
    st.write("Your data is stored only on this computer.")
    if st.button("I understand", type="primary"):
        conn = get_conn()
        dataset.set_flag(conn, DISCLAIMER_FLAG)
        conn.close()
        st.rerun()


def fmt_date(d: dt.date | None) -> str:
    return "" if d is None else f"{d:%b} {d.day}, {d.year}"


def fmt_when(t: dt.datetime | None) -> str:
    if t is None:
        return "–"
    today = dt.date.today()
    clock = t.strftime("%I:%M %p").lstrip("0")
    if t.date() == today:
        return f"Today, {clock}"
    if t.date() == today - dt.timedelta(days=1):
        return f"Yesterday, {clock}"
    return f"{fmt_date(t.date())}, {clock}"


def coming_soon(title: str, promise: str) -> None:
    st.title(title)
    st.info(f"Coming soon. {promise}")
    st.page_link(page("home.py"), label="Meanwhile, check what's loaded on Home", icon="🏠")
