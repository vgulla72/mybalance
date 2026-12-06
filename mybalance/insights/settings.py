"""Engine thresholds. Defaults per the F2.1 spec; overridable via the settings table
(keys `engine.<field>`, JSON values) so the tuning panel (F2.3) can change them."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, fields, replace


@dataclass(frozen=True)
class EngineSettings:
    min_samples: int = 6  # per group (logged days for nutrition)
    alpha: float = 0.05  # after Benjamini-Hochberg
    late_finish_min: int = 22 * 60  # workday ends after 10 PM local
    early_start_min: int = 7 * 60  # workday starts before 7 AM local
    light_hours: float = 2.0  # meeting hours < 2 = light
    heavy_hours: float = 5.0  # meeting hours > 5 = heavy
    jetlag_days: int = 3  # days after a location change
    trend_recent_days: int = 30
    trend_baseline_days: int = 90
    consistency_ratio: float = 1.5  # sd ratio for consistency insights
    overlap_jaccard: float = 0.5  # evidence overlap that makes two insights "related"
    schedule_boost: float = 1.2  # rank boost for schedule/location insights


def load_settings(conn: sqlite3.Connection | None = None) -> EngineSettings:
    s = EngineSettings()
    if conn is None:
        return s
    names = {f.name: f.type for f in fields(EngineSettings)}
    rows = conn.execute("SELECT key, value FROM settings WHERE key LIKE 'engine.%'").fetchall()
    overrides = {}
    for key, value in rows:
        name = key.removeprefix("engine.")
        if name in names:
            v = json.loads(value)
            overrides[name] = type(getattr(s, name))(v)
    return replace(s, **overrides)


def save_setting(conn: sqlite3.Connection, name: str, value: float | int) -> None:
    if name not in {f.name for f in fields(EngineSettings)}:
        raise KeyError(f"unknown engine setting: {name}")
    with conn:
        conn.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
            (f"engine.{name}", json.dumps(value)),
        )
