#!/usr/bin/env bash
# Download the cluster results of every successful `cluster` workflow run on main into OUT/<run id>/, for
# `gsb repeats`. Runs before SINCE are left out: 38889757797 is the first run after both kwok fixes
# (docs/cluster-runs.md#how-a-run-is-checked). Runs already downloaded are kept, and runs whose artifacts have
# expired are named and passed over. Needs an authenticated gh.
# GSB_BRANCH picks another branch, for a dispatch that ran every stack several times (`repeats` input) before merging;
# a dispatch's repeats arrive as OUT/<run id>/cluster-<stack>-r<n>/, which gsb repeats reads as separate runs.
# GitHub keeps workflow artifacts for 90 days, which is why results/cluster/repeats.json keeps every run's numbers.
set -euo pipefail
out="${1:-cluster-runs}"
since="${2:-38889757797}"
repo="${GSB_REPO:-sunilmehta-si/k8s-gpu-scheduler-benchmark}"
mkdir -p "$out"
branch="${GSB_BRANCH:-main}"
ids=$(gh run list --repo "$repo" --workflow cluster --branch "$branch" --status success --limit 500 \
  --json databaseId --jq ".[] | select(.databaseId >= $since) | .databaseId")
for id in $ids; do
  [ -d "$out/$id" ] && continue
  echo "fetching run $id" >&2
  rm -rf "$out/$id.partial"     # left by a fetch that was cut off: gh refuses to write over its files
  if ! err="$(gh run download "$id" --repo "$repo" --dir "$out/$id.partial" --pattern 'cluster-*' 2>&1 >/dev/null)"; then
    echo "run $id: $err" >&2
    # gh's answer when every artifact of the run has expired. The runs after it in the list are still fetched.
    [[ "$err" == *"no valid artifacts found"* ]] || exit 1
    rm -rf "$out/$id.partial"
    continue
  fi
  mv "$out/$id.partial" "$out/$id"
done
