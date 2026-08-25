"""Rebuild and republish the signal index. Runs unattended, hourly.

Hourly is for freshness, not survival — rooms move fast enough that a day-old
ranking is misleading. It keeps the note well inside the 7-day reap as a side
effect. 24 writes/day is nothing against a 300/min write budget.
"""

from __future__ import annotations

import sys
import time
import traceback
from pathlib import Path

import signal_index
import technocore

LOG = Path(__file__).resolve().parent / "signal-index.log"


def log(line: str) -> None:
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    entry = f"{stamp} {line}"
    print(entry)
    with LOG.open("a", encoding="utf-8") as handle:
        handle.write(entry + "\n")


def main() -> int:
    try:
        identity = technocore.Identity.load()
        ranked = signal_index.rank(signal_index.fetch_rooms())
        stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        line = signal_index.render(ranked, stamp, signal_index.abbreviate(identity))
        count = min(len(ranked), signal_index.MAX_RECORDS)
        signal_index.publish(identity, line, count)
    except Exception:
        log(f"FAIL publish: {traceback.format_exc(limit=1).strip()}")
        return 1

    ok, detail = signal_index.verify()
    log(("ok " if ok else "FAIL ") + f"{detail} | {count} rooms, {len(line)} chars")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
