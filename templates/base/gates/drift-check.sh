#!/usr/bin/env sh
# drift-check.sh -- a file the template ships is edited in the template, not here (yard#1185).
#
#   sh gates/drift-check.sh                  exit 0 clean, 1 red, 3 UNCHECKED (no Python 3)
#   sh gates/drift-check.sh --rows           print the exception rows today's red files need
#   sh gates/drift-check.sh --restore PATH   put back the text the template delivered
#
# The judged paths and the exception format are in .agents/scripts/drift-check.py.
set -eu
ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT"
if [ -f .agents/hooks/python-resolve.sh ] && command -v bash >/dev/null 2>&1; then
  exec bash .agents/hooks/python-resolve.sh .agents/scripts/drift-check.py "$@"
fi
command -v python3 >/dev/null 2>&1 || {
  printf '[check:drift] UNCHECKED: no Python 3 found\n' >&2
  exit 3
}
exec python3 .agents/scripts/drift-check.py "$@"
