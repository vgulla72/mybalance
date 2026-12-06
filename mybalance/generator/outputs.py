"""Write a generated Dataset to files (deterministic bytes)."""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path

from mybalance.generator.core import Dataset

MFP_COLUMNS = [
    "Date", "Meal", "Calories", "Fat (g)", "Saturated Fat", "Polyunsaturated Fat",
    "Monounsaturated Fat", "Carbohydrates (g)", "Fiber", "Sugar", "Protein (g)", "Sodium (mg)",
]  # fmt: skip


def _fmt(v: float) -> str:
    return str(int(v)) if float(v).is_integer() else f"{v:.2f}".rstrip("0").rstrip(".")


def _write(path: Path, text: str) -> None:
    path.write_bytes(text.encode("utf-8"))


def _csv(rows: list[list[str]]) -> str:
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\n").writerows(rows)
    return buf.getvalue()


TIME_METRICS = {
    "first_start", "last_end", "bedtime", "wake_time", "first_meal_time", "last_meal_time"
}  # fmt: skip


def _value(metric: str, v: float) -> str:
    if metric in TIME_METRICS:  # contract: HH:MM local time
        return f"{int(v) // 60:02d}:{int(v) % 60:02d}"
    return _fmt(v)


def observations_csv(ds: Dataset) -> str:
    rows = [["date", "metric_id", "value", "source"]]
    rows += [[d.isoformat(), m, _value(m, v), "sample"] for d, m, v in ds.observations]
    return _csv(rows)


def locations_csv(ds: Dataset) -> str:
    rows = [["date", "location", "timezone"]]
    rows += [[d.date.isoformat(), d.location, d.timezone] for d in ds.days]
    return _csv(rows)


def calendar_csv(ds: Dataset) -> str:
    rows = [["uid", "title", "start", "end", "timezone"]]
    rows += [
        [m.uid, m.title, m.start.isoformat(), m.end.isoformat(), "Asia/Seoul"] for m in ds.meetings
    ]
    return _csv(rows)


def calendar_ics(ds: Dataset) -> str:
    stamp = f"{ds.end:%Y%m%d}T000000Z"
    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//myBalance//sample generator//EN",
        "CALSCALE:GREGORIAN", "BEGIN:VTIMEZONE", "TZID:Asia/Seoul", "BEGIN:STANDARD",
        "DTSTART:19700101T000000", "TZOFFSETFROM:+0900", "TZOFFSETTO:+0900", "TZNAME:KST",
        "END:STANDARD", "END:VTIMEZONE",
    ]  # fmt: skip
    for m in ds.meetings:
        lines += [
            "BEGIN:VEVENT", f"UID:{m.uid}", f"DTSTAMP:{stamp}",
            f"DTSTART;TZID=Asia/Seoul:{m.start:%Y%m%dT%H%M%S}",
            f"DTEND;TZID=Asia/Seoul:{m.end:%Y%m%dT%H%M%S}", f"SUMMARY:{m.title}", "END:VEVENT",
        ]  # fmt: skip
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


def mfp_csv(ds: Dataset) -> str:
    rows = [MFP_COLUMNS]
    for m in ds.meals:
        rows.append([m["date"].isoformat(), m["Meal"]] + [_fmt(m[c]) for c in MFP_COLUMNS[2:]])
    return _csv(rows)


def ground_truth_json(ds: Dataset) -> str:
    return json.dumps(ds.ground_truth, indent=2, sort_keys=True) + "\n"


def write_all(ds: Dataset, out: str | Path) -> list[Path]:
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    files = {
        "observations.csv": observations_csv(ds),
        "locations.csv": locations_csv(ds),
        "calendar.csv": calendar_csv(ds),
        "calendar.ics": calendar_ics(ds),
        "mfp_nutrition.csv": mfp_csv(ds),
        "ground_truth.json": ground_truth_json(ds),
    }
    for name, text in files.items():
        _write(out / name, text)
    return [out / n for n in files]
