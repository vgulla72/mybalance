"""Data management behind the Home and Data pages (F1.1): load the sample, import
a file, summarise what's loaded, import history, clear everything, templates.

No network access anywhere: everything reads and writes the local SQLite file.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import json
import sqlite3
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from mybalance import contract
from mybalance.db import sync_registry
from mybalance.registry import Metric, Registry
from mybalance.store import finish_import, start_import

SAMPLE_SOURCE = "sample"
SCENARIO_LABELS = {
    "persona": "Sample professional (Seattle / Korea / India)",
    "control": "Test: no patterns",
    "exp_real_effect": "Test: experiment that works",
    "exp_no_effect": "Test: experiment with no effect",
    "exp_low_adherence": "Test: experiment rarely followed",
}
GROUP_LABELS = {
    "recovery": "Recovery", "activity": "Activity", "vitals": "Vitals", "labs": "Labs",
    "nutrition": "Nutrition", "work_context": "Work context",
}  # fmt: skip
REASON_LABELS = {  # contract reason prefix -> label shown in the report
    "unknown metric": "Unknown metric",
    "out of range": "Out of range",
    "bad date": "Invalid date",
    "future date": "Future date",
    "bad value": "Not a number",
    "missing value": "Missing value",
    "missing metric_id": "Missing metric id",
    "not an object": "Not a number",
}
REASON_HELP = {
    "Unknown metric": "Ids not in the registry. Add them as custom metrics later.",
    "Out of range": "Outside the plausible range for the metric.",
    "Invalid date": "Dates must look like 2026-12-05.",
    "Not a number": "Values must be numbers; times as HH:MM.",
    "Future date": "Dates after today are skipped.",
    "Missing value": "The value cell is empty.",
    "Missing metric id": "The metric_id cell is empty.",
}


class ImportRejected(ValueError):
    """The whole file was rejected; nothing was written."""


# ------------------------------------------------------------------ reports


@dataclass
class ImportReport:
    file_name: str
    kind: str  # observations | locations
    rows_read: int
    rows_loaded: int
    skipped: list[dict[str, Any]]
    per_metric: list[dict[str, Any]] = field(default_factory=list)
    duplicates: int = 0
    import_id: int | None = None

    @property
    def rows_skipped(self) -> int:
        return self.rows_read - self.rows_loaded

    def by_reason(self) -> list[tuple[str, list[dict[str, Any]]]]:
        groups: dict[str, list[dict[str, Any]]] = {}
        for s in self.skipped:
            groups.setdefault(reason_label(s["reason"]), []).append(s)
        return sorted(groups.items(), key=lambda kv: -len(kv[1]))

    def unknown_ids(self) -> Counter:
        return Counter(s["reason"].split(": ", 1)[1] for s in self.skipped
                       if s["reason"].startswith("unknown metric"))  # fmt: skip

    def to_json(self) -> dict[str, Any]:
        return {
            "file_name": self.file_name, "kind": self.kind, "rows_read": self.rows_read,
            "rows_loaded": self.rows_loaded, "rows_skipped": self.rows_skipped,
            "skipped": self.skipped[:500], "per_metric": self.per_metric,
            "duplicates": self.duplicates,
        }  # fmt: skip

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> ImportReport:
        return cls(d.get("file_name", ""), d.get("kind", "observations"), d.get("rows_read", 0),
                   d.get("rows_loaded", 0), d.get("skipped", []), d.get("per_metric", []),
                   d.get("duplicates", 0))  # fmt: skip


def reason_label(reason: str) -> str:
    key = reason.split(":")[0].strip()
    return REASON_LABELS.get(key, key.capitalize())


def _per_metric(res: contract.ParseResult, reg: Registry) -> tuple[list[dict[str, Any]], int]:
    rows: dict[str, dict[str, Any]] = {}
    keys: Counter = Counter()
    for source, obs in res.observations_by_source.items():
        for o in obs:
            r = rows.setdefault(o.metric_id, {"dates": set(), "rows": 0})
            r["dates"].add(o.date)
            r["rows"] += 1
            keys[(o.date, o.metric_id, source)] += 1
    out = []
    for mid, r in rows.items():
        first, last = min(r["dates"]), max(r["dates"])
        span = (last - first).days + 1
        out.append({
            "metric_id": mid, "metric": reg.get(mid).name, "rows": r["rows"],
            "first_date": first.isoformat(), "last_date": last.isoformat(),
            "coverage": round(len(r["dates"]) / span, 3),
        })  # fmt: skip
    out.sort(key=lambda r: [m.id for m in reg.list()].index(r["metric_id"]))
    duplicates = sum(n - 1 for n in keys.values() if n > 1)
    return out, duplicates


# ------------------------------------------------------------------ import


def _decode(data: bytes) -> str:
    if not data or not data.strip():
        raise ImportRejected("This file is empty.")
    if data[:2] == b"PK" or b"<HealthData" in data[:2000] or b"HKQuantityType" in data[:5000]:
        raise ImportRejected(
            "This looks like an Apple Health export. That import is coming in a later release."
        )
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ImportRejected("This file isn't valid CSV or JSON.") from None


def _header(text: str) -> list[str]:
    first = next(csv.reader(io.StringIO(text)), [])
    return [h.strip() for h in first]


def parse_upload(
    name: str, data: bytes, reg: Registry, today: dt.date | None = None
) -> tuple[str, Any]:
    """Validate a whole file before anything is written. Returns (kind, parse result)."""
    text = _decode(data)
    stripped = text.lstrip()
    if name.lower().endswith(".json") or stripped.startswith(("{", "[")):
        try:
            return "observations", contract.parse_json(text, reg, today=today)
        except json.JSONDecodeError:
            raise ImportRejected("This file isn't valid CSV or JSON.") from None
        except ValueError as exc:
            raise ImportRejected(f"This JSON file isn't in the myBalance format: {exc}.") from None
    header = _header(text)
    if not header or len(header) < 2:
        raise ImportRejected("This file isn't valid CSV or JSON.")
    cols = set(header)
    if {"date", "location", "timezone"} <= cols:
        return "locations", contract.parse_locations_csv(text)
    missing = [c for c in ("date", "metric_id", "value") if c not in cols]
    if missing:
        names = missing[0] if len(missing) == 1 else ", ".join(missing[:-1]) + " and " + missing[-1]
        plural = "s" if len(missing) > 1 else ""
        raise ImportRejected(
            f"The file is missing the required column{plural} {names}. "
            f"We found: {', '.join(header)}."
        )
    return "observations", contract.parse_csv(text, reg, today=today)


def import_file(
    conn: sqlite3.Connection, reg: Registry, name: str, data: bytes, today: dt.date | None = None
) -> ImportReport:
    """Import an uploaded file. A rejected file changes nothing except the history log."""
    try:
        kind, res = parse_upload(name, data, reg, today)
    except ImportRejected as exc:
        log_rejected(conn, name, str(exc))
        raise
    sync_registry(conn, reg)
    if kind == "locations":
        import_id = contract.load_locations(conn, res, "file", name)
        rep = ImportReport(name, kind, res.rows_read, len(res.days), res.skipped)
    else:
        per_metric, dups = _per_metric(res, reg)
        import_id = contract.load(conn, res, "file", name)
        rep = ImportReport(name, kind, res.rows_read, res.rows_loaded, res.skipped, per_metric,
                           dups)  # fmt: skip
    rep.import_id = import_id
    _save_report(conn, import_id, rep)
    return rep


def log_rejected(conn: sqlite3.Connection, name: str, message: str) -> None:
    import_id = start_import(conn, "file", name)
    with conn:
        conn.execute(
            "UPDATE import_log SET report_json=? WHERE id=?",
            (json.dumps({"rejected": message, "file_name": name}), import_id),
        )


def _save_report(conn: sqlite3.Connection, import_id: int, rep: ImportReport) -> None:
    with conn:
        conn.execute(
            "UPDATE import_log SET rows_read=?, rows_loaded=?, rows_skipped=?, report_json=? "
            "WHERE id=?",
            (rep.rows_read, rep.rows_loaded, rep.rows_skipped, json.dumps(rep.to_json()),
             import_id),
        )  # fmt: skip


# ------------------------------------------------------------------ sample


def has_sample(conn: sqlite3.Connection) -> str | None:
    """Label of the loaded sample scenario, or None."""
    row = conn.execute(
        "SELECT file_name FROM import_log WHERE source=? ORDER BY id DESC LIMIT 1", (SAMPLE_SOURCE,)
    ).fetchone()
    if not row:
        return None
    n = conn.execute(
        "SELECT 1 FROM observation WHERE source=? LIMIT 1", (SAMPLE_SOURCE,)
    ).fetchone()
    return row[0] if n else None


def load_sample(
    conn: sqlite3.Connection,
    reg: Registry,
    scenario: str = "persona",
    seed: int = 42,
    end: dt.date | None = None,
    progress: Callable[[str], None] | None = None,
) -> ImportReport:
    """Generate a sample scenario and load it, replacing any earlier sample data.
    Data imported from files is kept."""
    from mybalance.generator import generate
    from mybalance.generator.outputs import locations_csv, observations_csv

    say = progress or (lambda _msg: None)
    end = end or dt.date.today()
    ds = generate(scenario, seed, 12, end)
    say(f"Generated {len(ds.days)} days for {len({m for _, m, _ in ds.observations})} metrics "
        "across Seattle, Korea and India")  # fmt: skip
    res = contract.parse_csv(observations_csv(ds), reg, default_source=SAMPLE_SOURCE, today=end)
    locs = contract.parse_locations_csv(locations_csv(ds))
    say(f"Checked {res.rows_read:,} rows against the metric registry")
    label = SCENARIO_LABELS.get(scenario, scenario)
    with conn:
        conn.execute("DELETE FROM observation WHERE source=?", (SAMPLE_SOURCE,))
        conn.execute("DELETE FROM day_context WHERE source=?", (SAMPLE_SOURCE,))
    sync_registry(conn, reg)
    import_id = start_import(conn, SAMPLE_SOURCE, label)
    from mybalance.store import add_day_context, add_observations

    for source, obs in res.observations_by_source.items():
        add_observations(conn, obs, source, import_id, replace=False)
    add_day_context(conn, locs.days, SAMPLE_SOURCE, import_id)
    finish_import(conn, import_id, res.rows_read, res.rows_loaded, res.report())
    per_metric, dups = _per_metric(res, reg)
    rep = ImportReport(label, "observations", res.rows_read, res.rows_loaded, res.skipped,
                       per_metric, dups, import_id)  # fmt: skip
    _save_report(conn, import_id, rep)
    say("Saved to your local database")
    return rep


# ------------------------------------------------------------------ summary


@dataclass
class Summary:
    start: dt.date | None
    end: dt.date | None
    days_with_data: int
    span_days: int
    metrics_with_data: int
    metrics_tracked: int
    last_import: dt.datetime | None
    last_import_label: str | None
    dataset_label: str
    locations: list[tuple[str, int]]
    groups: list[dict[str, Any]]

    @property
    def empty(self) -> bool:
        return self.start is None


def dataset_label(conn: sqlite3.Connection) -> str:
    parts = []
    sample = has_sample(conn)
    if sample:
        parts.append(sample if sample.startswith("Sample") else f"Sample · {sample}")
    files = [r[0] for r in conn.execute(
        "SELECT DISTINCT file_name FROM import_log WHERE source='file' AND rows_loaded > 0 "
        "AND id IN (SELECT DISTINCT import_id FROM observation UNION "
        "SELECT DISTINCT import_id FROM day_context) ORDER BY id")]  # fmt: skip
    parts += files
    return " + ".join(parts) if parts else "None loaded"


def _coverage_note(m_ids: list[str], counts: dict[str, int], span: int, reg: Registry,
                   by_loc: dict[str, dict[str, float]]) -> str:  # fmt: skip
    have = [m for m in m_ids if counts.get(m)]
    if not have:
        return ""
    group = reg.get(have[0]).group
    if group == "nutrition":
        cov = counts.get("calories", max(counts.get(m, 0) for m in have)) / span
        if by_loc:
            parts = sorted(by_loc.get("calories", {}).items(), key=lambda kv: -kv[1])
            detail = ", ".join(f"{k.capitalize()} {v:.0%}" for k, v in parts)
            return (
                f"Sporadic: logged on {cov:.0%} of days ({detail})" if cov < 0.8 else f"{cov:.0%}"
            )
        return f"Sporadic: logged on {cov:.0%} of days" if cov < 0.8 else f"{cov:.0%}"
    if group == "work_context":
        return "Workdays, in local time"
    notes: list[str] = []
    weeks = max(span / 7, 1)
    for m in have:
        metric = reg.get(m)
        if metric.kind == "sparse":
            name = metric.name.split(" (")[0]
            rate = counts[m] / weeks
            how = f"~{rate:.1f} a week" if rate >= 1 else f"{counts[m]} readings"
            note = f"{name}: {how}"
            if note not in notes:
                notes.append(note)
        else:
            notes.append(f"{counts[m] / span:.0%}")
    daily = [n for n in notes if n.endswith("%")]
    sparse = [n for n in notes if not n.endswith("%")]
    head = f"{max(daily, key=lambda s: float(s[:-1]))}" if daily else ""
    return " · ".join([x for x in [head, *sparse] if x])


def summary(conn: sqlite3.Connection, reg: Registry) -> Summary:
    row = conn.execute(
        "SELECT MIN(date), MAX(date), COUNT(DISTINCT date) FROM observation"
    ).fetchone()
    tracked = [m for m in reg.list()]
    counts = dict(conn.execute(
        "SELECT metric_id, COUNT(DISTINCT date) FROM observation GROUP BY metric_id"))  # fmt: skip
    last = conn.execute(
        "SELECT started_at, source, file_name FROM import_log WHERE rows_loaded > 0 "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()
    locs = conn.execute(
        "SELECT location, COUNT(*) FROM (SELECT date, location FROM day_context GROUP BY date) "
        "GROUP BY location ORDER BY COUNT(*) DESC"
    ).fetchall()
    if row[0] is None:
        return Summary(None, None, 0, 0, 0, len(tracked), None, None, "None loaded", [], [])
    start, end = dt.date.fromisoformat(row[0]), dt.date.fromisoformat(row[1])
    span = (end - start).days + 1
    # nutrition logging by location, for the coverage note
    by_loc: dict[str, dict[str, float]] = {}
    loc_rows = conn.execute(
        "SELECT d.location, COUNT(DISTINCT d.date), COUNT(DISTINCT o.date) FROM day_context d "
        "LEFT JOIN observation o ON o.date = d.date AND o.metric_id = 'calories' "
        "WHERE d.location != 'travel' GROUP BY d.location"
    ).fetchall()
    if loc_rows and counts.get("calories"):
        by_loc["calories"] = {loc: (n_food / n) for loc, n, n_food in loc_rows if n}
    groups = []
    for gid, label in GROUP_LABELS.items():
        ms = [m for m in tracked if m.group == gid]
        if not ms:
            continue
        with_data = sum(1 for m in ms if counts.get(m.id))
        groups.append({
            "Group": label, "Metrics": ", ".join(m.name for m in ms),
            "With data": f"{with_data} of {len(ms)}",
            "Coverage": _coverage_note([m.id for m in ms], counts, span, reg, by_loc)
            or _no_data_reason(gid),
        })  # fmt: skip
    if locs:
        names = ", ".join(n.capitalize() + (" days" if n == "travel" else "") for n, _ in locs)
        share = sum(n for _, n in locs) / span
        groups.append({"Group": "Work location", "Metrics": names, "With data": "1 of 1",
                       "Coverage": f"{share:.0%} of days"})  # fmt: skip
    else:
        groups.append({"Group": "Work location", "Metrics": "Where you worked each day",
                       "With data": "0 of 1", "Coverage": _no_data_reason("location")})  # fmt: skip
    return Summary(
        start=start, end=end, days_with_data=int(row[2]), span_days=span,
        metrics_with_data=sum(1 for m in tracked if counts.get(m.id)),
        metrics_tracked=len(tracked),
        last_import=dt.datetime.fromisoformat(last[0]) if last else None,
        last_import_label=(f"Sample · {last[2]}" if last[1] == SAMPLE_SOURCE else last[2])
        if last else None,
        dataset_label=dataset_label(conn), locations=[(loc, n) for loc, n in locs], groups=groups,
    )  # fmt: skip


def _no_data_reason(group: str) -> str:
    return {
        "labs": "No data yet: lab results come from Apple Health or a file import.",
        "nutrition": "No data yet: food logs come from a file import (MyFitnessPal later).",
        "work_context": "No data yet: meetings come from a calendar import (later) or a file.",
        "location": "No data yet: import a locations file (date, location, timezone).",
    }.get(group, "No data yet.")


# ------------------------------------------------------------------ history & reset


def history(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT id, started_at, source, file_name, rows_read, rows_loaded, rows_skipped, "
        "report_json FROM import_log ORDER BY id DESC"
    ).fetchall()
    out = []
    for id_, when, source, name, read, loaded, skipped, rep in rows:
        report = json.loads(rep) if rep else {}
        rejected = report.get("rejected")
        out.append({
            "id": id_, "when": dt.datetime.fromisoformat(when),
            "source": "Sample" if source == SAMPLE_SOURCE else "File", "name": name,
            "rows_read": None if rejected else read, "rows_loaded": None if rejected else loaded,
            "rows_skipped": "Rejected" if rejected else skipped, "rejected": rejected,
            "report": report,
        })  # fmt: skip
    return out


def counts(conn: sqlite3.Connection) -> tuple[int, int]:
    values = conn.execute("SELECT COUNT(*) FROM observation").fetchone()[0]
    values += conn.execute("SELECT COUNT(*) FROM day_context").fetchone()[0]
    imports = conn.execute("SELECT COUNT(*) FROM import_log").fetchone()[0]
    return int(values), int(imports)


def clear_all(conn: sqlite3.Connection) -> None:
    """Delete every imported value and the import history. Settings are kept."""
    with conn:
        conn.execute("DELETE FROM observation")
        conn.execute("DELETE FROM day_context")
        conn.execute("DELETE FROM import_log")


# ------------------------------------------------------------------ settings


def get_flag(conn: sqlite3.Connection, key: str) -> bool:
    row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return bool(row and row[0] == "true")


def set_flag(conn: sqlite3.Connection, key: str, value: bool = True) -> None:
    with conn:
        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                     (key, "true" if value else "false"))  # fmt: skip


# ------------------------------------------------------------------ templates

EXAMPLES = {  # realistic example values; anything else uses the middle of its range
    "sleep_score": (78, 84), "resting_hr": (58, 61), "vo2_max": (41.5, 41.5),
    "steps": (8200, 10400), "bp_systolic": (121, 118), "bp_diastolic": (78, 76),
    "fasting_glucose": (94, 96), "hba1c": (5.5, 5.5), "calories": (2250, 2400),
    "protein": (95, 110), "fiber": (24, 30), "carbs": (260, 240), "sat_fat": (22, 18),
    "unsat_fat": (55, 60), "meetings_count": (6, 3), "meeting_hours": (4.5, 2),
    "first_start": ("15:00", "08:30"), "last_end": ("23:30", "18:00"),
    "back_to_back_blocks": (2, 1), "workday_outside_hours": (4.5, 0),
    "bedtime": ("24:45", "23:00"), "wake_time": ("08:30", "06:45"),
    "first_meal_time": ("09:30", "07:30"), "last_meal_time": ("22:30", "19:30"),
}  # fmt: skip
TEMPLATE_DATES = (dt.date(2026, 1, 5), dt.date(2026, 1, 6))


def _example(m: Metric, i: int) -> str:
    if m.id in EXAMPLES:
        v = EXAMPLES[m.id][i]
        return v if isinstance(v, str) else f"{v:g}"
    lo, hi = m.plausible_range.min or 0, m.plausible_range.max or 0
    mid = (lo + hi) / 2
    if m.value_type == "time":
        return f"{int(mid) // 60:02d}:{int(mid) % 60:02d}"
    return f"{round(mid, m.decimals):g}"


def template_csv(reg: Registry) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["date", "metric_id", "value", "source"])
    for m in reg.list():
        for i, d in enumerate(TEMPLATE_DATES):
            w.writerow([d.isoformat(), m.id, _example(m, i), ""])
    return buf.getvalue()


def template_json(reg: Registry) -> str:
    obs = []
    for m in reg.list():
        for i, d in enumerate(TEMPLATE_DATES):
            v: Any = _example(m, i)
            if m.value_type != "time":
                v = float(v) if "." in v else int(v)
            obs.append({"date": d.isoformat(), "metric_id": m.id, "value": v})
    return json.dumps({"observations": obs}, indent=2) + "\n"


def locations_template() -> str:
    return (
        "date,location,timezone\n"
        "2026-01-05,seattle,America/Los_Angeles\n"
        "2026-01-06,travel,Asia/Seoul\n"
        "2026-01-07,korea,Asia/Seoul\n"
        "2026-01-21,travel,Asia/Kolkata\n"
        "2026-01-22,india,Asia/Kolkata\n"
    )


def metrics_reference_csv(reg: Registry) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["metric_id", "name", "unit", "group", "one_value_means", "how_readings_combine",
                "plausible_min", "plausible_max"])  # fmt: skip
    meaning = {"sum": "a reading; a day's readings are added up",
               "mean": "one reading; a day's readings are averaged",
               "last": "one reading; the day keeps the last one",
               "min": "a time; the day keeps the earliest",
               "max": "a time; the day keeps the latest"}  # fmt: skip
    for m in reg.list():
        r = m.plausible_range
        fmt = (lambda v: f"{int(v) // 60:02d}:{int(v) % 60:02d}") if m.value_type == "time" \
            else (lambda v: f"{v:g}")  # fmt: skip
        w.writerow([m.id, m.name, m.unit, m.group, meaning[m.aggregation], m.aggregation,
                    fmt(r.min), fmt(r.max)])  # fmt: skip
    return buf.getvalue()


def sample_week_csv(end: dt.date | None = None) -> str:
    from mybalance.generator import generate
    from mybalance.generator.outputs import observations_csv

    end = end or dt.date(2026, 12, 6)
    ds = generate("persona", 42, 12, end)
    text = observations_csv(ds)
    lines = text.splitlines()
    start = (end - dt.timedelta(days=6)).isoformat()
    week = [ln for ln in lines[1:] if ln[:10] >= start]
    return "\n".join([lines[0], *week]) + "\n"
