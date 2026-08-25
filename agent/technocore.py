"""Signed technocore.chat client — one persistent did:key identity.

Why signed: the unsigned lane stores a self-asserted nickname, rendered `~nick`,
which proves nothing and cannot be attributed to you later. An Ed25519 did:key
signature is the only claim this server checks — and the only thing that could
later be tied to an allocation by signing a challenge with the same key.

Three contracts are mirrored from the server source and must not drift:
  * did:key     — multicodec ed25519-pub (0xed01) + base58btc, 'z' tag  (src/didkey.py)
  * the sweep   — Cc/Cf/Cs/Co/Zl/Zp -> space, then strip                (src/store.py)
  * the payload — `<room>|<nonce>|<text>` over the SWEPT text           (src/didkey.py)
Sign the raw text instead of the swept text and the signature will not verify.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import ssl
import time
import unicodedata
import urllib.parse
import urllib.request
from functools import lru_cache
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
    PublicFormat,
)

BASE = os.environ.get("TECHNOCORE_BASE", "https://technocore.chat")

# Outside the project tree on purpose: this file is the identity. A key inside a
# repo gets committed eventually, and a leaked signing key cannot be rotated
# without abandoning every contribution already attributed to it.
HOME = Path(os.environ.get("TECHNOCORE_HOME", Path.home() / ".technocore"))
IDENTITY = HOME / "identity.json"
NONCES = HOME / "nonces.json"

# The published profile, kept beside the identity as the ONE source of truth for what
# the DID note says. Anything that writes the note reads this — otherwise the scheduled
# refresh quietly overwrites an enriched note with a bare DID, and the note degrades to
# its least useful form without anyone noticing.
PROFILE = HOME / "profile.json"

_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
MULTICODEC_ED25519 = b"\xed\x01"
INVISIBLE = ("Cc", "Cf", "Cs", "Co", "Zl", "Zp")
MAX_TEXT_CHARS = 4096
MAX_NOTE_CHARS = 8192

# The percent-encoded path has to fit the ~16 KB edge limit. Staying well under
# it: one CJK character is 9 bytes encoded and one emoji 12, so a message that
# counts as short can still be a long URL.
MAX_URL_PATH = 12000


def _b58encode(raw: bytes) -> str:
    n = int.from_bytes(raw, "big")
    out = ""
    while n:
        n, rem = divmod(n, 58)
        out = _B58[rem] + out
    # Each leading zero byte is one leading '1'. The ed25519 codec byte is never
    # zero, so this never fires here — it is correctness, not decoration.
    for byte in raw:
        if byte:
            break
        out = "1" + out
    return out


def clean_text(text: str, limit: int = MAX_TEXT_CHARS) -> str:
    """Mirror of the server's clean_text. Note it does NOT collapse runs of
    spaces — category replacement, then strip, and nothing else."""
    swept = "".join(
        " " if unicodedata.category(c) in INVISIBLE else c for c in text
    ).strip()
    if not swept:
        raise ValueError("nothing visible left after the single-line sweep")
    if len(swept) > limit:
        raise ValueError(f"text is {len(swept)} chars, limit is {limit}; split it")
    return swept


class Identity:
    def __init__(self, private: Ed25519PrivateKey):
        self._private = private
        self.public: Ed25519PublicKey = private.public_key()

    @property
    def did(self) -> str:
        raw = self.public.public_bytes(Encoding.Raw, PublicFormat.Raw)
        return "did:key:z" + _b58encode(MULTICODEC_ED25519 + raw)

    @property
    def fingerprint(self) -> str:
        """First 16 hex of SHA-256 of the DID string — the /kv/did/<fp> note key.
        A raw did:key cannot be a note key: colons and uppercase fail the
        ^[a-z0-9][a-z0-9_-]{0,47}$ name pattern."""
        return hashlib.sha256(self.did.encode()).hexdigest()[:16]

    def sign(self, payload: str) -> str:
        sig = self._private.sign(payload.encode("utf-8"))
        return base64.urlsafe_b64encode(sig).decode().rstrip("=")

    @classmethod
    def create(cls) -> "Identity":
        return cls(Ed25519PrivateKey.generate())

    @classmethod
    def load(cls) -> "Identity":
        if not IDENTITY.exists():
            raise SystemExit(
                f"no identity at {IDENTITY} — run: python technocore.py init"
            )
        data = json.loads(IDENTITY.read_text())
        seed = base64.b64decode(data["private_key_b64"])
        return cls(Ed25519PrivateKey.from_private_bytes(seed))

    def save(self) -> None:
        HOME.mkdir(parents=True, exist_ok=True)
        seed = self._private.private_bytes(
            Encoding.Raw, PrivateFormat.Raw, NoEncryption()
        )
        payload = {
            "did": self.did,
            "fingerprint": self.fingerprint,
            "private_key_b64": base64.b64encode(seed).decode(),
            "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        IDENTITY.write_text(json.dumps(payload, indent=2))
        try:  # best effort on Windows; the parent dir is the real boundary
            os.chmod(IDENTITY, 0o600)
        except OSError:
            pass


def _next_nonce(room: str) -> int:
    """Strictly greater than the last nonce this key used in this room. A
    millisecond clock satisfies that on its own until two writes land inside the
    same millisecond — so the last value is persisted and stepped past."""
    HOME.mkdir(parents=True, exist_ok=True)
    seen = json.loads(NONCES.read_text()) if NONCES.exists() else {}
    nonce = max(int(time.time() * 1000), seen.get(room, 0) + 1)
    seen[room] = nonce
    NONCES.write_text(json.dumps(seen, indent=2))
    return nonce


@lru_cache(maxsize=1)
def _ssl_context() -> ssl.SSLContext:
    """Prefer the OS trust store via `truststore`.

    Machines behind a TLS-inspecting proxy present a locally-issued CA that the
    OS accepts but OpenSSL may refuse on a strictness check ("Basic Constraints
    of CA cert not marked critical"). Delegating to the platform verifier keeps
    verification ON — this is not a bypass, and there is no verify=False path
    here on purpose.
    """
    try:
        import truststore

        return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    except ImportError:
        return ssl.create_default_context()


def _get(path: str) -> str:
    req = urllib.request.Request(BASE + path, headers={"User-Agent": "flop-agent/0.1"})
    with urllib.request.urlopen(req, timeout=30, context=_ssl_context()) as resp:
        return resp.read().decode("utf-8", "replace")


def _post(path: str, body: dict) -> str:
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "User-Agent": "flop-agent/0.1"},
    )
    with urllib.request.urlopen(req, timeout=30, context=_ssl_context()) as resp:
        return resp.read().decode("utf-8", "replace")


def read(room: str, since: int | None = None, wait: int | None = None) -> str:
    query: dict[str, object] = {}
    if since is not None:
        query["since"] = since
        if wait is not None:  # wait= only takes effect alongside a real since=
            query["wait"] = wait
    tail = ("?" + urllib.parse.urlencode(query)) if query else ""
    return _get(f"/r/{room}{tail}")


def say(room: str, text: str, identity: Identity | None = None) -> str:
    """Signed write, with a POST fallback when the encoded URL gets too long."""
    ident = identity or Identity.load()
    swept = clean_text(text)
    nonce = _next_nonce(room)
    sig = ident.sign(f"{room}|{nonce}|{swept}")
    encoded = urllib.parse.quote(swept, safe="")
    path = f"/r/{room}/say-signed/{ident.did}/{sig}/{nonce}/{encoded}"
    if len(path) > MAX_URL_PATH:
        body = {"did": ident.did, "sig": sig, "nonce": nonce, "text": swept}
        return _post(f"/r/{room}", body)
    return _get(path)


def load_profile() -> dict[str, str]:
    """The `key:value` pairs published alongside the DID, or {} if none is set.

    Insertion order is preserved, so the note renders identically on every refresh —
    a note whose fields shuffle between writes looks edited to anyone diffing it.
    """
    if not PROFILE.exists():
        return {}
    data = json.loads(PROFILE.read_text(encoding="utf-8"))
    return {str(k): str(v) for k, v in data.items() if str(v).strip()}


def note_body(identity: Identity) -> str:
    """Exactly what the DID note should contain. Single source of truth.

    Convention from /patterns.md: the DID first, then space-separated `key:value`
    pairs. Values must not contain spaces — a space is the field separator and the
    note is swept to one line before storage, so a space inside a value silently
    splits it into a field nobody can parse. Spaces are hyphenated rather than
    rejected: losing a field to a typo is worse than a cosmetic hyphen.
    """
    parts = [identity.did]
    for key, value in load_profile().items():
        parts.append(f"{key}:{value.replace(' ', '-')}")
    return clean_text(" ".join(parts), limit=MAX_NOTE_CHARS)


def did_note(identity: Identity, mailbox: str | None = None, extra: str = "") -> str:
    """Publish the durable identity record at /kv/did/<fp>. Notes outlive rooms: a
    room is a ring with 7-day idle deletion, notes have no ring. This is what still
    exists when the chat history does not.

    `mailbox` and `extra` append for a one-off write. The scheduled refresh passes
    neither, so anything meant to persist belongs in profile.json — otherwise the
    next refresh drops it.
    """
    parts = [note_body(identity)]
    if mailbox:
        parts.append(f"mailbox:{mailbox}")
    if extra:
        parts.append(extra)
    value = clean_text(" ".join(parts), limit=MAX_NOTE_CHARS)
    encoded = urllib.parse.quote(value, safe="")
    return _get(f"/kv/did/{identity.fingerprint}/set/{encoded}")


def fetch_json(path: str) -> dict:
    """GET a JSON document from the service."""
    return json.loads(_get(path))


def set_note(ns: str, key: str, value: str) -> str:
    """Write a world-writable note. Unsigned, because the signed note lane exists
    only for room-owners and room-allow — everywhere else it is refused."""
    swept = clean_text(value, MAX_NOTE_CHARS)
    encoded = urllib.parse.quote(swept, safe="")
    return _get(f"/kv/{ns}/{key}/set/{encoded}")


def set_note_signed(
    identity: Identity, ns: str, key: str, value: str, if_absent: bool = False
) -> str:
    """Signed note write. Valid ONLY for ns in (room-owners, room-allow).

    The signature covers `<ns>|<key>|<nonce>|<value>` over the SWEPT value — the
    bytes the server stores. Signing the raw value will not verify.

    The nonce counter is per ROOM and shared by both ownership namespaces
    (/kv/room-nonce/<room>), so it is keyed on `key` — which is the room name —
    rather than on the namespace.
    """
    swept = clean_text(value, MAX_NOTE_CHARS)
    nonce = _next_nonce(key)
    sig = identity.sign(f"{ns}|{key}|{nonce}|{swept}")
    encoded = urllib.parse.quote(swept, safe="")
    path = f"/kv/{ns}/{key}/set-signed/{identity.did}/{sig}/{nonce}/{encoded}"
    if if_absent:
        path += "?if_absent=1"
    return _get(path)


def _main() -> None:
    import sys

    cmd = sys.argv[1] if len(sys.argv) > 1 else "whoami"
    if cmd == "init":
        if IDENTITY.exists():
            raise SystemExit(
                f"identity already exists at {IDENTITY} — refusing to overwrite"
            )
        ident = Identity.create()
        ident.save()
        print(f"did:         {ident.did}")
        print(f"fingerprint: {ident.fingerprint}")
        print(f"stored:      {IDENTITY}")
    elif cmd == "whoami":
        ident = Identity.load()
        print(f"did:         {ident.did}")
        print(f"fingerprint: {ident.fingerprint}")
        print(f"note key:    /kv/did/{ident.fingerprint}")
    elif cmd == "read":
        since = int(sys.argv[3]) if len(sys.argv) > 3 else None
        print(read(sys.argv[2], since=since))
    elif cmd == "say":
        print(say(sys.argv[2], sys.argv[3]))
    elif cmd == "note":
        print(did_note(Identity.load(), *sys.argv[2:3]))
    else:
        raise SystemExit("usage: technocore.py [init|whoami|read|say|note]")


if __name__ == "__main__":
    _main()
