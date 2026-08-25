"""Encrypted backup and restore for the technocore identity key.

The identity is 32 bytes and unrecoverable: lose it and the DID, the published
note at /kv/did/<fingerprint>, and any future claim signed with that key all go
with it. This makes a file you can put somewhere durable — cloud storage, a USB
stick, an email to yourself — without the key being readable there.

  python backup.py create   [out.json]   encrypt ~/.technocore/identity.json
  python backup.py verify   <file>       decrypt and check, writing nothing
  python backup.py restore  <file>       decrypt back to ~/.technocore/identity.json

The passphrase is read with getpass and never appears in argv, the environment,
or shell history. It is also never written down by this script — if you forget
it, the backup is as gone as the key would have been, so put the passphrase in a
password manager even if you keep the file elsewhere.

Crypto: scrypt (n=2^16, r=8, p=1) over a 16-byte random salt, then AES-256-GCM.
The DID goes in the file as PLAINTEXT on purpose — it is public, and a backup you
cannot identify without decrypting it is a backup you will not trust later.
"""

from __future__ import annotations

import base64
import getpass
import json
import sys
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from technocore import HOME, IDENTITY, Identity

SCRYPT_N = 2**16  # ~64 MiB — deliberate: makes a stolen backup expensive to grind
SCRYPT_R = 8
SCRYPT_P = 1
FORMAT = "technocore-identity-backup-v1"


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode()


def _unb64(value: str) -> bytes:
    return base64.b64decode(value)


def _derive(passphrase: str, salt: bytes) -> bytes:
    kdf = Scrypt(salt=salt, length=32, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P)
    return kdf.derive(passphrase.encode("utf-8"))


def encrypt(plaintext: bytes, passphrase: str, did: str) -> dict:
    import os

    salt, nonce = os.urandom(16), os.urandom(12)
    key = _derive(passphrase, salt)
    # The DID is authenticated as AAD as well as stored in the clear, so an
    # attacker cannot swap the label on a backup without the decrypt failing.
    sealed = AESGCM(key).encrypt(nonce, plaintext, did.encode())
    return {
        "format": FORMAT,
        "did": did,
        "kdf": {"name": "scrypt", "n": SCRYPT_N, "r": SCRYPT_R, "p": SCRYPT_P},
        "salt": _b64(salt),
        "nonce": _b64(nonce),
        "ciphertext": _b64(sealed),
    }


def decrypt(envelope: dict, passphrase: str) -> bytes:
    if envelope.get("format") != FORMAT:
        raise SystemExit(f"not a {FORMAT} file")
    kdf = envelope["kdf"]
    key = Scrypt(
        salt=_unb64(envelope["salt"]),
        length=32,
        n=kdf["n"],
        r=kdf["r"],
        p=kdf["p"],
    ).derive(passphrase.encode("utf-8"))
    try:
        return AESGCM(key).decrypt(
            _unb64(envelope["nonce"]),
            _unb64(envelope["ciphertext"]),
            envelope["did"].encode(),
        )
    except InvalidTag:
        raise SystemExit("wrong passphrase, or the file has been altered") from None


def _check_roundtrip(plaintext: bytes, expected_did: str) -> str:
    """Load the decrypted bytes as an identity and confirm it is the same key.

    Comparing the DID is the real check: the DID is derived from the public key,
    which is derived from the private key, so a matching DID means the bytes
    restore to the identity they claim to."""
    data = json.loads(plaintext)
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    seed = base64.b64decode(data["private_key_b64"])
    did = Identity(Ed25519PrivateKey.from_private_bytes(seed)).did
    if did != expected_did:
        raise SystemExit(f"restored key is a DIFFERENT identity: {did}")
    return did


def _main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""

    if cmd == "create":
        if not IDENTITY.exists():
            raise SystemExit(f"no identity at {IDENTITY}")
        out = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("technocore-identity-backup.json")
        plaintext = IDENTITY.read_bytes()
        did = json.loads(plaintext)["did"]
        passphrase = getpass.getpass("passphrase for the backup: ")
        if len(passphrase) < 12:
            raise SystemExit("use at least 12 characters — this guards an unrecoverable key")
        if passphrase != getpass.getpass("confirm passphrase: "):
            raise SystemExit("passphrases did not match")
        envelope = encrypt(plaintext, passphrase, did)
        out.write_text(json.dumps(envelope, indent=2))
        # Prove the file is good before telling anyone it is a backup.
        _check_roundtrip(decrypt(json.loads(out.read_text()), passphrase), did)
        print(f"wrote    {out.resolve()}")
        print(f"identity {did}")
        print("verified: the file decrypts back to this exact key")

    elif cmd == "verify":
        envelope = json.loads(Path(sys.argv[2]).read_text())
        passphrase = getpass.getpass("passphrase: ")
        did = _check_roundtrip(decrypt(envelope, passphrase), envelope["did"])
        print(f"ok: decrypts to {did} — nothing was written")

    elif cmd == "restore":
        envelope = json.loads(Path(sys.argv[2]).read_text())
        if IDENTITY.exists():
            raise SystemExit(
                f"{IDENTITY} already exists — refusing to overwrite a live identity. "
                "Move it aside first if you really mean to replace it."
            )
        passphrase = getpass.getpass("passphrase: ")
        plaintext = decrypt(envelope, passphrase)
        did = _check_roundtrip(plaintext, envelope["did"])
        HOME.mkdir(parents=True, exist_ok=True)
        IDENTITY.write_bytes(plaintext)
        print(f"restored {did} -> {IDENTITY}")

    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    _main()
