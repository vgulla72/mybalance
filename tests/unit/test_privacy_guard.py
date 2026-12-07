import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "check_no_data_files", ROOT / "scripts" / "check_no_data_files.py"
)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


def test_blocks_data_files_outside_fixtures():
    paths = ["data/export.xml", "foo.csv", "x/cal.ics", "export.ZIP", "mybalance/a.py"]
    assert guard.find_violations(paths) == ["data/export.xml", "foo.csv", "x/cal.ics", "export.ZIP"]


def test_allows_fixtures():
    assert guard.find_violations(["tests/fixtures/sample.csv", "tests/fixtures/e.xml"]) == []
