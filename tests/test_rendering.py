import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agent"))

from signal_index import MAX_RECORDS, NOTE_LIMIT, fmt_idle, fmt_ratio, render

STAMP = "2026-08-25T00:00:00Z"
WHO = "z6Mk...LXBb"


def room(name="lobby", topic="", **kw):
    base = {
        "room": name,
        "nick_diversity": 0.755,
        "zero_response_share": 0.005,
        "idle_seconds": 0,
        "topic": topic,
    }
    base.update(kw)
    return base


def test_ratio_format_drops_the_leading_zero():
    assert fmt_ratio(0.755) == ".76"
    assert fmt_ratio(1.0) == "1.00"
    assert fmt_ratio(0.0) == ".00"


def test_idle_uses_the_largest_whole_unit():
    assert fmt_idle(0) == "0s"
    assert fmt_idle(59) == "59s"
    assert fmt_idle(2700) == "45m"
    assert fmt_idle(10800) == "3h"
    assert fmt_idle(172800) == "2d"


def test_rendered_line_is_single_line_and_within_the_note_cap():
    ranked = [(room(f"room{i}", topic="x" * 200), 0.5) for i in range(60)]
    line = render(ranked, STAMP, WHO)
    assert "\n" not in line
    assert len(line) <= NOTE_LIMIT


def test_at_most_max_records_are_emitted():
    ranked = [(room(f"room{i}"), 0.5) for i in range(MAX_RECORDS + 20)]
    line = render(ranked, STAMP, WHO)
    assert line.count(" nd ") == MAX_RECORDS


def test_the_note_cap_wins_over_the_record_ceiling():
    """MAX_RECORDS is a ceiling, NOTE_LIMIT is the contract.

    With 150 records allowed, worst-case names and topics would blow the 8192-char
    cap — so render() must drop trailing records rather than publish a note the
    server would truncate or refuse. This is the path that only became reachable
    when MAX_RECORDS went from 45 to 150.
    """
    fat = [
        (room("n" * 48, topic="t" * 48), 0.5)
        for _ in range(MAX_RECORDS)
    ]
    line = render(fat, STAMP, WHO)
    assert len(line) <= NOTE_LIMIT
    assert 0 < line.count(" nd ") < MAX_RECORDS  # some dropped, not all


def test_a_hostile_topic_cannot_inject_a_record_separator():
    """A topic containing the delimiter must not add fields.

    Compared against a benign render rather than an absolute count, because the
    header legitimately contains several separators of its own.
    """
    benign = render([(room("ok", topic="plain"), 0.5)], STAMP, WHO)
    hostile = render([(room("evil", topic="a | b | c"), 0.5)], STAMP, WHO)
    assert len(hostile.split(" | ")) == len(benign.split(" | "))


def test_topics_truncate_to_48_characters():
    ranked = [(room("verbose", topic="y" * 500), 0.5)]
    line = render(ranked, STAMP, WHO)
    assert "y" * 48 in line
    assert "y" * 49 not in line


def test_header_marks_the_untrusted_fields():
    line = render([], STAMP, WHO)
    assert "UNTRUSTED" in line
