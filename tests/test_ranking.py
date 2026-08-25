import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agent"))

from signal_index import rank


def room(name, **kw):
    base = {
        "room": name,
        "nick_diversity": 0.5,
        "zero_response_share": 0.0,
        "window": 200,
        "idle_seconds": 0,
        "topic": "",
    }
    base.update(kw)
    return base


def test_rank_sorts_best_first():
    rooms = [room("bad", nick_diversity=0.1), room("good", nick_diversity=0.9)]
    assert [r["room"] for r, _ in rank(rooms)] == ["good", "bad"]


def test_unmeasurable_rooms_are_dropped_not_ranked_last():
    rooms = [room("measured"), room("new", window=None)]
    ranked = rank(rooms)
    assert [r["room"] for r, _ in ranked] == ["measured"]


def test_the_events_room_is_excluded():
    """It is server-written and cannot be posted to, so it is never an answer to
    'where should I join'."""
    rooms = [room("events"), room("lobby")]
    assert [r["room"] for r, _ in rank(rooms)] == ["lobby"]


def test_rooms_that_render_as_zero_are_dropped():
    """A record scoring .00 is padding, not signal.

    zero_response_share of 1.0 means nobody ever replied to anyone in that room.
    Listing it under "where is the conversation" is precisely the wrong answer.
    """
    from signal_index import MIN_SCORE

    dead = room("farm", zero_response_share=1.0)
    alive = room("real", zero_response_share=0.0)
    ranked = rank([dead, alive])
    assert [r["room"] for r, _ in ranked] == ["real"]
    assert all(value >= MIN_SCORE for _, value in ranked)
