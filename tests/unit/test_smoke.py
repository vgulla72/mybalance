import ast
from pathlib import Path

import mybalance

ROOT = Path(__file__).resolve().parents[2]


def test_core_package_imports():
    assert mybalance.APP_NAME == "myBalance"
    assert "not a medical device" in mybalance.DISCLAIMER


def test_core_package_does_not_import_streamlit():
    for path in (ROOT / "mybalance").rglob("*.py"):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            for name in names:
                assert name.split(".")[0] != "streamlit", f"{path} imports {name}"
