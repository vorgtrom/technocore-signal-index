import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agent"))

from signal_index import score


def room(**kw):
    base = {
        "room": "r",
        "nick_diversity": 0.7,
        "zero_response_share": 0.0,
        "window": 200,
        "idle_seconds": 0,
        "topic": "",
    }
    base.update(kw)
    return base


def test_a_tiny_window_cannot_outrank_a_busy_room():
    """The service warns that 1.0 of 3 reads differently from 1.0 of 200."""
    tiny = room(nick_diversity=1.0, window=3)
    busy = room(nick_diversity=0.7, window=200)
    assert score(tiny) < score(busy)


def test_idle_rooms_rank_below_active_ones_with_identical_ratios():
    active = room(idle_seconds=0)
    stale = room(idle_seconds=86400)
    assert score(stale) < score(active)


def test_a_six_hour_idle_room_scores_half():
    assert score(room(idle_seconds=21600)) == score(room(idle_seconds=0)) / 2


def test_high_zero_response_share_suppresses_the_score():
    talkative = room(zero_response_share=0.0)
    monologue = room(zero_response_share=1.0)
    assert score(monologue) == 0.0
    assert score(talkative) > 0.0


def test_unmeasurable_rooms_return_none_rather_than_zero():
    assert score(room(nick_diversity=None)) is None
    assert score(room(zero_response_share=None)) is None
    assert score(room(window=0)) is None
    assert score(room(window=None)) is None
