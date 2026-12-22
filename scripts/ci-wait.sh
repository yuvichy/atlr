#!/usr/bin/env bash
# Push a branch, then wait for the CI run on its exact head commit.
#
#   scripts/ci-wait.sh <branch>
#
# Exits 0 only when that run succeeds. On failure it prints the tail of the failed steps' log.
# The full suite (≈6,000 tests, ~600 of them in headless Chromium) runs on GitHub's free
# runners instead of the laptop; see CONTRIBUTING.md ("How changes are merged").
set -euo pipefail

branch=${1:?usage: scripts/ci-wait.sh <branch>}
repo=${CI_REPO:-$(gh repo view --json nameWithOwner --jq .nameWithOwner)}
sha=$(git rev-parse --verify "refs/heads/$branch^{commit}")

git -c http.postBuffer=157286400 push -q origin "$branch"

# The run appears a few seconds after the push: wait up to 5 minutes for the one on this SHA.
run=""
for _ in $(seq 60); do
  run=$(gh run list -R "$repo" --workflow ci.yml --event push --commit "$sha" \
    --json databaseId --jq '.[0].databaseId // empty')
  [ -n "$run" ] && break
  sleep 5
done
if [ -z "$run" ]; then
  echo "ci-wait: no CI run for $branch@${sha:0:12} after 5 minutes" >&2
  exit 1
fi

url=$(gh run view "$run" -R "$repo" --json url --jq .url)
echo "ci-wait: $branch@${sha:0:12} -> $url"
if gh run watch "$run" -R "$repo" --exit-status --compact --interval 20 >/dev/null; then
  echo "ci-wait: green ($url)"
  exit 0
fi

echo "ci-wait: CI failed for ${sha:0:12} ($url)" >&2
log=$(gh run view "$run" -R "$repo" --log-failed 2>&1 || true)
# the failing tests and their assertion lines first (a shard's coverage table is long), then
# the very end of the log for anything that is not a test failure
echo "---- failures" >&2
grep -E "(FAILED |ERROR |Error:|[[:space:]]E[[:space:]]{2,}|_{5,} test)" <<<"$log" | tail -n 80 >&2 || true
echo "---- end of the failed log" >&2
tail -n 40 <<<"$log" >&2
exit 1
