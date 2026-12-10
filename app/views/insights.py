"""Insights (F2.2): the patterns that matter in your data, as plain-English cards."""

from __future__ import annotations

import html

import pandas as pd
import streamlit as st
from charts import CONFIG, insight_figure
from common import db_path, fmt_date, get_conn, get_registry, page

from mybalance import dataset
from mybalance import feed as F
from mybalance.db import connect
from mybalance.insights import engine
from mybalance.insights.settings import load_settings

TAG_COLORS = {  # text, background
    "better": ("#1E7B34", "#E6F2E9"),
    "worse": ("#B3261E", "#F9E7E6"),
    "neutral": ("#5B6672", "#EEF1F4"),
}
CSS = """
<style>
.mb-ins-top {display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:4px;}
.mb-pill {font-size:0.78rem;font-weight:600;padding:2px 9px;border-radius:10px;}
.mb-strength {font-size:0.8rem;color:#5B6672;}
.mb-ins-head {font-size:1.12rem;font-weight:600;color:#1F2933;line-height:1.35;margin:2px 0 4px;}
.mb-ins-ev {font-size:0.86rem;color:#5B6672;}
.mb-ins-rel {font-size:0.82rem;color:#5B6672;margin-top:4px;}
</style>
"""


@st.cache_data(show_spinner=False, max_entries=4)
def cached_run(path: str, version: str) -> engine.EngineResult:
    """Engine result for this database. `version` changes when data or settings change."""
    conn = connect(path)
    try:
        return engine.run(conn, get_registry())
    finally:
        conn.close()


def see_chart(card: F.Card) -> None:
    st.session_state["trend_focus"] = {
        "metric": card.metric.id,
        "range": card.chart_range(),
        "dates": list(card.insight.evidence_dates),
        "headline": card.headline,
    }
    st.switch_page(page("trends.py"))


def draw_card(card: F.Card, labels: tuple[str, str]) -> None:
    fg, bg = TAG_COLORS.get(card.direction, TAG_COLORS["neutral"])
    with st.container(border=True):
        text, chart = st.columns([1.35, 1], vertical_alignment="center")
        with text:
            st.markdown(
                "<div class='mb-ins-top'>"
                f"<span class='mb-pill' style='color:{fg};background:{bg}'>"
                f"{html.escape(card.tag)}</span>"
                f"<span class='mb-strength'>{html.escape(card.strength)}</span></div>"
                f"<div class='mb-ins-head'>{html.escape(card.headline)}</div>"
                f"<div class='mb-ins-ev'>{html.escape(card.evidence)}</div>",
                unsafe_allow_html=True,
            )
            if card.related:
                st.markdown(
                    "<div class='mb-ins-rel'>Related: "
                    f"{html.escape(' · '.join(card.related))}</div>",
                    unsafe_allow_html=True,
                )
            if card.note:
                st.caption(card.note)
        with chart:
            st.plotly_chart(insight_figure(card, labels), config=CONFIG, key=f"mini_{card.id}")
        left, right = st.columns([1, 3], vertical_alignment="top")
        if left.button("See the chart", key=f"see_{card.id}", icon=":material/show_chart:",
                       type="tertiary"):  # fmt: skip
            see_chart(card)
        with right.expander("Details"):
            rows = F.details(card.insight)
            st.dataframe(pd.DataFrame(rows, columns=["", "Value"]), hide_index=True,
                         width="stretch")  # fmt: skip


st.title("Insights")
st.markdown(CSS, unsafe_allow_html=True)

reg = get_registry()
conn = get_conn()
try:
    summary = dataset.summary(conn, reg)
    version = F.data_version(conn)
    settings = load_settings(conn)
finally:
    conn.close()

if summary.empty:
    st.info("There's no data yet. Load the sample dataset or import a file on the Data page.")
    st.page_link(page("data.py"), label="Go to Data", icon=":material/database:")
    st.stop()

assert summary.start is not None and summary.end is not None
st.markdown(
    f"Based on {summary.days_with_data:,} days, {fmt_date(summary.start)} to "
    f"{fmt_date(summary.end)}. Each pattern compares you with yourself."
)

if summary.span_days < F.MIN_HISTORY_DAYS:
    st.info(
        f"Insights need about 6 to 8 weeks of data, you have {summary.span_days} "
        f"day{'s' if summary.span_days != 1 else ''}. Keep logging and check back."
    )
    st.stop()

with st.spinner("Looking for patterns…"):
    result = cached_run(db_path(), version)
cards = F.build_cards(result.insights, result.candidates, reg, settings, summary.end)

if not cards:
    st.success(
        "Nothing stands out right now, which is good news. Your numbers look steady across "
        "weekdays, schedules and places."
    )
    st.stop()

choice = st.segmented_control(
    "Show", F.FILTERS, default="All", key="ins_filter", label_visibility="collapsed"
)
shown = F.filter_cards(cards, choice or "All")
if not shown:
    st.info(f"No {choice.lower() if choice else ''} insights right now.")
    st.stop()

top, rest = shown[: F.TOP_N], shown[F.TOP_N :]
for card in top:
    draw_card(card, F.compare_labels(card.insight, settings))

if rest:
    more = st.session_state.get("ins_more", False)
    if more:
        for card in rest:
            draw_card(card, F.compare_labels(card.insight, settings))
        if st.button("Show fewer", key="ins_fewer"):
            st.session_state["ins_more"] = False
            st.rerun()
    elif st.button(f"Show {len(rest)} more", key="ins_show_more"):
        st.session_state["ins_more"] = True
        st.rerun()

st.caption(
    f"{len(cards)} pattern{'s' if len(cards) != 1 else ''} out of {result.n_tests:,} checked. "
    "Evidence is adjusted for checking many things at once. myBalance helps you notice "
    "patterns. It is not medical advice."
)
