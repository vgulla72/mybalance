"""SQLite storage: connection and versioned migrations."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from mybalance.registry import Registry

DEFAULT_DB = Path(__file__).resolve().parents[1] / "data" / "mybalance.sqlite"

# Each migration moves the schema from version N-1 to N. Never edit a shipped
# migration; append a new one.
MIGRATIONS: list[str] = [
    # v1
    """
    CREATE TABLE metric_def (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        unit TEXT NOT NULL,
        metric_group TEXT NOT NULL,
        kind TEXT NOT NULL,
        value_type TEXT NOT NULL,
        aggregation TEXT NOT NULL,
        meaningful_change REAL NOT NULL,
        good_direction TEXT NOT NULL,
        ref_min REAL, ref_max REAL,
        plausible_min REAL NOT NULL, plausible_max REAL NOT NULL,
        lag_days INTEGER,
        decimals INTEGER NOT NULL,
        is_custom INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE import_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        started_at TEXT NOT NULL,
        source TEXT NOT NULL,
        file_name TEXT,
        rows_read INTEGER NOT NULL DEFAULT 0,
        rows_loaded INTEGER NOT NULL DEFAULT 0,
        rows_skipped INTEGER NOT NULL DEFAULT 0,
        report_json TEXT
    );
    CREATE TABLE observation (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        date TEXT NOT NULL,
        metric_id TEXT NOT NULL,
        value REAL NOT NULL,
        source TEXT NOT NULL,
        import_id INTEGER REFERENCES import_log(id)
    );
    CREATE INDEX observation_lookup ON observation (metric_id, date, source);
    CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT);
    """,
    # v2: where the person worked each day (location + IANA timezone)
    """
    CREATE TABLE day_context (
        date TEXT NOT NULL,
        location TEXT NOT NULL,
        timezone TEXT NOT NULL,
        source TEXT NOT NULL,
        import_id INTEGER REFERENCES import_log(id),
        PRIMARY KEY (date, source)
    );
    """,
]


def connect(path: str | Path = DEFAULT_DB) -> sqlite3.Connection:
    """Open (creating if needed) the database and bring it to the latest schema."""
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.execute("PRAGMA foreign_keys = ON")
    migrate(conn)
    return conn


def schema_version(conn: sqlite3.Connection) -> int:
    conn.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)")
    row = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()
    return int(row[0] or 0)


def migrate(conn: sqlite3.Connection) -> int:
    """Apply pending migrations. Safe to run repeatedly (no-op when current)."""
    current = schema_version(conn)
    for version, script in enumerate(MIGRATIONS, start=1):
        if version <= current:
            continue
        with conn:
            conn.executescript(
                "BEGIN;" + script + f"INSERT INTO schema_version VALUES ({version});COMMIT;"
            )
    return schema_version(conn)


def sync_registry(conn: sqlite3.Connection, registry: Registry) -> None:
    """Mirror the YAML registry into metric_def (custom metrics are left alone)."""
    rows = [
        (
            m.id, m.name, m.unit, m.group, m.kind, m.value_type, m.aggregation,
            m.meaningful_change, m.good_direction,
            m.reference_range.min if m.reference_range else None,
            m.reference_range.max if m.reference_range else None,
            m.plausible_range.min, m.plausible_range.max, m.lag_days, m.decimals,
        )
        for m in registry.list()
    ]  # fmt: skip
    with conn:
        conn.execute("DELETE FROM metric_def WHERE is_custom = 0")
        conn.executemany("INSERT INTO metric_def VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0)", rows)
