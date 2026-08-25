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
