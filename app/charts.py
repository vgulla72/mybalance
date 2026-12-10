"""Plotly figures for the Trends page (F1.2). One helper; the chart kind comes from the registry."""

from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go

from mybalance.feed import num
from mybalance.trends import MetricTrend, fmt_time, fmt_value, location_runs

BLUE = "#1F5FAD"
DOT = "#8FAEDA"
ORANGE = "#C05A12"
BAND = "rgba(31,95,173,0.10)"
GRID = "#EEF1F4"
LOCATION_COLORS = {
    "seattle": "#DCE7F5",
    "korea": "#E9E3F4",
    "india": "#F5ECDD",
    "travel": "#E6EAEE",
}
CONFIG = {"displayModeBar": False, "scrollZoom": False}


def location_name(loc: str) -> str:
    return {"seattle": "Seattle", "korea": "Korea", "india": "India", "travel": "Travel"}.get(
        loc, loc.title() if loc else "Location unknown"
    )


def _hover_text(t: MetricTrend, locations: pd.Series, context: pd.DataFrame) -> list[str]:
    m = t.metric
    out = []
    for day in t.days:
        v = t.values.get(day)
        loc = location_name(str(locations.get(day, "")))
        lines = [f"<b>{loc}</b>"]
        if pd.notna(v):
            line = f"{m.name} <b>{fmt_value(m, float(v))}</b>"
            r = t.rolling.get(day)
            if m.kind != "sparse" and pd.notna(r):
                line += f" · 7-day avg {fmt_value(m, float(r))}"
            lines.append(line)
        else:
            lines.append(f"{m.name}: not logged")
        if m.kind == "daily" and not context.empty:
            row = context.loc[day]
            hours = row.get("meeting_hours")
            fs, le = row.get("first_start"), row.get("last_end")
            if pd.notna(hours) and hours > 0:
                work = f"Meetings {hours:.1f} h"
                if pd.notna(fs) and pd.notna(le):
                    work += f" · {fmt_time(fs)} to {fmt_time(le)}"
            else:
                work = "No meetings"
            lines.append(f"<span style='color:{ORANGE}'>{work}</span>")
        out.append("<br>".join(lines))
    return out


def _time_axis(lo: float, hi: float) -> dict:
    """Ticks every 4 hours for time-of-day metrics, labelled 12a 4a 8a 12p 4p 8p."""
    start = int(lo // 240) * 240
    ticks = list(range(start, int(hi) + 241, 240))

    def label(v: int) -> str:
        h = (v // 60) % 24
        return f"{(h % 12) or 12}{'a' if h < 12 else 'p'}"

    return {"tickvals": ticks, "ticktext": [label(v) for v in ticks]}


def trend_figure(
    t: MetricTrend,
    locations: pd.Series,
    context: pd.DataFrame,
    show_locations: bool,
    highlight: list[str] | None = None,
) -> go.Figure:
    m = t.metric
    x = t.days
    fig = go.Figure()
    vals = t.values
    y_lo, y_hi = vals.min(), vals.max()

    if m.kind == "context":
        base = 0.0
        if m.value_type == "time":
            base = max(0.0, float(vals.min()) - 120) // 240 * 240 if vals.notna().any() else 0.0
        fig.add_bar(
            x=x,
            y=vals - base,
            base=base,
            marker_color=ORANGE,
            opacity=0.75,
            hoverinfo="skip",
        )
        y_lo = base
    elif m.kind == "sparse":
        pts = vals.dropna()
        fig.add_scatter(
            x=pts.index,
            y=pts.values,
            mode="lines+markers",
            line={"color": BLUE, "width": 1.2},
            marker={"color": BLUE, "size": 9, "line": {"color": "white", "width": 1.5}},
            hoverinfo="skip",
        )
        ref = m.reference_range
        if ref is not None and pts.size:
            lo = ref.min if ref.min is not None else min(float(pts.min()), ref.max or 0) * 0.95
            hi = ref.max if ref.max is not None else max(float(pts.max()), ref.min or 0) * 1.05
            fig.add_shape(
                type="rect",
                xref="paper",
                x0=0,
                x1=1,
                y0=lo,
                y1=hi,
                line={"color": "#5B6672", "width": 1, "dash": "dash"},
                fillcolor="rgba(0,0,0,0)",
                layer="below",
            )
            fig.add_annotation(
                xref="paper",
                x=0.01,
                y=lo,
                text="reference range, not diagnosis",
                showarrow=False,
                xanchor="left",
                yanchor="bottom",
                bgcolor="rgba(255,255,255,0.75)",
                font={"size": 10, "color": "#5B6672"},
            )
            y_lo, y_hi = min(y_lo, lo), max(y_hi, hi)
    else:  # daily
        if t.band is not None and not t.short_history:
            lo, hi = t.band
            fig.add_scatter(
                x=[x[0], x[-1], x[-1], x[0]],
                y=[lo, lo, hi, hi],
                fill="toself",
                fillcolor=BAND,
                line={"width": 0},
                hoverinfo="skip",
                mode="lines",
            )
            y_lo, y_hi = min(y_lo, lo), max(y_hi, hi)
        sparse = t.sparse_logged or t.short_history
        fig.add_scatter(
            x=x,
            y=vals,
            mode="markers",
            marker={"color": BLUE if sparse else DOT, "size": 6 if sparse else 5},
            hoverinfo="skip",
        )
        fig.add_scatter(
            x=x,
            y=t.rolling,
            mode="lines",
            line={"color": BLUE, "width": 2.5},
            connectgaps=False,
            hoverinfo="skip",
        )

    if highlight:  # days an insight is about, ringed in work orange
        hl = pd.DatetimeIndex(pd.to_datetime(highlight)).intersection(x)
        hv = vals.reindex(hl).dropna()
        if m.kind == "daily" and len(hv) < len(hl) // 2:
            hv = t.rolling.reindex(hl).dropna()
        fig.add_scatter(
            x=hv.index,
            y=hv.values,
            mode="markers",
            marker={"color": "rgba(0,0,0,0)", "size": 11, "line": {"color": ORANGE, "width": 2}},
            hoverinfo="skip",
        )

    # one invisible trace carries the tooltip for every day
    fig.add_scatter(
        x=x,
        y=[vals.mean() if vals.notna().any() else 0] * len(x),
        mode="markers",
        marker={"opacity": 0},
        customdata=_hover_text(t, locations, context),
        hovertemplate="%{customdata}<extra></extra>",
    )

    if show_locations:
        for first, last, loc in location_runs(locations):
            fig.add_vrect(
                x0=first - pd.Timedelta(hours=12),
                x1=last + pd.Timedelta(hours=12),
                fillcolor=LOCATION_COLORS.get(loc, "#E6EAEE"),
                opacity=1,
                line_width=0,
                layer="below",
            )

    yaxis: dict = {"gridcolor": GRID, "zeroline": False, "fixedrange": False}
    if m.value_type == "time" and pd.notna(y_hi):
        yaxis.update(_time_axis(float(y_lo), float(y_hi)))
        yaxis["range"] = [float(y_lo), float(y_hi) + 30]
    elif pd.notna(y_lo) and pd.notna(y_hi):
        pad = (float(y_hi) - float(y_lo)) * 0.08 or 1
        lo_r = 0.0 if m.kind == "context" else float(y_lo) - pad
        yaxis["range"] = [lo_r, float(y_hi) + pad]
    fig.update_layout(
        height=220,
        margin={"l": 8, "r": 8, "t": 8, "b": 8},
        showlegend=False,
        hovermode="x unified",
        plot_bgcolor="white",
        paper_bgcolor="white",
        bargap=0.25,
        hoverlabel={"bgcolor": "white", "bordercolor": "#D5DAE0", "font": {"size": 12}},
        xaxis={
            "range": [x[0] - pd.Timedelta(hours=12), x[-1] + pd.Timedelta(hours=12)],
            "showgrid": False,
            "hoverformat": "%a, %b %-d",
            "tickformat": "%b %-d",
        },
        yaxis=yaxis,
        font={"family": "Source Sans Pro, sans-serif", "size": 11, "color": "#5B6672"},
    )
    return fig


# ---------------------------------------------------------------- Insights (F2.2)

COMPARE_GREY = "#C9D1DA"


def insight_figure(card, labels: tuple[str, str]) -> go.Figure:  # noqa: ANN001 (feed.Card)
    """Small chart for one insight card: two bars (condition vs comparison), or the lab
    readings as dots against the reference range."""
    c, m = card.insight, card.metric
    fig = go.Figure()
    color = BLUE  # the tag pill carries better/worse; bars stay calm (no alarm colours)
    if c.type == "lab_direction":
        readings = c.condition["readings"]
        x = [pd.Timestamp(d).strftime("%b %-d") for d, _ in readings]
        y = [v for _, v in readings]
        fig.add_scatter(
            x=x, y=y, mode="lines+markers+text", text=[fmt_value(m, v) for v in y],
            textposition="top center", line={"color": color, "width": 2},
            marker={"size": 9, "color": color}, hoverinfo="skip", cliponaxis=False,
        )  # fmt: skip
        ref = m.reference_range
        if ref and ref.max is not None:
            fig.add_hline(y=ref.max, line={"color": "#5B6672", "dash": "dash", "width": 1},
                          annotation_text="reference max", annotation_position="top left",
                          annotation_font={"size": 10, "color": "#5B6672"})  # fmt: skip
        lo = min(y + ([ref.max] if ref and ref.max is not None else []))
        hi = max(y + ([ref.max] if ref and ref.max is not None else []))
        pad = max((hi - lo) * 0.35, 0.1)
        fig.update_yaxes(range=[lo - pad, hi + pad], visible=False)
        fig.update_xaxes(tickfont={"size": 11, "color": "#5B6672"}, showgrid=False)
    else:
        if c.measure == "consistency":
            vals = [c.difference, 1.0]
            text = [f"{c.difference:.1f}× spread", "1.0×"]
        else:
            vals = [c.mean_in, c.mean_out]
            text = [fmt_value(m, v) if m.value_type == "time" else num(m, v) for v in vals]
        fig.add_bar(
            y=list(labels), x=vals, orientation="h", text=text, textposition="outside",
            marker={"color": [color, COMPARE_GREY]}, hoverinfo="skip", cliponaxis=False,
            width=0.62,
        )  # fmt: skip
        if m.value_type == "time":
            lo, hi = min(vals), max(vals)
            fig.update_xaxes(range=[lo - 90, hi + 60])
        else:
            fig.update_xaxes(range=[0, max(vals) * 1.3 if max(vals) > 0 else 1])
        fig.update_xaxes(visible=False)
        fig.update_yaxes(autorange="reversed", tickfont={"size": 12, "color": "#1F2933"},
                         showgrid=False)  # fmt: skip
    fig.update_layout(
        height=118, margin={"l": 4, "r": 8, "t": 14, "b": 4}, showlegend=False,
        plot_bgcolor="white", paper_bgcolor="white", font={"size": 12},
    )  # fmt: skip
    return fig
