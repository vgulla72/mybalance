"""Compute daily work-context metrics from calendar events, in local time.

Meetings are stored once, with their own timezone (e.g. scheduled in KST). Each
event is assigned to the local date of wherever the person was that day
(day_context), and its times are expressed in that local timezone.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from zoneinfo import ZoneInfo

NORMAL_HOURS = (8 * 60, 19 * 60)  # 8 AM to 7 PM local, in minutes
METRICS = (
    "meetings_count",
    "meeting_hours",
    "first_start",
    "last_end",
    "back_to_back_blocks",
    "workday_outside_hours",
)


@dataclass(frozen=True)
class Event:
    start: dt.datetime  # timezone-aware
    end: dt.datetime  # timezone-aware


@dataclass(frozen=True)
class LocalEvent:
    date: dt.date
    start_min: int  # minutes after local midnight
    end_min: int  # may exceed 1440 if the meeting runs past midnight
    timezone: str


def localize(event: Event, day_tz: Mapping[dt.date, str]) -> LocalEvent | None:
    """Place an event on the local date whose location timezone matches.

    day_tz maps each local date to the IANA timezone the person was in.
    Returns None if no date in day_tz claims the event (no location known).
    """
    if event.start.tzinfo is None:
        raise ValueError("event times must be timezone-aware")
    for tz_name in dict.fromkeys(day_tz.values()):
        local = event.start.astimezone(ZoneInfo(tz_name))
        if day_tz.get(local.date()) == tz_name:
            start = local.hour * 60 + local.minute
            minutes = int((event.end - event.start).total_seconds() // 60)
            return LocalEvent(local.date(), start, start + minutes, tz_name)
    return None


def _outside(start: int, end: int) -> int:
    lo, hi = NORMAL_HOURS
    inside = max(0, min(end, hi) - max(start, lo))
    return (end - start) - inside


def daily_context(
    events: Iterable[Event], day_tz: Mapping[dt.date, str]
) -> dict[dt.date, dict[str, float]]:
    """Per local date: meetings_count, meeting_hours, first_start, last_end (minutes
    after midnight, capped at 23:59), back_to_back_blocks (runs of 2+ meetings with
    no gap), workday_outside_hours (meeting hours outside 8 AM to 7 PM local)."""
    by_date: dict[dt.date, list[LocalEvent]] = {}
    for ev in events:
        le = localize(ev, day_tz)
        if le is not None:
            by_date.setdefault(le.date, []).append(le)
    return {date: local_metrics(evs) for date, evs in sorted(by_date.items())}


def local_metrics(evs: list[LocalEvent]) -> dict[str, float]:
    """Work-context metrics for one local date's meetings."""
    evs = sorted(evs, key=lambda e: e.start_min)
    blocks, run = 0, 1
    for prev, cur in zip(evs, evs[1:], strict=False):
        if cur.start_min <= prev.end_min:
            run += 1
        else:
            blocks += run >= 2
            run = 1
    blocks += run >= 2
    return {
        "meetings_count": float(len(evs)),
        "meeting_hours": round(sum(e.end_min - e.start_min for e in evs) / 60, 2),
        "first_start": float(evs[0].start_min),
        "last_end": float(min(max(e.end_min for e in evs), 1439)),
        "back_to_back_blocks": float(blocks),
        "workday_outside_hours": round(sum(_outside(e.start_min, e.end_min) for e in evs) / 60, 2),
    }
