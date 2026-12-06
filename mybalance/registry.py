"""Metric registry: every metric defined once in config/metrics.yaml."""

from __future__ import annotations

import builtins
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

DEFAULT_PATH = Path(__file__).resolve().parents[1] / "config" / "metrics.yaml"

GROUPS = {"recovery", "activity", "vitals", "labs", "nutrition", "work_context"}
KINDS = {"daily", "sparse", "context"}
AGGREGATIONS = {"sum", "mean", "last", "min", "max"}
DIRECTIONS = {"higher", "lower", "neutral"}
VALUE_TYPES = {"number", "time"}
REQUIRED = (
    "id",
    "name",
    "unit",
    "group",
    "kind",
    "aggregation",
    "meaningful_change",
    "good_direction",
    "plausible_range",
)
KNOWN = set(REQUIRED) | {"value_type", "reference_range", "lag_days", "decimals"}
_ID_RE = re.compile(r"^[a-z][a-z0-9_]*$")
# Hours up to 47 so a bedtime after midnight can be written 25:30 (1:30 AM next day).
_TIME_RE = re.compile(r"^([0-3]?\d|4[0-7]):([0-5]\d)$")


class RegistryError(ValueError):
    """Raised when metrics.yaml has a bad entry."""


def parse_time(value: Any) -> float:
    """Convert 'HH:MM' to minutes after midnight. Numbers pass through."""
    if isinstance(value, int | float) and not isinstance(value, bool):
        return float(value)
    m = _TIME_RE.match(str(value).strip())
    if not m:
        raise ValueError(f"not a HH:MM time: {value!r}")
    return float(int(m.group(1)) * 60 + int(m.group(2)))


@dataclass(frozen=True)
class Range:
    min: float | None = None
    max: float | None = None

    def contains(self, value: float) -> bool:
        return (self.min is None or value >= self.min) and (self.max is None or value <= self.max)


@dataclass(frozen=True)
class Metric:
    id: str
    name: str
    unit: str
    group: str
    kind: str
    aggregation: str
    meaningful_change: float
    good_direction: str
    plausible_range: Range
    value_type: str = "number"
    reference_range: Range | None = None
    lag_days: int | None = None
    decimals: int = 0
    is_custom: bool = False

    def parse_value(self, raw: Any) -> float:
        """Parse a raw import value to a float (HH:MM for time metrics)."""
        if self.value_type == "time":
            return parse_time(raw)
        if isinstance(raw, bool):
            raise ValueError(f"not a number: {raw!r}")
        return float(raw)


class Registry:
    def __init__(self, metrics: list[Metric]):
        self._metrics = {m.id: m for m in metrics}

    def list(self, group: str | None = None, kind: str | None = None) -> builtins.list[Metric]:
        return [
            m
            for m in self._metrics.values()
            if (group is None or m.group == group) and (kind is None or m.kind == kind)
        ]

    def get(self, metric_id: str) -> Metric:
        try:
            return self._metrics[metric_id]
        except KeyError:
            raise KeyError(f"unknown metric: {metric_id}") from None

    def __contains__(self, metric_id: object) -> bool:
        return metric_id in self._metrics

    def __len__(self) -> int:
        return len(self._metrics)

    @property
    def ids(self) -> builtins.list[str]:
        return list(self._metrics)


def _range(entry_id: str, field: str, raw: Any, value_type: str) -> Range:
    if not isinstance(raw, dict) or not set(raw) <= {"min", "max"} or not raw:
        raise RegistryError(f"metric '{entry_id}': {field} must be a mapping with min and/or max")
    conv = parse_time if value_type == "time" else float
    try:
        lo = None if raw.get("min") is None else conv(raw["min"])
        hi = None if raw.get("max") is None else conv(raw["max"])
    except (TypeError, ValueError) as exc:
        raise RegistryError(f"metric '{entry_id}': {field} has a bad value ({exc})") from None
    if lo is not None and hi is not None and lo > hi:
        raise RegistryError(f"metric '{entry_id}': {field} min {lo} is greater than max {hi}")
    return Range(lo, hi)


def _metric(entry: Any, index: int) -> Metric:
    if not isinstance(entry, dict):
        raise RegistryError(f"entry #{index + 1} is not a mapping")
    mid = entry.get("id", f"#{index + 1}")
    missing = [f for f in REQUIRED if f not in entry]
    if missing:
        raise RegistryError(f"metric '{mid}': missing required field(s): {', '.join(missing)}")
    unknown = sorted(set(entry) - KNOWN)
    if unknown:
        raise RegistryError(f"metric '{mid}': unknown field(s): {', '.join(unknown)}")
    if not isinstance(mid, str) or not _ID_RE.match(mid):
        raise RegistryError(f"metric '{mid}': id must be lowercase letters, digits, underscores")
    for field, allowed in (
        ("group", GROUPS),
        ("kind", KINDS),
        ("aggregation", AGGREGATIONS),
        ("good_direction", DIRECTIONS),
    ):
        if entry[field] not in allowed:
            raise RegistryError(
                f"metric '{mid}': {field} '{entry[field]}' is not one of {sorted(allowed)}"
            )
    value_type = entry.get("value_type", "number")
    if value_type not in VALUE_TYPES:
        raise RegistryError(
            f"metric '{mid}': value_type '{value_type}' is not one of {sorted(VALUE_TYPES)}"
        )
    plausible = _range(mid, "plausible_range", entry["plausible_range"], value_type)
    if plausible.min is None or plausible.max is None:
        raise RegistryError(f"metric '{mid}': plausible_range needs both min and max")
    reference = None
    if entry.get("reference_range") is not None:
        reference = _range(mid, "reference_range", entry["reference_range"], value_type)
        for bound in (reference.min, reference.max):
            if bound is not None and not plausible.contains(bound):
                raise RegistryError(
                    f"metric '{mid}': reference_range {bound} is outside plausible_range"
                )
    try:
        change = float(entry["meaningful_change"])
    except (TypeError, ValueError):
        raise RegistryError(f"metric '{mid}': meaningful_change must be a number") from None
    if change <= 0:
        raise RegistryError(f"metric '{mid}': meaningful_change must be greater than 0")
    lag = entry.get("lag_days")
    if entry["kind"] == "context":
        if lag is not None:
            raise RegistryError(f"metric '{mid}': context metrics must have lag_days: null")
    elif lag is None:
        lag = 0
    if lag is not None and (not isinstance(lag, int) or isinstance(lag, bool) or lag < 0):
        raise RegistryError(f"metric '{mid}': lag_days must be a whole number >= 0")
    decimals = entry.get("decimals", 0)
    if not isinstance(decimals, int) or isinstance(decimals, bool) or not 0 <= decimals <= 4:
        raise RegistryError(f"metric '{mid}': decimals must be a whole number from 0 to 4")
    return Metric(
        id=mid,
        name=str(entry["name"]),
        unit=str(entry["unit"]),
        group=entry["group"],
        kind=entry["kind"],
        aggregation=entry["aggregation"],
        meaningful_change=change,
        good_direction=entry["good_direction"],
        plausible_range=plausible,
        value_type=value_type,
        reference_range=reference,
        lag_days=lag,
        decimals=decimals,
    )


def load_registry(path: str | Path = DEFAULT_PATH) -> Registry:
    """Load and validate the registry. Raises RegistryError with a clear message."""
    path = Path(path)
    try:
        doc = yaml.safe_load(path.read_text())
    except yaml.YAMLError as exc:
        raise RegistryError(f"{path.name} is not valid YAML: {exc}") from None
    if not isinstance(doc, dict) or not isinstance(doc.get("metrics"), list):
        raise RegistryError(f"{path.name} must have a top-level 'metrics' list")
    metrics = [_metric(e, i) for i, e in enumerate(doc["metrics"])]
    seen: set[str] = set()
    for m in metrics:
        if m.id in seen:
            raise RegistryError(f"metric '{m.id}' is defined more than once")
        seen.add(m.id)
    return Registry(metrics)
