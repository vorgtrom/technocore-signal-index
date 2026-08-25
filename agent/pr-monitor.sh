#!/usr/bin/env bash
# Emit one line whenever a technocore-chat PR moves. Silence means nothing changed.
#
# Coverage matters more than tidiness: this must speak up on FAILURE as loudly as on
# success, or a red CI run looks identical to a quiet one. The snapshot therefore carries
# the CI conclusion whatever it is, the PR state (close/merge is movement), the review
# decision, and the comment/review counts.
#
# The CI query filters by ?branch=. Do NOT go back to ?event=pull_request&per_page=N and
# select on head_branch: this repo is busy enough that our runs fall off the first page
# within hours, and the filter then matches nothing and reports "none" forever — a monitor
# that is silent because it is broken, which is the worst kind.
#
# Transient gh/network failures must not kill the watch, hence `|| true` and the empty
# guards: a dropped poll is a skipped tick, not the end of the monitor.

REPO="flop-labs/technocore-chat"
PRS="63 64"
INTERVAL=120   # remote API: keep well clear of rate limits

snapshot() {
  local n line state review comments reviews branch ci
  for n in $PRS; do
    line=$(gh pr view "$n" --repo "$REPO" \
             --json state,reviewDecision,comments,reviews,headRefName \
             --jq '"\(.state)|\(.reviewDecision)|\(.comments|length)|\(.reviews|length)|\(.headRefName)"' \
           2>/dev/null) || true
    [ -z "$line" ] && continue          # failed poll: skip this PR this tick
    IFS='|' read -r state review comments reviews branch <<< "$line"
    [ -z "$review" ] && review="none"   # the API returns "" not null before any review
    ci=$(gh api "repos/$REPO/actions/runs?branch=$branch" \
           --jq '[.workflow_runs[] | (if .status=="completed" then .conclusion else .status end)][0] // "none"' \
         2>/dev/null) || true
    [ -z "$ci" ] && ci="unknown"
    echo "#$n state=$state review=$review comments=$comments reviews=$reviews ci=$ci"
  done
}

latest_comment() {
  gh pr view "$1" --repo "$REPO" --json comments \
    --jq 'if (.comments|length) > 0 then .comments[-1] | "    latest comment by \(.author.login): \(.body[0:220])" else empty end' \
  2>/dev/null || true
}

prev=$(snapshot)
if [ -n "$prev" ]; then
  echo "armed: watching #63 and #64 every ${INTERVAL}s. baseline:"
  echo "$prev"
else
  echo "armed, but the first poll failed — will retry each tick"
fi

while true; do
  sleep "$INTERVAL"
  cur=$(snapshot)
  [ -z "$cur" ] && continue             # whole poll failed; try again next tick
  if [ "$cur" != "$prev" ]; then
    echo "=== PR ACTIVITY ==="
    while IFS= read -r row; do
      n=${row%% *}
      old=$(echo "$prev" | grep -F "$n " || true)
      if [ "$row" != "$old" ]; then
        echo "was: ${old:-<not seen last tick>}"
        echo "now: $row"
        latest_comment "${n#\#}"
      fi
    done <<< "$cur"
    prev=$cur
  fi
done
