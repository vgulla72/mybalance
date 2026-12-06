"""CLI: python -m mybalance.insights [--scenario persona|control] [--seed 42] [--validate]

Runs the engine on generated sample data (in memory) and prints the ranked insights.
"""

from __future__ import annotations

import argparse
import datetime as dt
import time

from mybalance.insights.engine import run
from mybalance.insights.validate import load_dataset, validate
from mybalance.registry import load_registry


def _fmt(c) -> str:
    cond = ", ".join(f"{k}={v}" for k, v in c.condition.items() if k not in ("readings",))
    p = "" if c.p_value is None else f" p={c.p_value:.4f}"
    unit = "" if c.unit == "x sd" else f" {c.unit}"
    return (f"{c.rank_score:5.2f}  {c.type:<15} {c.metric_id:<13} {c.difference:+9.2f}{unit}"
            f"  ({c.direction}; n={c.n_in}/{c.n_out}{p})  [{cond}]")  # fmt: skip


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Run the myBalance insight engine on sample data.")
    ap.add_argument("--scenario", default="persona")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--end-date", type=dt.date.fromisoformat, default=dt.date(2026, 12, 6))
    ap.add_argument("--validate", action="store_true", help="run the E2 validation suite")
    args = ap.parse_args(argv)
    if args.validate:
        report = validate(end=args.end_date)
        for seed, r in report["seeds"].items():
            print(f"seed {seed}: {'PASS' if r['ok'] else 'FAIL'}")
            for pattern, expected, found, ok in r["checks"]:
                f = "not found" if found is None else f"{found:+.2f}"
                print(
                    f"   {'ok ' if ok else 'BAD'} {pattern:<22} expected {expected:+.2f}  found {f}"
                )
            print(f"   control insights: {len(r['control_insights'])} {r['control_insights']}")
        print("\nVALIDATION", "PASSED" if report["ok"] else "FAILED")
        return
    reg = load_registry()
    conn, _ = load_dataset(args.scenario, args.seed, args.end_date, reg)
    t0 = time.perf_counter()
    res = run(conn, reg)
    took = time.perf_counter() - t0
    print(f"{len(res.insights)} insights from {res.n_tests} tests in {took:.2f} s "
          f"({args.scenario}, seed {args.seed})\n")  # fmt: skip
    print(" rank  type            metric        difference")
    for c in res.insights:
        print(_fmt(c))
        if c.related_insight_ids:
            print(f"        related: {', '.join(c.related_insight_ids)}")


if __name__ == "__main__":
    main()
