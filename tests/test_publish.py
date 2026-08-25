import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agent"))

from signal_index import digest_line


def test_digest_line_carries_a_recomputable_sha256():
    index = "signal-index v1 | by z6Mk...LXBb | ..."
    line = digest_line(index, 45)
    assert hashlib.sha256(index.encode()).hexdigest() in line
    assert "rooms 45" in line


def test_digest_line_is_single_line():
    assert "\n" not in digest_line("anything", 1)
