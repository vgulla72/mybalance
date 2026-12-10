"""Insights feed (F2.2): turns engine insights into plain-English cards. No Streamlit.

Headlines follow the F2.2 wording catalog, one template per insight type, and stay
at 15 words or fewer. Metric phrasing comes from the registry, with a few nicer verbs
for common metrics; a new metric gets the generic "Your <metric> is ..." wording.
"""

from __future__ import annotations

import datetime as dt
import math
import sqlite3
from dataclasses import dataclass, field

from mybalance.insights.engine import Insight
from mybalance.insights.settings import EngineSettings
from mybalance.registry import Metric, Registry

TOP_N = 5
MIN_HISTORY_DAYS = 42  # "about 6 to 8 weeks"
LOCATIONS = {"seattle": "Seattle", "korea": "Korea", "india": "India", "travel": "travel"}
DAY_NAMES = {"Mon": "Mondays", "Tue": "Tuesdays", "Wed": "Wednesdays", "Thu": "Thursdays",
             "Fri": "Fridays", "Sat": "Saturdays", "Sun": "Sundays"}  # fmt: skip
TYPE_TAGS = {
    "location": "Location",
    "location_change": "Location",
    "schedule": "Schedule",
    "day_of_week": "Day of week",
    "trend": "Trend",
    "lab_direction": "Lab",
}
FILTERS = ["All", "Location", "Schedule", "Day of week", "Trend", "Lab"]
LAB_NOTE = "Reference range, not a diagnosis. Talk to your doctor about lab values."
UNIT_WORDS = {"pts": "points", "bpm": "bpm", "kcal": "calories", "%": "%"}


def data_version(conn: sqlite3.Connection) -> str:
    """Changes whenever data or engine settings change, so a cached engine run can be reused."""
    obs = conn.execute("SELECT COUNT(*), COALESCE(MAX(id), 0) FROM observation").fetchone()
    ctx = conn.execute("SELECT COUNT(*) FROM day_context").fetchone()
    imp = conn.execute("SELECT COALESCE(MAX(id), 0) FROM import_log").fetchone()
    cfg = conn.execute(
        "SELECT GROUP_CONCAT(key || '=' || value, ';') FROM "
        "(SELECT key, value FROM settings WHERE key LIKE 'engine.%' ORDER BY key)"
    ).fetchone()
    return f"{obs[0]}:{obs[1]}:{ctx[0]}:{imp[0]}:{cfg[0] or ''}"


def clock(minutes: int) -> str:
    h, m = divmod(int(minutes) % (24 * 60), 60)
    suffix = "AM" if h < 12 else "PM"
    return f"{(h % 12) or 12}{'' if m == 0 else f':{m:02d}'} {suffix}"


# ---------------------------------------------------------------- numbers


def rounded(m: Metric, value: float) -> float:
    """Readable rounding: steps to 100, calories to 10, grams to 1, else registry decimals."""
    if m.id == "steps":
        return round(value / 100) * 100
    if m.unit == "kcal":
        return round(value / 10) * 10
    if m.unit == "g":
        return round(value)
    return round(value, m.decimals)


def num(m: Metric, value: float) -> str:
    v = rounded(m, value)
    decimals = 0 if m.id == "steps" or m.unit in ("kcal", "g") else m.decimals
    return f"{v:,.{decimals}f}"


def with_unit(m: Metric, value: float) -> str:
    unit = UNIT_WORDS.get(m.unit, m.unit)
    if m.unit == "%":
        return f"{num(m, value)}%"
    if m.id == "steps":
        return f"{num(m, value)} steps"
    return f"{num(m, value)} {unit}"


def strength(c: Insight) -> str:
    if c.type == "lab_direction":
        return "3 readings in a row"
    p = c.p_value if c.p_value is not None else 1.0
    if p < 0.01 and c.n_in >= 20 and c.n_out >= 20:
        return "strong evidence"
    if p < 0.05:
        return "moderate evidence"
    return "early signal"


# ---------------------------------------------------------------- phrases


def _change(m: Metric, diff: float) -> str:
    """'you walk 3,900 fewer steps a day' / 'your sleep score is 10 points lower'."""
    amount = num(m, abs(diff))
    up = diff > 0
    if m.id == "steps":
        return f"you walk {amount} {'more' if up else 'fewer'} steps a day"
    if m.unit == "kcal":
        return f"you eat {amount} {'more' if up else 'fewer'} calories"
    if m.group == "nutrition" and m.unit == "g":
        return f"you eat {amount} g {'more' if up else 'less'} {m.name.lower()}"
    unit = UNIT_WORDS.get(m.unit, m.unit)
    unit_part = f"{amount}%" if m.unit == "%" else f"{amount} {unit}"
    return f"your {_lower_name(m)} is {unit_part} {'higher' if up else 'lower'}"


def _lower_name(m: Metric) -> str:
    keep = {"HbA1c", "VO2 max"}
    return m.name if m.name in keep else m.name[0].lower() + m.name[1:]


def _cap(s: str) -> str:
    return s[0].upper() + s[1:]


def _bucket_phrase(bucket: str, lag: int, s: EngineSettings) -> str:
    after = lag >= 1
    phrases = {
        "late_finish": f"days ending past {clock(s.late_finish_min)}",
        "early_start": f"days starting before {clock(s.early_start_min)}",
        "heavy": f"days with {s.heavy_hours:g}+ hours of meetings",
        "light": f"days with under {s.light_hours:g} hours of meetings",
        "medium": f"days with {s.light_hours:g} to {s.heavy_hours:g} hours of meetings",
    }
    return ("After " if after else "On ") + phrases.get(bucket, f"{bucket} days")


def _weeks_since(start: str, end: dt.date) -> int:
    return max(1, round((end - dt.date.fromisoformat(start)).days / 7))


def headline(c: Insight, reg: Registry, s: EngineSettings, end: dt.date | None = None) -> str:
    m = reg.get(c.metric_id)
    cond = c.condition
    if c.type == "location" and c.measure == "consistency":
        more = "less" if c.difference > 1 else "more"
        verb = "are" if m.id == "steps" else "is"
        name = "steps" if m.id == "steps" else _lower_name(m)
        loc = LOCATIONS.get(cond["location"], cond["location"].title())
        return f"Your {name} {verb} much {more} consistent in {loc}."
    if c.type == "location":
        loc = LOCATIONS.get(cond["location"], cond["location"].title())
        return f"{_cap(_change(m, c.difference))} when working from {loc}."
    if c.type == "schedule":
        when = _bucket_phrase(cond["bucket"], cond.get("lag_days", 0), s)
        return f"{when}, {_change(m, c.difference)}."
    if c.type == "location_change":
        n = s.jetlag_days
        return f"For {n} days after a move, {_change(m, c.difference)}."
    if c.type == "day_of_week":
        days = DAY_NAMES.get(cond["weekday"], cond["weekday"])
        if c.direction == "neutral":
            word = "highest" if c.difference > 0 else "lowest"
        else:
            word = "best" if c.direction == "better" else "worst"
        scope = cond.get("scope", "all")
        where = "" if scope == "all" else f" in {LOCATIONS.get(scope, scope.title())}"
        sign = "+" if c.difference > 0 else "−"
        return (f"{days} are your {word} {_lower_name(m)} days{where} "
                f"({sign}{num(m, abs(c.difference))} vs other days).")  # fmt: skip
    if c.type == "trend":
        up = "up" if c.difference > 0 else "down"
        if "change_started" in cond and end is not None:
            period = f"the last {_weeks_since(cond['change_started'], end)} weeks"
        else:
            period = cond.get("window", "recently")
        return f"{_cap(_lower_name(m))} is {up} {with_unit(m, abs(c.difference))} over {period}."
    if c.type == "lab_direction":
        vals = [v for _, v in cond["readings"]]
        arrow = " → ".join(num(m, v) for v in vals)
        unit = "%" if m.unit == "%" else f" {m.unit}"
        moved = "risen" if c.difference > 0 else "fallen"
        return f"{m.name} has {moved} across your last {len(vals)} readings ({arrow}{unit})."
    return f"{m.name}: {c.type}"


# ---------------------------------------------------------------- evidence


def _short_date(d: str) -> str:
    return dt.date.fromisoformat(d).strftime("%b %-d")


def compare_labels(c: Insight, s: EngineSettings) -> tuple[str, str]:
    """Names for the two sides of the comparison (evidence line and mini chart)."""
    cond = c.condition
    if c.measure == "consistency":
        return (LOCATIONS.get(cond["location"], cond["location"].title()), "other places")
    labels: dict[str, tuple[str, str]] = {
        "location": (LOCATIONS.get(cond.get("location", ""), "Here"), "elsewhere"),
        "schedule": ("Next mornings", "other mornings")
        if cond.get("lag_days", 0) >= 1
        else ("Those days", "other days"),
        "location_change": (f"First {s.jetlag_days} days", "rest of stay"),
        "day_of_week": (DAY_NAMES.get(cond.get("weekday", ""), "That day"), "other days"),
        "trend": (f"Last {s.trend_recent_days} days", f"previous {s.trend_baseline_days} days"),
    }
    return labels.get(c.type, ("In", "out"))


def evidence(c: Insight, reg: Registry, s: EngineSettings) -> str:
    m = reg.get(c.metric_id)
    days = "logged days" if m.group == "nutrition" else "days"
    unit = "" if m.unit == "pts" else (" steps" if m.id == "steps" else f" {m.unit}")
    if m.unit == "%":
        unit = "%"
    a, b = num(m, c.mean_in), num(m, c.mean_out)
    cond = c.condition
    if c.type == "lab_direction":
        latest = cond["readings"][-1][0]
        parts = [f"{len(cond['readings'])} readings", f"latest {_short_date(latest)}"]
        ref = m.reference_range
        latest_v = cond["readings"][-1][1]
        if ref and ref.max is not None and latest_v > ref.max:
            parts.append(
                f"above the reference range (up to {num(m, ref.max)}{unit.strip() and unit})"
            )
        elif ref and ref.min is not None and latest_v < ref.min:
            parts.append(
                f"below the reference range (from {num(m, ref.min)}{unit.strip() and unit})"
            )
        elif ref:
            parts.append("within the reference range")
        return " · ".join(parts)
    if c.measure == "consistency":
        loc = LOCATIONS.get(cond["location"], cond["location"].title())
        return (f"Day-to-day spread in {loc} is {c.difference:.1f}× other places · "
                f"{c.n_in} vs {c.n_out} {days} · {strength(c)}")  # fmt: skip
    left, right = compare_labels(c, s)
    return f"{left} {a} vs {right} {b}{unit} · {c.n_in} vs {c.n_out} {days} · {strength(c)}"


# ---------------------------------------------------------------- cards


@dataclass
class Card:
    insight: Insight
    metric: Metric
    headline: str
    evidence: str
    tag: str
    direction: str
    strength: str
    related: list[str] = field(default_factory=list)
    note: str | None = None

    @property
    def id(self) -> str:
        return self.insight.id

    def chart_range(self) -> str:
        """Trends range that shows the evidence best."""
        return "3M" if self.insight.type in ("trend", "schedule", "day_of_week") else "1Y"


def build_cards(
    insights: list[Insight],
    candidates: list[Insight],
    reg: Registry,
    s: EngineSettings,
    end: dt.date | None = None,
) -> list[Card]:
    """Cards in rank order (highest rank_score first)."""
    by_id = {c.id: c for c in candidates}
    by_id.update({c.id: c for c in insights})
    cards = []
    for c in sorted(insights, key=lambda x: -x.rank_score):
        m = reg.get(c.metric_id)
        related = [headline(by_id[r], reg, s, end) for r in c.related_insight_ids if r in by_id]
        cards.append(
            Card(
                insight=c,
                metric=m,
                headline=headline(c, reg, s, end),
                evidence=evidence(c, reg, s),
                tag=TYPE_TAGS.get(c.type, c.type),
                direction=c.direction,
                strength=strength(c),
                related=related,
                note=LAB_NOTE if c.type == "lab_direction" else None,
            )
        )
    return cards


def filter_cards(cards: list[Card], choice: str) -> list[Card]:
    return cards if choice in (None, "All") else [c for c in cards if c.tag == choice]


def details(c: Insight) -> list[tuple[str, str]]:
    """Rows for the expandable 'Details' table."""
    comparison = c.comparison
    for key, name in LOCATIONS.items():
        comparison = comparison.replace(key, name)
    rows = [("Compared with", comparison)]
    if c.type != "lab_direction":
        rows += [
            ("Average, these days", f"{c.mean_in:,.2f}"),
            ("Average, comparison", f"{c.mean_out:,.2f}"),
            ("Difference", f"{c.difference:,.2f} {c.unit}"),
            ("Days compared", f"{c.n_in} vs {c.n_out}"),
            ("p-value (adjusted for many tests)",
             "–" if c.p_value is None else
             "< 0.0001" if c.p_value < 0.0001 else f"{c.p_value:.4f}"),
            ("Effect size (Cohen's d)", f"{c.effect_size:.2f}"),
        ]  # fmt: skip
    cond = c.condition
    if "unadjusted_difference" in cond:
        rows.append(
            ("Difference before adjusting for location", f"{cond['unadjusted_difference']}")
        )
    if "within_location" in cond:
        w = cond["within_location"]
        holds = "yes" if w["holds"] else "no"
        rows.append((f"Still true within {w['location'].title()}?", f"{holds} ({w['difference']})"))
    if "change_started" in cond:
        rows.append(("Change started around", _short_date(cond["change_started"])))
    if c.type == "lab_direction":
        rows.append(("Readings", ", ".join(f"{_short_date(d)}: {v}" for d, v in cond["readings"])))
        if cond.get("reference_range"):
            lo, hi = cond["reference_range"]
            rows.append(
                (
                    "Reference range",
                    f"{lo if lo is not None else '–'} to {hi if hi is not None else '–'}",
                )
            )
    return rows


def word_count(text: str) -> int:
    return len([w for w in text.replace("→", " ").split() if any(ch.isalnum() for ch in w)])


def is_finite(x: float) -> bool:
    return not (math.isnan(x) or math.isinf(x))
