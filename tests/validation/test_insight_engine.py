"""E2 exit criterion: the engine finds every planted pattern and ignores noise."""

import datetime as dt
import time

import pytest

from mybalance.insights.engine import run
from mybalance.insights.validate import check_persona, load_dataset
from mybalance.registry import load_registry

END = dt.date(2026, 12, 6)
REG = load_registry()


@pytest.mark.parametrize("seed", [42, 1, 2, 3, 4])
def test_persona_patterns_found_within_25_percent(seed):
    conn, ds = load_dataset("persona", seed, END, REG)
    checks = check_persona(run(conn, REG), ds.ground_truth)
    bad = [(c.pattern, c.expected, c.found) for c in checks if not c.ok]
    assert not bad


@pytest.mark.parametrize("seed", [42, 1, 2, 3, 4])
def test_control_at_most_one_insight(seed):
    conn, _ = load_dataset("control", seed, END, REG)
    assert len(run(conn, REG).insights) <= 1


def test_full_run_under_3_seconds():
    conn, _ = load_dataset("persona", 42, END, REG)
    t0 = time.perf_counter()
    run(conn, REG)
    assert time.perf_counter() - t0 < 3
