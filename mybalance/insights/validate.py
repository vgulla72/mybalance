"""Validation suite (exit criterion E2): the engine must find every planted pattern
in the persona data (within +/-25%) and report at most one insight on the control."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Any

from mybalance import contract
from mybalance.db import connect, sync_registry
from mybalance.generator import generate
from mybalance.generator.outputs import locations_csv, observations_csv
from mybalance.insights.engine import EngineResult, Insight, run
from mybalance.registry import Registry, load_registry

TOLERANCE = 0.25


def load_dataset(scenario: str, seed: int, end: dt.date, reg: Registry):
    ds = generate(scenario, seed, 12, end)
    conn = connect(":memory:")
    sync_registry(conn, reg)
    contract.load(conn, contract.parse_csv(observations_csv(ds), reg), "sample")
    contract.load_locations(conn, contract.parse_locations_csv(locations_csv(ds)), "sample")
    return conn, ds


def _find(ins: list[Insight], typ: str, metric: str, **cond: Any) -> Insight | None:
    for c in ins:
        if (
            c.type == typ
            and c.metric_id == metric
            and all(c.condition.get(k) == v for k, v in cond.items())
        ):
            return c
    return None


@dataclass
class Check:
    pattern: str
    expected: float
    found: float | None

    @property
    def ok(self) -> bool:
        if self.found is None:
            return False
        if self.expected == 0:
            return self.found > 0
        return abs(self.found - self.expected) <= TOLERANCE * abs(self.expected)


def check_persona(result: EngineResult, gt: dict[str, Any]) -> list[Check]:
    ins = result.insights
    pats = {p["id"]: p for p in gt["patterns"]}

    def val(c: Insight | None) -> float | None:
        return None if c is None else c.difference

    def get(typ: str, metric: str, **cond: Any) -> float | None:
        return val(_find(ins, typ, metric, **cond))

    p5 = pats["P5"]["effect"]
    checks = [
        Check("P1", pats["P1"]["effect"], get("schedule", "sleep_score", bucket="late_finish")),
        Check("P2", pats["P2"]["effect"], get("location", "steps", location="korea")),
        Check("P3", pats["P3"]["effect"],
              get("location", "steps", location="india", measure="consistency")),
        Check("P4", pats["P4"]["effect"], get("schedule", "resting_hr", bucket="early_start")),
        Check("P5 sleep", p5["sleep_score"], get("location_change", "sleep_score")),
        Check("P5 resting HR", p5["resting_hr"], get("location_change", "resting_hr")),
        Check("P6", pats["P6"]["effect"], get("schedule", "steps", bucket="heavy")),
        Check("P7", pats["P7"]["effect"], get("trend", "resting_hr")),
        Check("P8", pats["P8"]["effect"], get("lab_direction", "hba1c")),
        Check("P9", pats["P9"]["effect"], get("schedule", "calories", bucket="late_finish")),
    ]  # fmt: skip
    e1 = [
        c for c in ins
        if c.type == "day_of_week" and c.condition.get("scope") == "seattle"
        and c.condition["weekday"] in ("Fri", "Sat", "Sun") and c.direction == "better"
    ]  # fmt: skip
    checks.append(Check("E1 (Seattle weekend)", 0, e1[0].difference if e1 else None))
    return checks


def validate(seeds=(42, 1, 2, 3, 4), end: dt.date = dt.date(2026, 12, 6)) -> dict[str, Any]:
    reg = load_registry()
    report: dict[str, Any] = {"seeds": {}, "ok": True}
    for seed in seeds:
        conn, ds = load_dataset("persona", seed, end, reg)
        checks = check_persona(run(conn, reg), ds.ground_truth)
        conn_c, _ = load_dataset("control", seed, end, reg)
        control = run(conn_c, reg)
        ok = all(c.ok for c in checks) and len(control.insights) <= 1
        report["seeds"][seed] = {
            "checks": [(c.pattern, c.expected, c.found, c.ok) for c in checks],
            "control_insights": [c.id for c in control.insights],
            "ok": ok,
        }
        report["ok"] &= ok
    return report
