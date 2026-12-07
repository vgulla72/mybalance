"""Import data contract: long CSV and JSON, validated against the registry.

See docs/data-contract/README.md.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import json
import re
import sqlite3
from collections import Counter
from dataclasses import dataclass, field
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from mybalance.registry import Registry
from mybalance.store import (
    DayContext,
    Observation,
    add_day_context,
    add_observations,
    finish_import,
    start_import,
)


@dataclass
class ParseResult:
    observations_by_source: dict[str, list[Observation]] = field(default_factory=dict)
    rows_read: int = 0
    skipped: list[dict[str, Any]] = field(default_factory=list)

    @property
    def rows_loaded(self) -> int:
        return sum(len(v) for v in self.observations_by_source.values())

    def report(self) -> dict[str, Any]:
        reasons = Counter(s["reason"].split(":")[0] for s in self.skipped)
        return {
            "rows_read": self.rows_read,
            "rows_loaded": self.rows_loaded,
            "rows_skipped": len(self.skipped),
            "skipped_by_reason": dict(reasons),
            "skipped": self.skipped[:200],
        }


def _check_row(
    row: dict[str, Any],
    line: int,
    registry: Registry,
    default_source: str,
    result: ParseResult,
    today: dt.date | None = None,
) -> None:
    result.rows_read += 1

    def skip(reason: str) -> None:
        result.skipped.append({"row": line, "reason": reason, "data": row})

    mid = str(row.get("metric_id") or "").strip()
    if not mid:
        return skip("missing metric_id")
    if mid not in registry:
        return skip(f"unknown metric: {mid}")
    metric = registry.get(mid)
    try:
        date = dt.date.fromisoformat(str(row.get("date") or "").strip())
    except ValueError:
        return skip(f"bad date: {row.get('date')!r} (use YYYY-MM-DD)")
    if date > (today or dt.date.today()):
        return skip(f"future date: {date.isoformat()}")
    raw_value = row.get("value")
    if raw_value is None or str(raw_value).strip() == "":
        return skip("missing value")
    try:
        value = metric.parse_value(
            raw_value if not isinstance(raw_value, str) else raw_value.strip()
        )
    except ValueError:
        expected = "HH:MM" if metric.value_type == "time" else "a number"
        return skip(f"bad value: {raw_value!r} (expected {expected})")
    if value != value:  # NaN
        return skip(f"bad value: {raw_value!r} (expected a number)")
    if not metric.plausible_range.contains(value):
        r = metric.plausible_range
        return skip(f"out of range: {raw_value} not in {r.min:g} to {r.max:g} {metric.unit}")
    source = str(row.get("source") or "").strip() or default_source
    result.observations_by_source.setdefault(source, []).append(Observation(date, mid, value))


def parse_csv(
    text: str, registry: Registry, default_source: str = "csv", today: dt.date | None = None
) -> ParseResult:
    result = ParseResult()
    reader = csv.DictReader(io.StringIO(text))
    header = {h.strip() for h in (reader.fieldnames or [])}
    missing = {"date", "metric_id", "value"} - header
    if missing:
        raise ValueError(f"CSV header is missing column(s): {', '.join(sorted(missing))}")
    for line, row in enumerate(reader, start=2):
        clean = {(k or "").strip(): v for k, v in row.items()}
        _check_row(clean, line, registry, default_source, result, today)
    return result


def parse_json(
    text: str, registry: Registry, default_source: str = "json", today: dt.date | None = None
) -> ParseResult:
    doc = json.loads(text)
    if not isinstance(doc, dict) or not isinstance(doc.get("observations"), list):
        raise ValueError('JSON must be an object with an "observations" list')
    result = ParseResult()
    for i, row in enumerate(doc["observations"], start=1):
        if not isinstance(row, dict):
            result.rows_read += 1
            result.skipped.append({"row": i, "reason": "not an object", "data": row})
            continue
        _check_row(row, i, registry, default_source, result, today)
    return result


def load(
    conn: sqlite3.Connection, result: ParseResult, source_label: str, file_name: str | None = None
) -> int:
    """Store a parse result and write an import_log entry. Returns the import id."""
    import_id = start_import(conn, source_label, file_name)
    for source, obs in result.observations_by_source.items():
        add_observations(conn, obs, source, import_id)
    finish_import(conn, import_id, result.rows_read, result.rows_loaded, result.report())
    return import_id


_LOCATION_RE = re.compile(r"^[a-z][a-z0-9_]*$")


@dataclass
class LocationResult:
    days: list[DayContext] = field(default_factory=list)
    rows_read: int = 0
    skipped: list[dict[str, Any]] = field(default_factory=list)

    def report(self) -> dict[str, Any]:
        return {
            "rows_read": self.rows_read,
            "rows_loaded": len(self.days),
            "rows_skipped": len(self.skipped),
            "skipped": self.skipped[:200],
        }


def parse_locations_csv(text: str) -> LocationResult:
    """Parse `date,location,timezone` (one row per date). Location is a lowercase
    label such as seattle, korea, india or travel; timezone is an IANA name."""
    reader = csv.DictReader(io.StringIO(text))
    header = {h.strip() for h in (reader.fieldnames or [])}
    missing = {"date", "location", "timezone"} - header
    if missing:
        raise ValueError(f"CSV header is missing column(s): {', '.join(sorted(missing))}")
    result = LocationResult()
    seen: set[dt.date] = set()
    for line, row in enumerate(reader, start=2):
        row = {(k or "").strip(): (v or "").strip() for k, v in row.items()}
        result.rows_read += 1

        def skip(reason: str, line: int = line, row: dict = row) -> None:
            result.skipped.append({"row": line, "reason": reason, "data": row})

        try:
            date = dt.date.fromisoformat(row["date"])
        except ValueError:
            skip(f"bad date: {row['date']!r} (use YYYY-MM-DD)")
            continue
        if date in seen:
            skip(f"duplicate date: {date}")
            continue
        if not _LOCATION_RE.match(row["location"]):
            skip(f"bad location: {row['location']!r} (lowercase label, e.g. seattle)")
            continue
        try:
            ZoneInfo(row["timezone"])
        except (ZoneInfoNotFoundError, ValueError):
            skip(f"unknown timezone: {row['timezone']!r} (use e.g. Asia/Seoul)")
            continue
        seen.add(date)
        result.days.append(DayContext(date, row["location"], row["timezone"]))
    return result


def load_locations(
    conn: sqlite3.Connection, result: LocationResult, source: str, file_name: str | None = None
) -> int:
    import_id = start_import(conn, source, file_name)
    add_day_context(conn, result.days, source, import_id)
    finish_import(conn, import_id, result.rows_read, len(result.days), result.report())
    return import_id
