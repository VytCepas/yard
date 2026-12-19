#!/usr/bin/env sh
# toolchain-match.sh -- the matcher behind toolchain-check.sh: which lines run the wrong package manager.
#
#   sh gates/toolchain-match.sh [--uv] [--bun] [--path NAME] [FILE... | -]
#
#   --uv      Python is owned by uv: flag bare pip, python -m venv and pipx
#   --bun     JS is owned by bun: flag npm, npx, yarn and pnpm
#             (neither flag: both on)
#   --path    the name to report and classify by when reading stdin (default: the file's own path)
#   FILE...   files to judge; `-` or no file reads stdin, so a write-time hook can pass content it has not saved yet
#
# One finding per line on stdout: `rule TAB path TAB line TAB snippet`. Exit 0 none, 1 findings, 2 usage.
# Allowed: `uv pip ...` and `bunx`. A line that is only a `#` comment is skipped, except in package.json.
# Rules: toolchain.pip-install, toolchain.venv, toolchain.pipx, toolchain.npm (install, ci, run, pack, publish), toolchain.npx.
# This is a separate script so the repo gate and any write-time rule call the same matcher.
set -eu
UV=0; BUN=0; NAME=""
while [ $# -gt 0 ]; do
  case "$1" in
    --uv) UV=1 ;;
    --bun) BUN=1 ;;
    --path) [ $# -ge 2 ] || { printf 'toolchain-match: --path needs a name\n' >&2; exit 2; }; NAME="$2"; shift ;;
    -h|--help) sed -n '2,15p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    --) shift; break ;;
    -?*) printf 'toolchain-match: unknown option %s\n' "$1" >&2; exit 2 ;;
    *) break ;;
  esac
  shift
done
[ "$UV" -eq 1 ] || [ "$BUN" -eq 1 ] || { UV=1; BUN=1; }
[ $# -gt 0 ] || set -- -
out=$(LC_ALL=C awk -v uv="$UV" -v bun="$BUN" -v name="$NAME" '
function word_start(s, pos,   c) { c = pos > 1 ? substr(s, pos - 1, 1) : ""; return c == "" || c !~ /[A-Za-z0-9_.@-]/ }
function hits(s, re, uvpip,   rest, off, pos, prefix, n) {
  n = 0; off = 0; rest = s
  while (match(rest, re)) {
    pos = off + RSTART
    if (word_start(s, pos)) {
      prefix = substr(s, 1, pos - 1)
      if (!(uvpip && prefix ~ /(^|[^A-Za-z0-9_.@-])uv[[:space:]]+$/)) n++
    }
    off += RSTART + RLENGTH - 1; rest = substr(s, off + 1)
  }
  return n
}
function emit(rule, path, ln, text) {
  gsub(/[[:space:]]+/, " ", text); sub(/^ /, "", text); sub(/ $/, "", text)
  printf "%s\t%s\t%d\t%s\n", rule, path, ln, substr(text, 1, 100)
}
FNR == 1 { path = (name != "") ? name : ((FILENAME == "-" || FILENAME == "") ? "(stdin)" : FILENAME) }
{
  if (path !~ /(^|\/)package\.json$/ && $0 ~ /^[[:space:]]*#/) next
  if (uv && hits($0, "pip3?[[:space:]]+install", 1)) emit("toolchain.pip-install", path, FNR, $0)
  if (uv && hits($0, "python[0-9.]*[[:space:]]+-m[[:space:]]+venv([^A-Za-z0-9_-]|$)", 0)) emit("toolchain.venv", path, FNR, $0)
  if (uv && hits($0, "pipx([^A-Za-z0-9_-]|$)", 0)) emit("toolchain.pipx", path, FNR, $0)
  if (bun && hits($0, "(npm|yarn|pnpm)[[:space:]]+(install|ci|run|pack|publish)([^A-Za-z0-9_-]|$)", 0)) emit("toolchain.npm", path, FNR, $0)
  if (bun && hits($0, "npx([^A-Za-z0-9_-]|$)", 0)) emit("toolchain.npx", path, FNR, $0)
}' "$@") || { printf 'toolchain-match: could not read the input\n' >&2; exit 2; }
[ -z "$out" ] || printf '%s\n' "$out"
[ -z "$out" ]
