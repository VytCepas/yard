#!/usr/bin/env sh
# baseline-match.sh -- the matcher behind naming-check.sh and doc-check.sh: what a baseline holds, and what it covers.
#
#   sh gates/baseline-match.sh --seed NOW PATHS OWN OUT   the rows of a first baseline
#   sh gates/baseline-match.sh --new NOW BASE ROOT OUT    today's findings that no row covers
#   sh gates/baseline-match.sh --stale NOW BASE ROOT OUT  the rows that cover no finding
#   sh gates/baseline-match.sh --why NEW LOG OUT          findings with the judge's reason behind each
#
# NOW and NEW hold findings as `rule TAB path`, BASE the baseline's rows, PATHS every file of the tree, one a line, OWN
# those that the scaffold laid, LOG what the judge said, `[rule] path — reason`; ROOT is the tree. The answer goes into the
# file OUT: without that file there is no answer, which is something else than "nothing found".
#
# A FORM. A project that was there before its gates has forms of its own: `data/2026-11.tab` beside ten others, one
# `shops/<name>/Shop.toml` for each shop. A baseline of single files would refuse next month's file, and nobody is free
# to name it otherwise. So a first baseline holds a form as one row with a `*` (`data/*.tab`, `shops/*/Shop.toml`) where
# two files or more have the finding, and at least half of all in that place. It covers what is added there later. What
# the scaffold laid itself makes no form. To hold new files to the standard as well, put the files that are there in the
# place of that row.
#
# A MOVE. A row whose file is gone covers one file of the same name in another folder: whoever moves it did not name it.
set -eu
usage() { printf 'usage: sh gates/baseline-match.sh --seed NOW PATHS OWN OUT | --new NOW BASE ROOT OUT | --stale NOW BASE ROOT OUT | --why NEW LOG OUT\n' >&2; exit 2; }
case "${1:-}:$#" in --seed:5 | --new:5 | --stale:5 | --why:4) ;; *) usage ;; esac
FORMS='
  # the forms of a path: one part of it is free, the last one but for its ending
  function forms(path, F,   n, P, i, j, form) {
    n = split(path, P, "/")
    for (i = 1; i <= n; i++) {
      form = ""
      for (j = 1; j <= n; j++) form = form (j > 1 ? "/" : "") (j != i ? P[j] : (i == n && match(P[j], /[^.][.][^.]+$/)) ? "*" substr(P[j], RSTART + 1) : "*")
      F[i] = form
    }
    return n
  }'
case "$1" in
  --seed) awk -F'\t' "$FORMS"'
    function count(path,   n, F, i) { theirs[path] = 1; n = forms(path, F); for (i = 1; i <= n; i++) there[F[i]]++ }
    part == 1 { own[$0] = 1 }
    part == 2 && !($0 in own) { count($0); dir = $0; while (sub(/\/[^\/]*$/, "", dir) && !(dir in theirs)) count(dir) }
    part == 3 && ($2 in theirs) { n = forms($2, F); for (i = 1; i <= n; i++) have[$1, F[i]]++ }
    part == 4 {
      row = $0; n = ($2 in theirs) ? forms($2, F) : 0
      for (i = n; i >= 1; i--) if (have[$1, F[i]] >= 2 && 2 * have[$1, F[i]] >= there[F[i]]) { row = $1 "\t" F[i]; break }
      if (!(row in done)) { done[row] = 1; print row }
    }' part=1 "$4" part=2 "$3" part=3 "$2" part=4 "$2" > "$5" ;;
  --new | --stale)
    tab=$(printf '\t')
    while IFS="$tab" read -r rule path; do [ -e "$4/$path" ] || printf '%s\t%s\n' "$rule" "$path"; done < "$3" > "$5.gone"
    awk -F'\t' -v want="$1" "$FORMS"'
    function name(row) { sub(/\t.*\//, "\t", row); return row }   # the rule and the last part of the path
    part == 1 { gone[$0] = 1; next }
    part == 2 { row[$1, $2] = 1; R[++rows] = $0; next }
    {
      by = ($1 SUBSEP $2); n = forms($2, F)
      for (i = n; i >= 1 && !(by in row); i--) by = ($1 SUBSEP F[i])
      if (by in row) used[by] = 1; else open[++left] = $0
    }
    END {
      for (i = 1; i <= rows; i++) { split(R[i], C, "\t"); if (!((C[1], C[2]) in used)) { idle[++spare] = R[i]; if (R[i] in gone) free[name(R[i])]++ } }
      for (i = 1; i <= left; i++) if (free[name(open[i])] > 0) { free[name(open[i])]--; moved[name(open[i])]++ } else if (want == "--new") print open[i]
      for (i = 1; i <= spare && want == "--stale"; i++) if ((idle[i] in gone) && moved[name(idle[i])] > 0) moved[name(idle[i])]--; else print idle[i]
    }' part=1 "$5.gone" part=2 "$3" part=3 "$2" > "$5" ;;
  --why) awk '
    part == 1 && match($0, /\[[a-z.-]+\] /) {
      rule = substr($0, RSTART + 1, RLENGTH - 3); path = substr($0, RSTART + RLENGTH); at = index(path, " — ")
      if (at) why[rule "\t" substr(path, 1, at - 1)] = substr(path, at + length(" — "))
    }
    part == 2 { print "  " $0 (($0 in why) ? "\t" why[$0] : "") }' part=1 "$3" part=2 "$2" > "$4" ;;
  *) usage ;;
esac
