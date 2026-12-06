"""Home: data status and the next step."""

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from common import COLORS, fmt_date, fmt_when, get_conn, get_registry, page

from mybalance import dataset

conn = get_conn()
s = dataset.summary(conn, get_registry())
conn.close()
if st.session_state.pop("cleared", False):
    st.toast("All data cleared")


def go_data(tab: str) -> None:
    st.session_state["data_tab"] = tab
    st.switch_page(page("data.py"))


if s.empty:
    st.title("See how your work week shapes your health")
    st.write(
        "myBalance puts your sleep, heart, activity, nutrition and lab numbers next to your "
        "calendar, then shows you the patterns. Start with a realistic sample year, or bring "
        "your own data."
    )
    left, right = st.columns(2)
    with left.container(border=True):
        st.subheader("Explore with sample data")
        st.write("12 months for a busy professional, with known patterns to find. "
                 "Loads in a few seconds.")  # fmt: skip
        if st.button("Load sample data", type="primary", key="home_load_sample"):
            go_data("Load sample")
    with right.container(border=True):
        st.subheader("Import my data")
        st.write("Upload a CSV or JSON file in the myBalance format. Apple Health and calendar "
                 "imports come later.")  # fmt: skip
        if st.button("Import my data", key="home_import"):
            go_data("Import file")
        reg = get_registry()
        st.download_button("Download CSV template", dataset.template_csv(reg),
                           file_name="mybalance_template.csv", mime="text/csv",
                           type="tertiary", key="home_template")  # fmt: skip
    st.info("No data loaded yet. Your data never leaves this computer.")
    st.stop()

st.title("Home")
st.write("Your data is loaded. Here is what myBalance has to work with.")
with st.container(border=True):
    c1, c2, c3, c4 = st.columns([1.8, 0.9, 1, 1.3])
    c1.metric("Date range", f"{fmt_date(s.start)} to {fmt_date(s.end)}")
    c2.metric("Days of data", f"{s.days_with_data:,}")
    c2.caption(f"of {s.span_days:,} days")
    c3.metric("Metrics with data", s.metrics_with_data)
    c3.caption(f"of {s.metrics_tracked} tracked")
    c4.metric("Last import", fmt_when(s.last_import))
    c4.caption(s.last_import_label or "")

if s.locations:
    st.subheader("Where you worked")
    order = [x for x in ("seattle", "korea", "india", "travel") if x in dict(s.locations)]
    order += [x for x, _ in s.locations if x not in order]
    counts = dict(s.locations)
    fig = go.Figure()
    for loc in order:
        label = "Travel" if loc == "travel" else loc.capitalize()
        fig.add_bar(
            x=[counts[loc]], y=[""], orientation="h", name=label,
            marker_color=COLORS.get(loc, "#E6EAEE"), marker_line_color="#DDE2E7",
            text=f"{label} · {counts[loc]} days" if loc != "travel" else f"{counts[loc]}",
            textposition="inside", insidetextanchor="middle", textfont_color="#1F2933",
            hovertemplate=f"{label}: %{{x}} days<extra></extra>",
        )  # fmt: skip
    fig.update_layout(
        barmode="stack", height=70, margin=dict(l=0, r=0, t=0, b=0), showlegend=False,
        xaxis=dict(visible=False, range=[0, sum(counts.values())]), yaxis=dict(visible=False),
        plot_bgcolor="white",
    )  # fmt: skip
    st.plotly_chart(fig, config={"displayModeBar": False})
    st.caption(
        "Meetings run on Korea hours (8 AM to 6:30 PM KST). Meeting times are shown in the local "
        "time of wherever you were that day. Grey = travel days."
    )

st.subheader("What's in your data")
st.table(pd.DataFrame(s.groups).set_index("Group"))

with st.container(border=True):
    st.markdown("**Next: see your trends**")
    st.write("Every metric against your own baseline, with meeting load in the background.")
    if st.button("Open Trends", type="primary"):
        st.switch_page(page("trends.py"))
st.page_link(page("data.py"), label="Want to start over or bring another file? Go to Data.")
