"""The signed note payload must match what the server verifies, exactly."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "technocore-chat" / "src"))


def test_signed_note_payload_verifies_with_server_code():
    import didkey  # the server's own verifier

    from technocore import Identity

    ident = Identity.create()
    ns, key, nonce, value = "room-owners", "d-example", 17, ident.did
    payload = f"{ns}|{key}|{nonce}|{value}"
    didkey.verify(ident.did, ident.sign(payload), payload)  # raises on mismatch


def test_signed_note_signs_the_swept_value_not_the_raw_one():
    import didkey

    from technocore import Identity, clean_text

    ident = Identity.create()
    raw = "value​with zero width"
    swept = clean_text(raw, 8192)
    assert swept != raw
    payload = f"ns|key|1|{swept}"
    didkey.verify(ident.did, ident.sign(payload), payload)
