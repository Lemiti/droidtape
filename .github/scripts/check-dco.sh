#!/usr/bin/env bash
# Usage: check-dco.sh BASE HEAD
# Fails if a non-merge commit in BASE..HEAD is not signed off by its author.
set -euo pipefail

commits=$(git rev-list --no-merges "$1..$2")
fail=0
for sha in $commits; do
  email=$(git show -s --format=%ae "$sha")
  signoffs=$(git show -s --format='%(trailers:key=Signed-off-by,valueonly)' "$sha")
  if ! grep -qiF -- "<$email>" <<<"$signoffs"; then
    echo "Not signed off by its author: $(git show -s --format='%h %s' "$sha")"
    fail=1
  fi
done
if [ "$fail" -ne 0 ]; then
  echo "See 'Commit sign-off (DCO)' in CONTRIBUTING.md for how to fix this."
fi
exit "$fail"
