"""Honest status for the technocore-chat pull requests.

`gh pr status` reports "Checks passing" when the only registered check is a
SKIPPED third-party one and the real CI has never run — which is the state a
first-time fork contributor sits in until a maintainer approves workflows. This
reads the workflow run itself, so `action_required` is reported as what it is:
not passing, not failing, not yet run.

  python pr-watch.py            once
  python pr-watch.py --watch    every 5 minutes until something changes
"""

from __future__ import annotations

import json
import subprocess
import sys
import time

REPO = "flop-labs/technocore-chat"
PRS = (63, 64)

CI_MEANING = {
    "action_required": "NOT RUN — waiting for a maintainer to approve workflows",
    "success": "PASSED",
    "failure": "FAILED — needs attention",
    "cancelled": "cancelled",
    "skipped": "skipped",
    None: "in progress",
}


def gh(*args: str) -> str:
    out = subprocess.run(
        ["gh", *args], capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    if out.returncode:
        raise SystemExit(f"gh failed: {out.stderr.strip()[:200]}")
    return out.stdout


def snapshot() -> dict:
    state = {}
    for n in PRS:
        pr = json.loads(
            gh(
                "pr", "view", str(n), "--repo", REPO, "--json",
                "state,reviewDecision,comments,reviews,headRefName,title",
            )
        )
        # Filter server-side by branch. Selecting head_branch out of a paged
        # ?event=pull_request listing looks equivalent and is not: this repo is busy
        # enough that our runs leave page 1 within hours, after which the filter
        # matches nothing and reports "not run" forever.
        runs = json.loads(
            gh(
                "api",
                f"repos/{REPO}/actions/runs?branch={pr['headRefName']}",
                "--jq",
                "[.workflow_runs[] | {name, status, conclusion}]",
            )
            or "[]"
        )
        ci = next((r for r in runs if r["name"] == "CI"), None)
        state[n] = {
            "title": pr["title"],
            "state": pr["state"],
            "review": pr.get("reviewDecision") or "none",
            "comments": [
                {"who": c["author"]["login"], "text": c["body"][:160]} for c in pr["comments"]
            ],
            "reviews": [
                {"who": r["author"]["login"], "verdict": r["state"]} for r in pr["reviews"]
            ],
            "ci": None if ci is None else (ci["conclusion"] if ci["status"] == "completed" else None),
        }
    return state


def render(state: dict) -> None:
    for n, s in state.items():
        print(f"#{n}  {s['title'][:62]}")
        print(f"     state {s['state']} · review {s['review']} · CI {CI_MEANING.get(s['ci'], s['ci'])}")
        for r in s["reviews"]:
            print(f"     review by {r['who']}: {r['verdict']}")
        for c in s["comments"]:
            print(f"     comment by {c['who']}: {c['text']}")
        print()


def _signature(state: dict) -> str:
    """What counts as a change worth waking someone for."""
    return json.dumps(
        {
            n: (s["state"], s["review"], s["ci"], len(s["comments"]), len(s["reviews"]))
            for n, s in state.items()
        },
        sort_keys=True,
    )


if __name__ == "__main__":
    current = snapshot()
    render(current)
    if "--watch" not in sys.argv:
        raise SystemExit(0)

    base = _signature(current)
    print("watching every 5 minutes — Ctrl-C to stop\n")
    while True:
        time.sleep(300)
        latest = snapshot()
        if _signature(latest) != base:
            print("\a=== CHANGED ===")
            render(latest)
            base = _signature(latest)
        else:
            print(f"[{time.strftime('%H:%M')}] no change", flush=True)
