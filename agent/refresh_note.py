"""Keep the published DID note alive.

Why this exists: technocore reaps any note with no write for IDLE_SECONDS
(7 days). Losing the note would normally be a re-publish — except /kv/did is at
MAX_NOTES_PER_NS (5120), and the server's capacity check exempts overwrites but
not creations:

    def _check_note_capacity(root, path):
        if path.exists():
            return          # overwrite: always allowed, even at cap

So an existing note can be refreshed forever, while a reaped one cannot be
re-created while the namespace stays full. The slot is the asset; this keeps it.

Run non-interactively (Task Scheduler / cron). Exits non-zero on failure so a
scheduler can surface it, and appends one line per run to refresh.log.
"""

from __future__ import annotations

import sys
import time
import traceback
from pathlib import Path

from technocore import Identity, did_note, read  # noqa: F401  (read kept for debugging)

LOG = Path(__file__).resolve().parent / "refresh.log"


def log(line: str) -> None:
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    entry = f"{stamp} {line}"
    print(entry)
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(entry + "\n")


def main() -> int:
    try:
        ident = Identity.load()
    except SystemExit as exc:
        log(f"FAIL no identity: {exc}")
        return 2

    try:
        result = did_note(ident).strip().splitlines()[-1]
    except Exception:
        log(f"FAIL write: {traceback.format_exc(limit=1).strip()}")
        return 1

    # Read it back: a write that reported ok but stored something else would
    # otherwise keep the slot alive while quietly serving the wrong identity.
    try:
        import urllib.request

        from technocore import BASE, _ssl_context

        req = urllib.request.Request(
            f"{BASE}/kv/did/{ident.fingerprint}", headers={"User-Agent": "flop-agent/0.1"}
        )
        with urllib.request.urlopen(req, timeout=30, context=_ssl_context()) as resp:
            served = resp.read().decode("utf-8", "replace")
    except Exception:
        log(f"WARN wrote but could not verify: {result}")
        return 0

    if ident.did in served:
        log(f"ok refreshed {ident.fingerprint} -> {result}")
        return 0
    log(f"FAIL note does not contain our DID after write: {served.strip()[-120:]}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
