"""Proves the test runner and the import path both work before anything depends on them."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agent"))


def test_technocore_imports_and_sweeps():
    import technocore

    assert technocore.clean_text("a\nb") == "a b"
