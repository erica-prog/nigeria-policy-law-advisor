#!/usr/bin/env bash
# Open, update or close the one issue that says the nightly could not reach
# the Anthropic API (docs/38). Called by the nightly workflow with GH_TOKEN set.
#
#   outage-issue.sh open  "<reason>"   comment on the open issue, or open one
#   outage-issue.sh close              comment and close it, if one is open
set -euo pipefail

title="Nightly: Anthropic API unavailable"
label="eval-outage"
action="${1:?open or close}"
reason="${2:-}"
when="$(date -u +%Y-%m-%dT%H:%MZ)"
number="$(gh issue list --label "$label" --state open --search "$title in:title" --json number --jq '.[0].number')"

case "$action" in
  open)
    body="$(printf 'Nightly run %s on %s could not use the Anthropic API, so the keyed evals did not score anything. This is an account or secret problem, not a regression in the repository.\n\n> %s\n\nCheck the `ANTHROPIC_API_KEY` repository secret and the account'"'"'s credit balance; the issue closes itself on the first nightly run that gets through.' "$GITHUB_RUN_ID" "$when" "$reason")"
    if [ -n "$number" ]; then
      gh issue comment "$number" --body "$body"
    else
      gh label create "$label" --color 5319E7 --description "The nightly could not reach a paid API" 2>/dev/null || true
      gh issue create --title "$title" --label "$label" --body "$body"
    fi
    ;;
  close)
    if [ -n "$number" ]; then
      gh issue close "$number" --comment "Nightly run $GITHUB_RUN_ID on $when reached the Anthropic API again."
    fi
    ;;
  *)
    echo "usage: outage-issue.sh open <reason> | close" >&2
    exit 2
    ;;
esac
