"""Gate 3 demo for F0.2: print the registry and a get_daily sample.

Run with: python -m mybalance.demo
Uses an in-memory database; nothing is written to disk.
"""

from pathlib import Path

from mybalance import contract
from mybalance.db import connect, sync_registry
from mybalance.registry import load_registry
from mybalance.store import get_daily

DOC = Path(__file__).resolve().parents[1] / "docs" / "data-contract" / "README.md"


def main() -> None:
    reg = load_registry()
    print(f"Registry: {len(reg)} metrics\n")
    print(f"{'id':<20} {'group':<13} {'kind':<8} {'agg':<5} {'unit':<10} {'good':<8} change")
    for m in reg.list():
        print(
            f"{m.id:<20} {m.group:<13} {m.kind:<8} {m.aggregation:<5} {m.unit:<10} "
            f"{m.good_direction:<8} {m.meaningful_change:g}"
        )

    conn = connect(":memory:")
    sync_registry(conn, reg)
    text = DOC.read_text()
    sample = text.split("```csv\n", 1)[1].split("```", 1)[0]
    res = contract.parse_csv(sample, reg)
    contract.load(conn, res, "csv", "data-contract example")
    print(f"\nImported the data-contract example: {res.report()['rows_loaded']} rows loaded")
    df = get_daily(conn, reg, ["steps", "protein", "bp_systolic", "first_start", "hba1c"])
    print("\nget_daily: apple_health steps beat csv, protein summed, BP averaged, time in minutes:")
    print(df.to_string())


if __name__ == "__main__":
    main()
