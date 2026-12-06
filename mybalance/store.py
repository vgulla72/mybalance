"""Write and read observations. Readings are stored raw and aggregated on read."""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

import pandas as pd

from mybalance.registry import Registry

# Higher in the list wins when two sources give the same metric on the same date.
DEFAULT_SOURCE_PRIORITY: tuple[str, ...] = (
    "manual",
    "apple_health",
    "mfp",
    "healthifyme",
    "csv",
    "json",
    "sample",
)


@dataclass(frozen=True)
class DayContext:
    date: dt.date
    location: str
    timezone: str


@dataclass(frozen=True)
class Observation:
    date: dt.date
    metric_id: str
    value: float


def wake_date(sleep_end: dt.datetime) -> dt.date:
    """Date convention for overnight metrics: a night belongs to the day you wake up."""
    return sleep_end.date()


def start_import(conn: sqlite3.Connection, source: str, file_name: str | None = None) -> int:
    with conn:
        cur = conn.execute(
            "INSERT INTO import_log (started_at, source, file_name) VALUES (?,?,?)",
            (dt.datetime.now().isoformat(timespec="seconds"), source, file_name),
        )
    assert cur.lastrowid is not None
    return cur.lastrowid


def finish_import(
    conn: sqlite3.Connection, import_id: int, rows_read: int, rows_loaded: int, report: dict
) -> None:
    with conn:
        conn.execute(
            "UPDATE import_log SET rows_read=?, rows_loaded=?, rows_skipped=?, report_json=? "
            "WHERE id=?",
            (rows_read, rows_loaded, rows_read - rows_loaded, json.dumps(report), import_id),
        )


def add_observations(
    conn: sqlite3.Connection,
    observations: Iterable[Observation],
    source: str,
    import_id: int | None = None,
    replace: bool = True,
) -> int:
    """Store readings. With replace=True, a re-import from the same source replaces
    that source's readings for the same metric and dates, so imports are idempotent."""
    obs = list(observations)
    with conn:
        if replace:
            keys = {(o.metric_id, o.date.isoformat()) for o in obs}
            conn.executemany(
                "DELETE FROM observation WHERE source=? AND metric_id=? AND date=?",
                [(source, m, d) for m, d in keys],
            )
        conn.executemany(
            "INSERT INTO observation (date, metric_id, value, source, import_id) "
            "VALUES (?,?,?,?,?)",
            [(o.date.isoformat(), o.metric_id, o.value, source, import_id) for o in obs],
        )
    return len(obs)


def _aggregate(series: pd.Series, how: str) -> float:
    if how == "last":
        return float(series.iloc[-1])
    return float(getattr(series, how)())


def get_daily(
    conn: sqlite3.Connection,
    registry: Registry,
    metric_ids: Sequence[str] | None = None,
    start: dt.date | None = None,
    end: dt.date | None = None,
    source_priority: Sequence[str] = DEFAULT_SOURCE_PRIORITY,
) -> pd.DataFrame:
    """One row per date, one column per metric.

    Readings within a day are combined with each metric's registry aggregation
    (per source), then the highest-priority source wins for that metric and date.
    Unknown sources rank below every listed source.
    """
    ids = list(metric_ids) if metric_ids is not None else registry.ids
    for mid in ids:
        registry.get(mid)  # raises on unknown metric
    if not ids:
        return pd.DataFrame(index=pd.DatetimeIndex([], name="date"))
    sql = (
        "SELECT date, metric_id, value, source FROM observation "
        f"WHERE metric_id IN ({','.join('?' * len(ids))})"
    )
    params: list = list(ids)
    if start:
        sql += " AND date >= ?"
        params.append(start.isoformat())
    if end:
        sql += " AND date <= ?"
        params.append(end.isoformat())
    sql += " ORDER BY id"  # insertion order, so 'last' means the last reading imported
    raw = pd.read_sql_query(sql, conn, params=params)
    if raw.empty:
        out = pd.DataFrame(columns=ids, dtype=float)
        out.index = pd.DatetimeIndex([], name="date")
        return out
    rank = {s: i for i, s in enumerate(source_priority)}
    raw["rank"] = raw["source"].map(lambda s: rank.get(s, len(rank)))
    parts = []
    for (mid, date, rnk), grp in raw.groupby(["metric_id", "date", "rank"], sort=True):
        agg = registry.get(str(mid)).aggregation
        parts.append((mid, date, rnk, _aggregate(grp["value"], agg)))
    agg_df = pd.DataFrame(parts, columns=["metric_id", "date", "rank", "value"])
    best = agg_df.sort_values("rank").drop_duplicates(["metric_id", "date"], keep="first")
    wide = best.pivot(index="date", columns="metric_id", values="value")
    wide.index = pd.DatetimeIndex(pd.to_datetime(wide.index), name="date")
    wide.columns.name = None
    return wide.reindex(columns=ids).sort_index()


def get_context(
    conn: sqlite3.Connection,
    registry: Registry,
    start: dt.date | None = None,
    end: dt.date | None = None,
    source_priority: Sequence[str] = DEFAULT_SOURCE_PRIORITY,
) -> pd.DataFrame:
    """Work-context metrics (calendar) per date, plus location and timezone."""
    ids = [m.id for m in registry.list(kind="context")]
    ctx = get_daily(conn, registry, ids, start, end, source_priority)
    loc = get_day_context(conn, start, end, source_priority)
    return ctx.join(loc, how="outer").sort_index()


def add_day_context(
    conn: sqlite3.Connection,
    days: Iterable[DayContext],
    source: str,
    import_id: int | None = None,
) -> int:
    """Store where the person worked each day. Re-importing a date from the same
    source replaces it."""
    rows = [(d.date.isoformat(), d.location, d.timezone, source, import_id) for d in days]
    with conn:
        conn.executemany("INSERT OR REPLACE INTO day_context VALUES (?,?,?,?,?)", rows)
    return len(rows)


def get_day_context(
    conn: sqlite3.Connection,
    start: dt.date | None = None,
    end: dt.date | None = None,
    source_priority: Sequence[str] = DEFAULT_SOURCE_PRIORITY,
) -> pd.DataFrame:
    """One row per date with columns location and timezone (highest-priority source wins)."""
    sql = "SELECT date, location, timezone, source FROM day_context WHERE 1=1"
    params: list = []
    if start:
        sql += " AND date >= ?"
        params.append(start.isoformat())
    if end:
        sql += " AND date <= ?"
        params.append(end.isoformat())
    raw = pd.read_sql_query(sql, conn, params=params)
    rank = {s: i for i, s in enumerate(source_priority)}
    raw["rank"] = raw["source"].map(lambda s: rank.get(s, len(rank)))
    best = raw.sort_values(["date", "rank"]).drop_duplicates("date", keep="first")
    out = best.set_index("date")[["location", "timezone"]]
    out.index = pd.DatetimeIndex(pd.to_datetime(out.index), name="date")
    return out
