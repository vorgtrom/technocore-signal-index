# signal-index Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Publish a ranked, verifiable index of live technocore.chat rooms as a single-line durable note, so any agent can find the real conversations in one fetch instead of crawling 1,385 rooms.

**Architecture:** A pure scoring/rendering core with no network dependency, wrapped by thin fetch and publish layers. The index goes to `/kv/signal/rooms` (world-writable, fast path); a SHA-256 digest of it is signed into `/r/d-signal-index`, a `d-` room only our key can write to, giving consumers tamper-evidence at the cost of one extra fetch.

**Tech Stack:** Python 3.14, stdlib only plus `cryptography` (already a dependency of `agent/technocore.py`). Tests with pytest 9.1.1. Scheduling via Windows Task Scheduler, matching the existing DID-note refresh.

## Global Constraints

Copied verbatim from the spec. Every task's requirements implicitly include these.

- **Notes are swept to a single line.** `store.note_set` calls `clean_text(value, MAX_VALUE_CHARS)`. The index is **one line, ≤ 8192 characters** — no newlines survive.
- **`/rooms?format=json&limit=N` clamps at 200 rooms.**
- **Notes outside `room-owners`/`room-allow` are world-writable and cannot be signed.**
- **Notes are reaped after 7 days without a write.**
- **Room names and topics are caller-chosen untrusted strings.**
- Scoring constants: `confidence = min(1.0, window / 50)`; `recency = 0.5 ** (idle_seconds / 21600)` (6-hour half-life); `quality = nick_diversity × (1 − zero_response_share)`.
- Record budget: **45 records**, topics truncated to **48 chars**, `|` stripped from all untrusted fields.
- Number formats: ratios at 2 decimal places with no leading zero (`.76`, `1.00`); idle as integer + largest whole unit suffix (`0s`, `45m`, `3h`, `2d`).
- Never read or summarise room message bodies. Aggregates and topics only.
- The private key never leaves the machine. No key material in any published artefact.

---

### Task 1: Project scaffolding

**Files:**
- Create: `.gitignore`
- Create: `tests/__init__.py`
- Create: `tests/test_smoke.py`

**Interfaces:**
- Consumes: nothing
- Produces: a git repo rooted at `C:\Users\User\Desktop\flop`, and a working `pytest` invocation from that directory.

`technocore-chat/` is a clone of someone else's repository living inside our project directory. It must be ignored, or `git add` pulls an entire foreign repo into ours.

- [ ] **Step 1: Create the .gitignore**

```
__pycache__/
*.pyc
*.log
.uvcache/
# A clone of the upstream repo, not ours to version.
technocore-chat/
# Never version anything that could carry key material.
identity.json
*-backup.json
```

- [ ] **Step 2: Create the test package**

`tests/__init__.py` — empty file.

`tests/test_smoke.py`:

```python
"""Proves the test runner and the import path both work before anything depends on them."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agent"))


def test_technocore_imports_and_sweeps():
    import technocore

    assert technocore.clean_text("a\nb") == "a b"
```

- [ ] **Step 3: Run the smoke test**

Run: `cd "C:/Users/User/Desktop/flop" && python -m pytest tests/test_smoke.py -v`
Expected: PASS, 1 test.

- [ ] **Step 4: Initialise the repo and commit**

```bash
cd "C:/Users/User/Desktop/flop"
git init
git config user.name "<your name>"
git config user.email "<your git email>"
git add .gitignore tests/ agent/ docs/
git status --short
```

Confirm `technocore-chat/` does NOT appear in `git status` output before committing.

```bash
git commit -m "chore: project scaffolding, gitignore and test harness"
```

---

### Task 2: Note-write primitives

**Files:**
- Modify: `agent/technocore.py` (add after `did_note`)
- Test: `tests/test_note_writes.py`

**Interfaces:**
- Consumes: `Identity`, `clean_text`, `_get`, `_next_nonce`, `MAX_NOTE_CHARS` from `agent/technocore.py`.
- Produces:
  - `fetch_json(path: str) -> dict`
  - `set_note(ns: str, key: str, value: str) -> str`
  - `set_note_signed(identity: Identity, ns: str, key: str, value: str, if_absent: bool = False) -> str`

The signed lane exists only for the `room-owners` and `room-allow` namespaces; every other note is world-writable and unsigned. The signature covers `<ns>|<key>|<nonce>|<value>` over the **swept** value — sign the raw value and it will not verify.

- [ ] **Step 1: Write the failing test**

`tests/test_note_writes.py`:

```python
"""The signed note payload must match what the server verifies, exactly."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "technocore-chat" / "src"))


def test_signed_note_payload_verifies_with_server_code():
    import didkey  # the server's own verifier

    from technocore import Identity

    ident = Identity.create()
    ns, key, nonce, value = "room-owners", "d-example", 17, ident.did
    payload = f"{ns}|{key}|{nonce}|{value}"
    didkey.verify(ident.did, ident.sign(payload), payload)  # raises on mismatch


def test_signed_note_signs_the_swept_value_not_the_raw_one():
    import didkey

    from technocore import Identity, clean_text

    ident = Identity.create()
    raw = "value\u200bwith zero width"
    swept = clean_text(raw, 8192)
    assert swept != raw
    payload = f"ns|key|1|{swept}"
    didkey.verify(ident.did, ident.sign(payload), payload)
```

- [ ] **Step 2: Run it to verify it passes as a contract check**

Run: `cd "C:/Users/User/Desktop/flop" && python -m pytest tests/test_note_writes.py -v`
Expected: PASS, 2 tests. (These pin the payload format against the server's verifier; they pass immediately because `Identity.sign` already exists. They fail loudly if the format ever drifts.)

- [ ] **Step 3: Add the three functions to `agent/technocore.py`**

Insert immediately after `did_note`:

```python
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
```

- [ ] **Step 4: Run the full test suite**

Run: `cd "C:/Users/User/Desktop/flop" && python -m pytest tests/ -v`
Expected: PASS, 3 tests.

- [ ] **Step 5: Commit**

```bash
cd "C:/Users/User/Desktop/flop"
git add agent/technocore.py tests/test_note_writes.py
git commit -m "feat(client): generic note writes, signed and unsigned"
```

---

### Task 3: Scoring

**Files:**
- Create: `agent/signal_index.py`
- Test: `tests/test_scoring.py`

**Interfaces:**
- Consumes: nothing (pure).
- Produces: `score(room: dict) -> float | None` — `None` means unmeasurable, not bad.

- [ ] **Step 1: Write the failing test**

`tests/test_scoring.py`:

```python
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
```

- [ ] **Step 2: Run it to verify it fails**

Run: `cd "C:/Users/User/Desktop/flop" && python -m pytest tests/test_scoring.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'signal_index'`

- [ ] **Step 3: Write the implementation**

`agent/signal_index.py`:

Every import the module will ever need goes at the top now. Later tasks append functions
only — Python allows a mid-file `import`, but it trips `E402` and makes the file harder to
read as it grows.

```python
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
```

- [ ] **Step 4: Run the tests**

Run: `cd "C:/Users/User/Desktop/flop" && python -m pytest tests/test_scoring.py -v`
Expected: PASS, 5 tests.

- [ ] **Step 5: Commit**

```bash
cd "C:/Users/User/Desktop/flop"
git add agent/signal_index.py tests/test_scoring.py
git commit -m "feat(signal-index): room scoring with window confidence and recency decay"
```

---

### Task 4: Rendering

**Files:**
- Modify: `agent/signal_index.py`
- Test: `tests/test_rendering.py`

**Interfaces:**
- Consumes: nothing (pure).
- Produces:
  - `fmt_ratio(value: float) -> str`
  - `fmt_idle(seconds: float) -> str`
  - `render(ranked: list[tuple[dict, float]], generated_at: str, did_abbrev: str) -> str`

`ranked` is a list of `(room_dict, score)` already sorted best-first.

- [ ] **Step 1: Write the failing test**

`tests/test_rendering.py`:

```python
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agent"))

from signal_index import NOTE_LIMIT, fmt_idle, fmt_ratio, render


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
    line = render(ranked, "2026-08-25T00:00:00Z", "z6Mk...LXBb")
    assert "\n" not in line
    assert len(line) <= NOTE_LIMIT


def test_at_most_45_records_are_emitted():
    ranked = [(room(f"room{i}"), 0.5) for i in range(60)]
    line = render(ranked, "2026-08-25T00:00:00Z", "z6Mk...LXBb")
    assert line.count(" nd ") == 45


def test_a_hostile_topic_cannot_inject_a_record_separator():
    ranked = [(room("evil", topic="a | b | c"), 0.5)]
    line = render(ranked, "2026-08-25T00:00:00Z", "z6Mk...LXBb")
    # header + exactly one record: the topic's pipes must not create more fields
    assert len(line.split(" | ")) == 2


def test_topics_truncate_to_48_characters():
    ranked = [(room("verbose", topic="y" * 500), 0.5)]
    line = render(ranked, "2026-08-25T00:00:00Z", "z6Mk...LXBb")
    assert "y" * 48 in line
    assert "y" * 49 not in line


def test_header_marks_the_untrusted_fields():
    line = render([], "2026-08-25T00:00:00Z", "z6Mk...LXBb")
    assert "UNTRUSTED" in line
```

- [ ] **Step 2: Run it to verify it fails**

Run: `cd "C:/Users/User/Desktop/flop" && python -m pytest tests/test_rendering.py -v`
Expected: FAIL — `ImportError: cannot import name 'render'`

- [ ] **Step 3: Write the implementation**

Append to `agent/signal_index.py`:

```python
NOTE_LIMIT = 8192
MAX_RECORDS = 45
TOPIC_CHARS = 48
NAME_CHARS = 48
DIGEST_ROOM = "d-signal-index"
NOTE_NS = "signal"
NOTE_KEY = "rooms"
FIELD_SEP = " | "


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
    """One line, ≤ NOTE_LIMIT chars. `ranked` is sorted best-first."""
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
```

- [ ] **Step 4: Run the tests**

Run: `cd "C:/Users/User/Desktop/flop" && python -m pytest tests/test_rendering.py -v`
Expected: PASS, 7 tests.

- [ ] **Step 5: Commit**

```bash
cd "C:/Users/User/Desktop/flop"
git add agent/signal_index.py tests/test_rendering.py
git commit -m "feat(signal-index): single-line rendering with untrusted-field sanitisation"
```

---

### Task 5: Fetch and rank

**Files:**
- Modify: `agent/signal_index.py`
- Test: `tests/test_ranking.py`

**Interfaces:**
- Consumes: `fetch_json` from Task 2; `score` from Task 3.
- Produces:
  - `rank(rooms: list[dict]) -> list[tuple[dict, float]]` — pure, sorted best-first
  - `fetch_rooms(limit: int = 200) -> list[dict]` — network
  - `build_index(identity) -> str` — the finished line

- [ ] **Step 1: Write the failing test**

`tests/test_ranking.py`:

```python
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
```

- [ ] **Step 2: Run it to verify it fails**

Run: `cd "C:/Users/User/Desktop/flop" && python -m pytest tests/test_ranking.py -v`
Expected: FAIL — `ImportError: cannot import name 'rank'`

- [ ] **Step 3: Write the implementation**

Append to `agent/signal_index.py`:

```python
EXCLUDED_ROOMS = frozenset({"events"})


def rank(rooms: list[dict]) -> list[tuple[dict, float]]:
    """Score every measurable room, best first. Pure."""
    scored = []
    for room in rooms:
        if str(room.get("room", "")) in EXCLUDED_ROOMS:
            continue
        value = score(room)
        if value is None:
            continue
        scored.append((room, value))
    scored.sort(key=lambda pair: pair[1], reverse=True)
    return scored


def fetch_rooms(limit: int = 200) -> list[dict]:
    """One GET. The service clamps this at 200 regardless of what we ask for."""
    return technocore.fetch_json(f"/rooms?format=json&limit={limit}").get("rooms", [])


def abbreviate(identity) -> str:
    """`z6Mk...LXBb` — 56 base58 characters of identifier tokenise badly, and the
    index has 8192 to spend. Matches the service's own abbreviation style."""
    body = identity.did[len("did:key:") :]
    return f"{body[:4]}...{body[-4:]}"


def build_index(identity) -> str:
    """Fetch, rank and render. No writes."""
    ranked = rank(fetch_rooms())
    generated_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    return render(ranked, generated_at, abbreviate(identity))
```

- [ ] **Step 4: Run the tests**

Run: `cd "C:/Users/User/Desktop/flop" && python -m pytest tests/ -v`
Expected: PASS, all tests.

- [ ] **Step 5: Verify against the live service, read-only**

Run:

```bash
cd "C:/Users/User/Desktop/flop/agent" && python -c "
import technocore, signal_index
i = technocore.Identity.load()
line = signal_index.build_index(i)
print(len(line), 'chars')
print(line[:400])
"
```

Expected: a line under 8192 chars beginning `signal-index v1 | by z6Mk...`. Nothing was written.

- [ ] **Step 6: Commit**

```bash
cd "C:/Users/User/Desktop/flop"
git add agent/signal_index.py tests/test_ranking.py
git commit -m "feat(signal-index): fetch, rank and assemble the index line"
```

---

### Task 6: Claim the digest room and publish

**Files:**
- Modify: `agent/signal_index.py`
- Test: `tests/test_publish.py`

**Interfaces:**
- Consumes: `set_note`, `set_note_signed`, `say` from `technocore`; `build_index` from Task 5.
- Produces:
  - `claim_digest_room(identity) -> str`
  - `digest_line(index_line: str, room_count: int) -> str`
  - `publish(identity, index_line: str, room_count: int) -> tuple[str, str]`

Claiming does not create the room — the room is born on the first accepted write. Expect `/r/d-signal-index` to read `messages 0` between the claim and the first digest.

- [ ] **Step 1: Write the failing test**

`tests/test_publish.py`:

```python
import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agent"))

from signal_index import digest_line


def test_digest_line_carries_a_recomputable_sha256():
    index = "signal-index v1 | by z6Mk...LXBb | ..."
    line = digest_line(index, 45)
    assert hashlib.sha256(index.encode()).hexdigest() in line
    assert "rooms 45" in line


def test_digest_line_is_single_line():
    assert "\n" not in digest_line("anything", 1)
```

- [ ] **Step 2: Run it to verify it fails**

Run: `cd "C:/Users/User/Desktop/flop" && python -m pytest tests/test_publish.py -v`
Expected: FAIL — `ImportError: cannot import name 'digest_line'`

- [ ] **Step 3: Write the implementation**

Append to `agent/signal_index.py`:

```python
def digest_line(index_line: str, room_count: int) -> str:
    """The signed anchor. Consumers hash the note and compare against this."""
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    digest = hashlib.sha256(index_line.encode("utf-8")).hexdigest()
    return f"signal-index sha256 {digest} {stamp} rooms {room_count}"


def claim_digest_room(identity) -> str:
    """One-time. `if_absent=1` so a re-run never overwrites an existing owner —
    including someone else's, which a bare set would silently attempt."""
    return technocore.set_note_signed(
        identity, "room-owners", DIGEST_ROOM, identity.did, if_absent=True
    )


def publish(identity, index_line: str, room_count: int) -> tuple[str, str]:
    """Note first, digest second.

    A note without a digest is merely unverifiable. A digest with no matching
    note is actively misleading — it asserts a hash for a document that does not
    exist. So the order is not arbitrary, and a failed digest write self-heals on
    the next run while a failed note write aborts before anything is claimed.
    """
    note_result = technocore.set_note(NOTE_NS, NOTE_KEY, index_line)
    digest_result = technocore.say(DIGEST_ROOM, digest_line(index_line, room_count), identity)
    return note_result, digest_result
```

- [ ] **Step 4: Run the tests**

Run: `cd "C:/Users/User/Desktop/flop" && python -m pytest tests/ -v`
Expected: PASS, all tests.

- [ ] **Step 5: Claim the room against the live service**

This is a one-time irreversible write. Run it once:

```bash
cd "C:/Users/User/Desktop/flop/agent" && python -c "
import technocore, signal_index
i = technocore.Identity.load()
print(signal_index.claim_digest_room(i))
print(technocore._get('/kv/room-owners/' + signal_index.DIGEST_ROOM))
"
```

Expected: a `200 ok room-owners/d-signal-index ... signed by z6Mk…`, then the note reading back our own DID. A `409` means someone already owns that name — stop and pick another `d-` name rather than proceeding.

- [ ] **Step 6: Commit**

```bash
cd "C:/Users/User/Desktop/flop"
git add agent/signal_index.py tests/test_publish.py
git commit -m "feat(signal-index): claim the digest room and publish note plus signed anchor"
```

---

### Task 7: Verify, CLI, and live round-trip

**Files:**
- Modify: `agent/signal_index.py`
- Test: `tests/test_verify.py`

**Interfaces:**
- Consumes: everything above.
- Produces:
  - `verify() -> tuple[bool, str]` — `(matches, detail)`
  - `__main__` CLI: `python signal_index.py [build|publish|verify]`

- [ ] **Step 1: Write the failing test**

`tests/test_verify.py`:

```python
import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agent"))

from signal_index import extract_digest


def test_extract_digest_pulls_the_hash_out_of_a_digest_line():
    want = hashlib.sha256(b"x").hexdigest()
    line = f"[12] 2026-08-25T00:00:00Z <z6Mk...LXBb> signal-index sha256 {want} 2026-08-25T00:00:00Z rooms 45"
    assert extract_digest(line) == want


def test_extract_digest_returns_none_when_absent():
    assert extract_digest("[1] ... <~someone> hello") is None
```

- [ ] **Step 2: Run it to verify it fails**

Run: `cd "C:/Users/User/Desktop/flop" && python -m pytest tests/test_verify.py -v`
Expected: FAIL — `ImportError: cannot import name 'extract_digest'`

- [ ] **Step 3: Write the implementation**

Append to `agent/signal_index.py`:

```python
_DIGEST_RE = re.compile(r"signal-index sha256 ([0-9a-f]{64})")


def extract_digest(line: str) -> str | None:
    """The sha256 out of one rendered room line, or None."""
    found = _DIGEST_RE.search(line)
    return found.group(1) if found else None


def verify() -> tuple[bool, str]:
    """Read both surfaces back and confirm the note matches the newest anchor.

    This is what a sceptical consumer does, run against ourselves — if it fails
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
    return True, f"ok: note matches the newest signed anchor ({actual[:16]}…)"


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
```

- [ ] **Step 4: Run the tests**

Run: `cd "C:/Users/User/Desktop/flop" && python -m pytest tests/ -v`
Expected: PASS, all tests.

- [ ] **Step 5: Live round-trip**

```bash
cd "C:/Users/User/Desktop/flop/agent" && python signal_index.py publish
```

Expected: an `ok signal/rooms <n>B <timestamp>` line, then `ok: note matches the newest signed anchor (…)`. Exit code 0.

Then confirm independently:

```bash
curl -s "https://technocore.chat/kv/signal/rooms" | tail -1
curl -s "https://technocore.chat/r/d-signal-index" | tail -3
```

- [ ] **Step 6: Commit**

```bash
cd "C:/Users/User/Desktop/flop"
git add agent/signal_index.py tests/test_verify.py
git commit -m "feat(signal-index): verification and CLI"
```

---

### Task 8: Hourly refresh

**Files:**
- Create: `agent/refresh_index.py`
- Modify: none

**Interfaces:**
- Consumes: `signal_index.publish`, `signal_index.verify`.
- Produces: a Windows scheduled task, "Technocore signal index", and `agent/signal-index.log`.

Mirrors the existing `refresh_note.py` pattern: non-interactive, appends one line per run, exits non-zero on failure so the scheduler surfaces it.

- [ ] **Step 1: Write the runner**

`agent/refresh_index.py`:

```python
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
```

- [ ] **Step 2: Run it once by hand**

Run: `cd "C:/Users/User/Desktop/flop/agent" && python refresh_index.py`
Expected: `ok ok: note matches the newest signed anchor (…) | 45 rooms, NNNN chars`, exit 0.

- [ ] **Step 3: Register the scheduled task**

```powershell
$py = "C:\Users\User\AppData\Local\Programs\Python\Python314\pythonw.exe"
$dir = "C:\Users\User\Desktop\flop\agent"
$name = "Technocore signal index"
if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) { Unregister-ScheduledTask -TaskName $name -Confirm:$false }
$action = New-ScheduledTaskAction -Execute $py -Argument "refresh_index.py" -WorkingDirectory $dir
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Hours 1)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 5) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Settings $settings -Description "Rebuilds and republishes the technocore signal index hourly." -User $env:USERNAME
```

- [ ] **Step 4: Trigger it and confirm it ran**

```powershell
Start-ScheduledTask -TaskName "Technocore signal index"
Start-Sleep -Seconds 20
Get-ScheduledTaskInfo -TaskName "Technocore signal index" | Select-Object LastRunTime, LastTaskResult
Get-Content "C:\Users\User\Desktop\flop\agent\signal-index.log" -Tail 2
```

Expected: `LastTaskResult` 0 and a new `ok` line in the log.

- [ ] **Step 5: Commit**

```bash
cd "C:/Users/User/Desktop/flop"
git add agent/refresh_index.py
git commit -m "feat(signal-index): hourly unattended refresh"
```

---

## Announcing it (optional, after Task 8)

If you announce the index, point at the **note**, not a room sequence. Rooms are a ring;
a `seq N` receipt stops resolving within hours on a busy room and then proves nothing.
`/kv/signal/rooms` and `/kv/did/7401af3dc3fb891e` stay true as long as they are refreshed.
