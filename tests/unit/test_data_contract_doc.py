"""The examples in the data contract doc must import cleanly (AC6)."""

import re
from pathlib import Path

from mybalance import contract
from mybalance.registry import load_registry

DOC = Path(__file__).resolve().parents[2] / "docs" / "data-contract" / "README.md"


def block(lang: str) -> str:
    m = re.search(rf"```{lang}\n(.*?)```", DOC.read_text(), re.S)
    assert m, f"no {lang} example in data contract doc"
    return m.group(1)


def test_csv_example_imports_and_covers_every_kind():
    reg = load_registry()
    res = contract.parse_csv(block("csv"), reg)
    assert res.skipped == []
    ids = {o.metric_id for obs in res.observations_by_source.values() for o in obs}
    kinds = {reg.get(i).kind for i in ids}
    assert kinds == {"daily", "sparse", "context"}
    assert any(reg.get(i).value_type == "time" for i in ids)


def test_json_example_imports():
    res = contract.parse_json(block("json"), load_registry())
    assert res.skipped == [] and res.rows_loaded == 6


def test_locations_example_imports():
    res = contract.parse_locations_csv(block("locations"))
    assert res.skipped == [] and len(res.days) == 4
