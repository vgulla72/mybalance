"""Trends (F1.2): every metric against your own baseline, with work location behind it."""

from __future__ import annotations

import html

import streamlit as st
from charts import CONFIG, LOCATION_COLORS, location_name, trend_figure
from common import get_conn, get_registry, page

from mybalance import trends as T

GREEN, RED, GREY = "#1E7B34", "#B3261E", "#5B6672"
CARD_CSS = """
<style>
.mb-card-head {display:flex;justify-content:space-between;align-items:flex-start;gap:12px;}
.mb-card-name {font-weight:600;font-size:1.02rem;color:#1F2933;line-height:1.3;}
.mb-card-sub {font-size:0.82rem;color:#5B6672;}
.mb-card-val {font-size:1.55rem;color:#1F2933;text-align:right;line-height:1.2;}
.mb-card-chg {font-size:0.82rem;text-align:right;font-weight:600;white-space:nowrap;}
.mb-legend {display:flex;gap:18px;align-items:center;justify-content:flex-end;flex-wrap:wrap;
  font-size:0.9rem;color:#1F2933;}
.mb-legend span.bar {display:inline-block;width:22px;height:8px;border-radius:2px;
  margin-right:6px;vertical-align:middle;}
.mb-key {display:flex;gap:22px;flex-wrap:wrap;font-size:0.8rem;color:#5B6672;margin:2px 0 6px;}
.mb-key i {display:inline-block;vertical-align:middle;margin-right:5px;}
div[data-testid="stExpander"] summary p {font-size:1.15rem;font-weight:600;color:#1F2933;}
.mb-empty {background:#F6F7F9;border-radius:6px;height:150px;display:flex;align-items:center;
  justify-content:center;color:#5B6672;font-size:0.92rem;text-align:center;padding:0 16px;}
</style>
"""


def card_header(t: T.MetricTrend) -> str:
    m = t.metric
    unit = "local time" if m.value_type == "time" else m.unit
    if not t.has_data:
        sub = f"{unit} · 7-day average" if m.kind != "sparse" else f"{unit} · latest reading"
        value = "<div class='mb-card-chg' style='font-size:1.05rem;color:#5B6672;"
        value += "font-weight:400'>No data in this period</div>"
        return _head(m.name, sub, value)
    if m.kind == "sparse":
        sub = f"{unit} · latest reading"
        when = t.headline_date.strftime("%b %-d") if t.headline_date else ""
        chg = f"<div class='mb-card-chg' style='color:{GREY}'>latest, {when}</div>"
    else:
        sub = f"{unit} · 7-day average"
        chg = change_html(t)
    value = f"<div class='mb-card-val'>{T.fmt_value(m, t.headline)}</div>{chg}"
    return _head(m.name, sub, value)


def change_html(t: T.MetricTrend) -> str:
    c = t.change
    if c is None:
        what = "logged days" if t.sparse_logged else "data"
        return f"<div class='mb-card-chg' style='color:{GREY}'>not enough {what} for a change</div>"
    color = {"better": GREEN, "worse": RED}.get(c.status, GREY)
    arrow = c.arrow if abs(c.delta) >= t.metric.meaningful_change else "–"
    text = f"{arrow} {T.fmt_delta(t.metric, c.delta)} vs prior week"
    return f"<div class='mb-card-chg' style='color:{color}'>{text}</div>"


def _head(name: str, sub: str, right: str) -> str:
    return (
        "<div class='mb-card-head'><div>"
        f"<div class='mb-card-name'>{html.escape(name)}</div>"
        f"<div class='mb-card-sub'>{html.escape(sub)}</div></div>"
        f"<div>{right}</div></div>"
    )


def caption(t: T.MetricTrend) -> str | None:
    m = t.metric
    if not t.has_data:
        return None
    if t.short_history and m.kind == "daily":
        return (
            f"Baseline needs 2+ weeks of data. Showing {t.history_days} "
            f"day{'s' if t.history_days != 1 else ''} so far."
        )
    if t.sparse_logged:
        pct = round(t.coverage * 100)
        return f"Logged on {pct}% of days in this period · averages use logged days only"
    if m.kind == "sparse":
        n = int(t.values.notna().sum())
        return f"{n} reading{'s' if n != 1 else ''} in this period"
    if m.value_type == "time":
        return "Local time where you were that day."
    return None


def legend_html() -> str:
    items = "".join(
        f"<span><span class='bar' style='background:{c}'></span>{location_name(k)}</span>"
        for k, c in LOCATION_COLORS.items()
    )
    return f"<div class='mb-legend'>{items}</div>"


KEY_HTML = (
    "<div class='mb-key'>"
    "<span><i style='width:20px;height:3px;background:#1F5FAD'></i>7-day average</span>"
    "<span><i style='width:6px;height:6px;border-radius:3px;background:#8FAEDA'></i>"
    "daily value</span>"
    "<span><i style='width:20px;height:10px;background:rgba(31,95,173,0.15)'></i>"
    "your baseline (prior 90 days, ±1 sd)</span>"
    "<span><i style='width:16px;height:10px;border:1px dashed #5B6672'></i>"
    "reference range</span>"
    "<span><i style='width:10px;height:10px;background:#C05A12;opacity:.75'></i>"
    "work context</span>"
    "</div>"
)


st.title("Trends")
st.markdown("Every metric against your own baseline. Shaded bands show where you were working.")
st.markdown(CARD_CSS, unsafe_allow_html=True)

conn = get_conn()
try:
    reg = get_registry()
    has_data = T.data_end(conn) is not None
    if not has_data:
        st.info(
            "There's no data to chart yet. Load the sample dataset or import a file on the "
            "Data page."
        )
        st.page_link(page("data.py"), label="Go to Data", icon=":material/database:")
        st.stop()

    focus = st.session_state.get("trend_focus")
    if focus and not focus.get("applied"):
        st.session_state["range"] = focus["range"]  # open on the range that shows it best
        focus["applied"] = True
    with st.container(border=True):
        left, right = st.columns([1, 2], vertical_alignment="center")
        with left:
            choice = st.segmented_control(
                "Range",
                list(T.RANGES),
                default=T.DEFAULT_RANGE,
                key="range",
                label_visibility="collapsed",
            )
        with right:
            leg, tog = st.columns([3, 1.2], vertical_alignment="center")
            leg.markdown(legend_html(), unsafe_allow_html=True)
            show_locations = tog.toggle("Show locations", value=True, key="show_locations")
    range_key = choice or T.DEFAULT_RANGE
    st.markdown(KEY_HTML, unsafe_allow_html=True)

    with st.spinner(f"Drawing {len(reg)} charts…"):
        data = T.load(conn, reg, range_key)
finally:
    conn.close()

assert data is not None


def draw_card(t: T.MetricTrend, highlight: list[str] | None = None) -> None:
    with st.container(border=True):
        st.markdown(card_header(t), unsafe_allow_html=True)
        if not t.has_data:
            hint = (
                "Try 1Y or import a food log."
                if t.metric.group == "nutrition"
                else "Try a longer range."
            )
            st.markdown(
                f"<div class='mb-empty'>No data in this period. {hint}</div>",
                unsafe_allow_html=True,
            )
        else:
            fig = trend_figure(t, data.locations, data.context, show_locations, highlight)
            st.plotly_chart(fig, config=CONFIG, key=f"chart_{t.metric.id}")
        note = caption(t)
        if note:
            st.caption(note)


if focus:
    focused = [t for t in data.trends if t.metric.id == focus["metric"]]
    st.info(f"From Insights: {focus['headline']} The days it's about are circled in orange.")
    if st.button("Show all metrics", key="clear_focus"):
        del st.session_state["trend_focus"]
        st.rerun()
    if focused:
        draw_card(focused[0], focus.get("dates"))
    st.stop()

for label, items in data.groups():
    with st.expander(label, expanded=True):
        cols = st.columns(2)
        for i, t in enumerate(items):
            with cols[i % 2]:
                draw_card(t)
