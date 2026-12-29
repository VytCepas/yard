#!/usr/bin/env sh
# doc-check.sh -- docs front matter and generated-file headers, judged by the standard's doc-shape.sh, as a ratchet.
#
#   sh gates/doc-check.sh             judge the tree; exit 0 clean, 1 red, 3 UNCHECKED
#   sh gates/doc-check.sh --seed      write gates/doc.baseline from today's findings
#                                     (adoption only: refuses a baseline that already has rows); a file behind it lists
#                                     what the scaffold laid, one path a line
#   sh gates/doc-check.sh --strict    any finding is red, baseline or not (a repo with nothing to carry runs this)
#
# THE JUDGES are vendor/naming/doc-shape.sh (docs/**/*.md carry kind, owner and status; a generated-by header
# equals its contracts/fresh-checks.tsv row) and vendor/naming/doc-fresh-verify.sh (is each generated file
# current). Both ship in the vendored package, so CI needs no checkout of the standard. DOC_ROOT=<dir>
# judges <dir> while the judges stay the ones beside this script. No vendored package: UNCHECKED, exit 3.
#
# THE RATCHET is naming-check.sh's. gates/doc.baseline holds one doc-shape finding per line (`id TAB path`):
#   NEW    a finding that no line covers                   -> red: fix the doc
#   STALE  a line whose finding no longer occurs           -> red: delete it
# The baseline only shrinks. A new finding is fixed, never added by hand to the file. A line with a `*` is a form that
# the docs had when the gate came (`docs/*.md`): it covers new pages of that form too (gates/baseline-match.sh). A stale
# generated file (doc-fresh-verify) is red with no baseline: regenerate it.
set -eu
PKG_HOME=$(cd "$(dirname "$0")/.." && pwd)
ROOT=$(cd "${DOC_ROOT:-$PKG_HOME}" && pwd)
V="$PKG_HOME/vendor/naming"
unchecked() { printf 'doc-check: UNCHECKED, %s\n' "$1" >&2; exit 3; }
for f in doc-shape.sh doc-fresh-verify.sh; do
  [ -f "$V/$f" ] || unchecked "vendor/naming/$f is missing (re-vendor: sh <standard checkout>/bin/standard-vendor.sh .)"
done
MATCH="$PKG_HOME/gates/baseline-match.sh"
[ -f "$MATCH" ] || unchecked "gates/baseline-match.sh is missing (project-init upgrade --apply --accept-new naming-gate)"
# match OUT MODE...: a matcher that stops, or that is empty, has not found "nothing".
match() { to="$1"; shift; { sh "$MATCH" "$@" "$to" && [ -f "$to" ]; } || unchecked "gates/baseline-match.sh gave no answer"; }
BASELINE="${DOC_BASELINE:-$ROOT/gates/doc.baseline}"
MODE=ratchet
case "${1:-}" in
  "") ;;
  --seed) MODE=seed; OWN="${2:-/dev/null}" ;;
  --strict) MODE=strict ;;
  *) printf 'usage: sh gates/doc-check.sh [--seed [FILE]|--strict]\n' >&2; exit 2 ;;
esac

T=$(mktemp -d "${TMPDIR:-/tmp}/doc-check.XXXXXX")
trap 'rm -rf "$T"' EXIT INT TERM HUP
# doc-shape reads generated-by headers with `git grep`, which sees only the index: a file not added yet would
# read as headerless, and a baseline seeded that way goes stale at `git add` (PI-1183). So it judges a
# throwaway copy of the index that also lists the untracked files; the real index is left alone. Only where the
# root is the repository's top level: elsewhere doc-shape reads the files themselves.
shape() (
  if [ "$(git -C "$ROOT" rev-parse --show-toplevel 2> /dev/null)" = "$(cd "$ROOT" && pwd -P)" ]; then
    index=$(cd "$ROOT" && git rev-parse --git-path index) || exit 3
    (cd "$ROOT" && { [ ! -f "$index" ] || cp "$index" "$T/index"; }) || exit 3
    GIT_INDEX_FILE="$T/index"; export GIT_INDEX_FILE
    git -C "$ROOT" add --intent-to-add --all -- . > /dev/null || exit 3
  fi
  sh "$V/doc-shape.sh" --root "$ROOT" --registry "$V/registry" "$@"
)

rc=0
if [ "$MODE" = strict ]; then
  src=0
  shape --strict || src=$?
  [ "$src" -le 1 ] || unchecked "doc-shape exited $src"
  rc=$src
  if [ -f "$ROOT/contracts/fresh-checks.tsv" ]; then
    sh "$V/doc-fresh-verify.sh" --root "$ROOT" || rc=1
  fi
  exit "$rc"
fi

src=0
shape --format findings > "$T/out" 2> "$T/err" || src=$?
if [ "$src" -gt 1 ]; then
  cat "$T/err" >&2
  unchecked "doc-shape exited $src"
fi
# One `id TAB path` per finding; the A/V column is the control's mode, which may change without the finding changing.
awk -F'\t' 'NF >= 3 { print $2 "\t" $3 }' "$T/out" | LC_ALL=C sort -u > "$T/now"

if [ "$MODE" = seed ]; then
  if [ -f "$BASELINE" ] && grep -q -v -e '^#' -e '^[[:space:]]*$' "$BASELINE"; then
    printf 'doc-check: %s already has rows; --seed is for adoption and will not overwrite them\n' "$BASELINE" >&2
    exit 2
  fi
  (cd "$ROOT" && find docs -type f) > "$T/paths" 2> /dev/null || :
  match "$T/rows" --seed "$T/now" "$T/paths" "$OWN"
  mkdir -p "$(dirname "$BASELINE")"
  {
    printf '# doc baseline: findings the docs carried when the doc gate became a ratchet. id TAB path.\n'
    printf '# This file only SHRINKS: a line whose finding no longer occurs turns the gate red until it is\n'
    printf '# deleted; a new finding is fixed, never added here. Seed it once with: sh gates/doc-check.sh --seed\n'
    printf '# A line with a * is a form the docs had: it covers new pages of that form too.\n'
    LC_ALL=C sort "$T/rows"
  } > "$BASELINE"
  printf 'doc-check: seeded %s with %s finding(s)\n' "$BASELINE" "$(wc -l < "$T/now" | tr -d ' ')" >&2
  exit 0
fi

[ -f "$BASELINE" ] || {
  printf 'doc-check: RED, no baseline at %s. An empty file is a valid baseline; a missing one is not (seed: sh gates/doc-check.sh --seed).\n' "$BASELINE" >&2
  exit 1
}
grep -v -e '^#' -e '^[[:space:]]*$' "$BASELINE" | LC_ALL=C sort -u > "$T/base" || :
match "$T/new" --new "$T/now" "$T/base" "$ROOT"
match "$T/stale" --stale "$T/now" "$T/base" "$ROOT"
nn=$(wc -l < "$T/new" | tr -d ' ')
ns=$(wc -l < "$T/stale" | tr -d ' ')
nb=$(wc -l < "$T/base" | tr -d ' ')
nnow=$(wc -l < "$T/now" | tr -d ' ')

[ "$nn" -eq 0 ] || { printf 'NEW (fix the doc; do not baseline it):\n'; match "$T/why" --why "$T/new" "$T/err"; cat "$T/why"; }
[ "$ns" -eq 0 ] || { printf 'STALE (fixed; delete these lines from %s):\n' "$BASELINE"; sed 's/^/  /' "$T/stale"; }
printf 'doc-check: %s finding(s) now, %s baselined, %s new, %s stale\n' "$nnow" "$nb" "$nn" "$ns"
[ "$nn" -eq 0 ] && [ "$ns" -eq 0 ] || rc=1
if [ -f "$ROOT/contracts/fresh-checks.tsv" ]; then
  sh "$V/doc-fresh-verify.sh" --root "$ROOT" || rc=1
fi
exit "$rc"
