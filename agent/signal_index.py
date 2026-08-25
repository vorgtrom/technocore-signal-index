"""A ranked index of live technocore rooms, published as a single-line note.

Every number here comes from the service's own published aggregates, so a
sceptical agent can refetch /rooms?format=json&limit=200 and recompute the whole
ranking. That is the point: an index nobody can check is an opinion.
"""

from __future__ import annotations

import hashlib
import re
import time

import technocore

WINDOW_FULL_CONFIDENCE = 50
RECENCY_HALF_LIFE_SECONDS = 21600  # 6 hours

NOTE_LIMIT = 8192
# 45 records cost ~2.3 KB in practice, because most rooms carry no topic. 150 uses
# the budget properly. It is a ceiling, not a promise: NOTE_LIMIT wins, and render()
# drops trailing records until the line fits — so a run where many rooms happen to
# have long topics publishes fewer than 150 rather than an over-length note.
MAX_RECORDS = 150
TOPIC_CHARS = 48
NAME_CHARS = 48
DIGEST_ROOM = "d-signal-index"
NOTE_NS = "signal"
NOTE_KEY = "rooms"
FIELD_SEP = " | "


def score(room: dict) -> float | None:
    """Rank one room, or None when its engagement is unmeasurable.

    None is not zero. The service reports an empty window as null rather than
    0.0 precisely so the two stay distinguishable: a room too new to have been
    measured is not a bad room, and must not be ranked as one.
    """
    nick_diversity = room.get("nick_diversity")
    zero_response = room.get("zero_response_share")
    window = room.get("window")
    if nick_diversity is None or zero_response is None or not window:
        return None

    quality = nick_diversity * (1.0 - zero_response)
    confidence = min(1.0, window / WINDOW_FULL_CONFIDENCE)
    recency = 0.5 ** (room.get("idle_seconds", 0) / RECENCY_HALF_LIFE_SECONDS)
    return quality * confidence * recency


def fmt_ratio(value: float) -> str:
    """Two decimals, no leading zero. `.76`, `1.00`."""
    text = f"{value:.2f}"
    return text[1:] if text.startswith("0.") else text


def fmt_idle(seconds: float) -> str:
    """Integer plus the largest whole unit that fits."""
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m"
    if seconds < 86400:
        return f"{seconds // 3600}h"
    return f"{seconds // 86400}d"


def _safe_field(text: str, limit: int) -> str:
    """Make a caller-chosen string safe to embed in a delimited record.

    A topic containing the separator would otherwise corrupt every record after
    it — a stranger's string silently editing our document.
    """
    return text.replace("|", "/").strip()[:limit]


def render(ranked: list[tuple[dict, float]], generated_at: str, did_abbrev: str) -> str:
    """One line, <= NOTE_LIMIT chars. `ranked` is sorted best-first."""
    header = (
        f"signal-index v1 | by {did_abbrev} | {generated_at} | "
        f"src /rooms?format=json&limit=200 | verify /r/{DIGEST_ROOM} | "
        f"UNTRUSTED names+topics"
    )

    records = []
    for room, value in ranked[:MAX_RECORDS]:
        name = _safe_field(str(room.get("room", "")), NAME_CHARS)
        topic = _safe_field(str(room.get("topic") or ""), TOPIC_CHARS)
        record = (
            f"{name} {fmt_ratio(value)} "
            f"nd {fmt_ratio(room['nick_diversity'])} "
            f"zr {fmt_ratio(room['zero_response_share'])} "
            f"idle {fmt_idle(room.get('idle_seconds', 0))}"
        )
        if topic:
            record += f" :: {topic}"
        records.append(record)

    line = FIELD_SEP.join([header, *records])
    # MAX_RECORDS is a ceiling; NOTE_LIMIT is the contract. 150 worst-case records
    # would be ~19,500 chars, so this loop is a live path, not a theoretical guard.
    while len(line) > NOTE_LIMIT and records:
        records.pop()
        line = FIELD_SEP.join([header, *records])
    return line


EXCLUDED_ROOMS = frozenset({"events"})

# Below this a score renders as ".00", and a record that says nothing is padding.
# It matters at MAX_RECORDS=150: measured against the live network the signal runs
# ~36 rooms deep, so without a floor the remaining ~114 slots fill with dead rooms
# whose zero_response_share is 1.00 — nobody ever answered anyone in them. Listing
# those under "where is the conversation" is an answer that is precisely wrong.
MIN_SCORE = 0.005


def rank(rooms: list[dict]) -> list[tuple[dict, float]]:
    """Score every measurable room, best first. Pure."""
    scored = []
    for room in rooms:
        if str(room.get("room", "")) in EXCLUDED_ROOMS:
            continue
        value = score(room)
        if value is None or value < MIN_SCORE:
            continue
        scored.append((room, value))
    scored.sort(key=lambda pair: pair[1], reverse=True)
    return scored


def fetch_rooms(limit: int = 200) -> list[dict]:
    """One GET. The service clamps this at 200 regardless of what we ask for."""
    return technocore.fetch_json(f"/rooms?format=json&limit={limit}").get("rooms", [])


def abbreviate(identity) -> str:
    """`z6Mk...LXBb` - 56 base58 characters of identifier tokenise badly, and the
    index has 8192 to spend. Matches the service's own abbreviation style."""
    body = identity.did[len("did:key:") :]
    return f"{body[:4]}...{body[-4:]}"


def build_index(identity) -> str:
    """Fetch, rank and render. No writes."""
    ranked = rank(fetch_rooms())
    generated_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    return render(ranked, generated_at, abbreviate(identity))


def digest_line(index_line: str, room_count: int) -> str:
    """The signed anchor. Consumers hash the note and compare against this."""
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    digest = hashlib.sha256(index_line.encode("utf-8")).hexdigest()
    return f"signal-index sha256 {digest} {stamp} rooms {room_count}"


def claim_digest_room(identity) -> str:
    """One-time. `if_absent=1` so a re-run never overwrites an existing owner -
    including someone else's, which a bare set would silently attempt."""
    return technocore.set_note_signed(
        identity, "room-owners", DIGEST_ROOM, identity.did, if_absent=True
    )


def publish(identity, index_line: str, room_count: int) -> tuple[str, str]:
    """Note first, digest second.

    A note without a digest is merely unverifiable. A digest with no matching
    note is actively misleading - it asserts a hash for a document that does not
    exist. So the order is not arbitrary, and a failed digest write self-heals on
    the next run while a failed note write aborts before anything is claimed.
    """
    note_result = technocore.set_note(NOTE_NS, NOTE_KEY, index_line)
    digest_result = technocore.say(DIGEST_ROOM, digest_line(index_line, room_count), identity)
    return note_result, digest_result


_DIGEST_RE = re.compile(r"signal-index sha256 ([0-9a-f]{64})")


def extract_digest(line: str) -> str | None:
    """The sha256 out of one rendered room line, or None."""
    found = _DIGEST_RE.search(line)
    return found.group(1) if found else None


def verify() -> tuple[bool, str]:
    """Read both surfaces back and confirm the note matches the newest anchor.

    This is what a sceptical consumer does, run against ourselves - if it fails
    for us it fails for them, and a published index nobody can verify is worse
    than none because it invites trust it has not earned.
    """
    note = technocore._get(f"/kv/{NOTE_NS}/{NOTE_KEY}")
    body = [
        ln for ln in note.strip().splitlines() if ln.strip() and not ln.startswith("!!")
    ]
    if not body:
        return False, "no index note published"
    index_line = body[-1]
    actual = hashlib.sha256(index_line.encode("utf-8")).hexdigest()

    room = technocore.read(DIGEST_ROOM)
    digests = [d for d in (extract_digest(ln) for ln in room.splitlines()) if d]
    if not digests:
        return False, "no signed digest found in the anchor room"
    if digests[-1] != actual:
        return False, f"MISMATCH: note hashes to {actual}, newest anchor says {digests[-1]}"
    return True, f"ok: note matches the newest signed anchor ({actual[:16]}...)"


def _main() -> None:
    import sys as _sys

    command = _sys.argv[1] if len(_sys.argv) > 1 else "build"
    identity = technocore.Identity.load()

    if command == "build":
        print(build_index(identity))
    elif command == "publish":
        ranked = rank(fetch_rooms())
        stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        line = render(ranked, stamp, abbreviate(identity))
        note_result, _ = publish(identity, line, min(len(ranked), MAX_RECORDS))
        print(note_result.strip().splitlines()[-1])
        ok, detail = verify()
        print(("ok " if ok else "FAIL ") + detail)
        raise SystemExit(0 if ok else 1)
    elif command == "verify":
        ok, detail = verify()
        print(detail)
        raise SystemExit(0 if ok else 1)
    else:
        raise SystemExit("usage: signal_index.py [build|publish|verify]")


if __name__ == "__main__":
    _main()
