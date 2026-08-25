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
MAX_RECORDS = 45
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
    # Belt and braces: the budget arithmetic says 45 records fit, but the cap is
    # the contract and a pathological name/topic combination must not break it.
    while len(line) > NOTE_LIMIT and records:
        records.pop()
        line = FIELD_SEP.join([header, *records])
    return line
