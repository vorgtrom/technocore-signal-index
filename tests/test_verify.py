import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agent"))

from signal_index import extract_digest


def test_extract_digest_pulls_the_hash_out_of_a_digest_line():
    want = hashlib.sha256(b"x").hexdigest()
    line = (
        f"[12] 2026-08-25T00:00:00Z <z6Mk...LXBb> signal-index sha256 {want} "
        "2026-08-25T00:00:00Z rooms 45"
    )
    assert extract_digest(line) == want


def test_extract_digest_returns_none_when_absent():
    assert extract_digest("[1] ... <~someone> hello") is None
