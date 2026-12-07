"""CLI: python -m mybalance.generator --scenario persona --months 12 --seed 42 --out data/sample/"""

from __future__ import annotations

import argparse
import datetime as dt
import time
from pathlib import Path

from mybalance.generator.check import describe, measure_effects, summary
from mybalance.generator.core import SCENARIOS, generate
from mybalance.generator.outputs import write_all


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description="Generate myBalance sample data.")
    p.add_argument("--scenario", default="all", choices=["all", *SCENARIOS])
    p.add_argument("--months", type=int, default=12)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--end-date", type=dt.date.fromisoformat, default=dt.date.today())
    p.add_argument("--out", type=Path, default=Path("data/sample"),
                   help="folder; each scenario goes in its own subfolder")  # fmt: skip
    p.add_argument("--summary", action="store_true", help="print means by location and weekday")
    args = p.parse_args(argv)
    names = list(SCENARIOS) if args.scenario == "all" else [args.scenario]
    t0 = time.perf_counter()
    for name in names:
        ds = generate(name, args.seed, args.months, args.end_date)
        out = args.out / name if args.out.name != name else args.out
        write_all(ds, out)
        print(f"{name}: {len(ds.observations)} readings, {len(ds.meetings)} meetings -> {out}/")
        if args.summary:
            print()
            print(summary(ds))
            if ds.ground_truth["effects_on"]:
                print("\nMeasured planted effects:")
                print(describe(measure_effects(ds)))
            print()
    print(f"Done in {time.perf_counter() - t0:.1f} s")


if __name__ == "__main__":
    main()
