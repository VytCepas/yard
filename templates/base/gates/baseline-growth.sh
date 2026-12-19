#!/usr/bin/env sh
# baseline-growth.sh -- a baseline may shrink, never grow.
#
#   sh gates/baseline-growth.sh     exit 0 ok / UNCHECKED, 1 a baseline grew
#
# Every gates/*baseline* file holds accepted findings so a gate fails only on NEW ones. That
# only protects anything while the file stays honest: a finding "fixed" by adding it to the
# baseline would turn every ratchet green. This gate compares each baseline with the base
# branch's copy and fails when a non-comment line is new (or the whole file is new and has
# rows). The fix is to fix the finding. A deliberate, reviewed growth carries its marker in
# the same change: a NEW comment line in that baseline file reading
#
#   # baseline-growth-ok: <why, and the ticket>
#
# CODEOWNERS covers gates/, so the marker needs the owner's review. Whether the reason fits
# the growth is the reviewer's call: the gate only prints it.
#
# BASE: $BASELINE_BASE, else origin/main. In CI the base branch ($GITHUB_BASE_REF, or main on
# a push) is fetched; CI that cannot read it is RED, never a pass. With no base ref at all
# (a repo with no remote yet) it prints UNCHECKED and exits 0: CI judges it.
set -eu
CHECK_ID=baseline-growth
ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT"

base="${BASELINE_BASE:-}"
if [ -z "$base" ]; then
  if [ -n "${GITHUB_BASE_REF:-}" ] || [ -n "${CI:-}" ]; then
    git fetch --quiet --no-tags --depth=1 origin "${GITHUB_BASE_REF:-main}" 2>/dev/null || true
    base=FETCH_HEAD
  else
    base=origin/main
  fi
fi
if ! git rev-parse --verify --quiet "$base^{commit}" >/dev/null 2>&1; then
  if [ -n "${GITHUB_BASE_REF:-}" ] || [ -n "${CI:-}" ]; then
    printf '[check:%s] RED: cannot read the base branch, so growth cannot be judged.\n' "$CHECK_ID"
    exit 1
  fi
  printf '[check:%s] UNCHECKED: no base ref %s here (CI judges it).\n' "$CHECK_ID" "$base"
  exit 0
fi

tmp=$(mktemp -d "${TMPDIR:-/tmp}/baseline-growth.XXXXXX")
trap 'rm -rf "$tmp"' EXIT
bad=0
for f in gates/*baseline*; do
  [ -f "$f" ] || continue
  grep -v '^[[:space:]]*#' "$f" | grep -v '^[[:space:]]*$' >"$tmp/new.body" || true
  grep '^[[:space:]]*#' "$f" >"$tmp/new.notes" || true
  if git show "$base:$f" >"$tmp/old" 2>/dev/null; then
    grep -v '^[[:space:]]*#' "$tmp/old" | grep -v '^[[:space:]]*$' >"$tmp/old.body" || true
    grep '^[[:space:]]*#' "$tmp/old" >"$tmp/old.notes" || true
  else
    : >"$tmp/old.body"
    : >"$tmp/old.notes"
  fi
  # lines of the file that the base copy does not have
  grep -vxFf "$tmp/old.body" "$tmp/new.body" >"$tmp/grew" || true
  [ -s "$tmp/grew" ] || continue
  grep -vxFf "$tmp/old.notes" "$tmp/new.notes" | grep -E '^[[:space:]]*#[[:space:]]*baseline-growth-ok:[[:space:]]*[^[:space:]]' >"$tmp/marker" || true
  if [ -s "$tmp/marker" ]; then
    printf '[check:%s] %s grew, approved by: %s\n' "$CHECK_ID" "$f" "$(head -n 1 "$tmp/marker" | cut -c1-120)"
    continue
  fi
  bad=1
  printf '[check:%s] RED: %s grew (%s new line(s)) with no new "# baseline-growth-ok: <why>" comment:\n' "$CHECK_ID" "$f" "$(wc -l <"$tmp/grew" | tr -d ' ')"
  head -n 10 "$tmp/grew" | cut -c1-120 | sed 's/^/  + /'
done
if [ "$bad" -ne 0 ]; then
  echo "Fix the finding instead. A deliberate growth adds '# baseline-growth-ok: <why, ticket>' to the baseline."
  exit 1
fi
printf '[check:%s] ok, no baseline grew\n' "$CHECK_ID"
