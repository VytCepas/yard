#!/usr/bin/env bash
# stop-gate.sh — "done" is when the tests are green, not when the agent says so.
# Wired to Stop and TaskCompleted. If files changed this session, runs the
# project's fast test recipe; on red it sends the agent back with the output.
#   Stop           -> prints {"decision":"block","reason":...} and exits 0
#   TaskCompleted  -> prints the output on stderr and exits 2
# A second Stop in the same turn (stop_hook_active) always passes, so a test the
# agent cannot fix never loops forever.
# Env: PROJECT_INIT_STOP_GATE=0 turns it off; PROJECT_INIT_STOP_GATE_COMMAND overrides the command
# (default `just test-quick`).

case "${1-}" in
-h | --help)
  sed -n '2,/^[^#]/s/^# \{0,1\}//p' "$0"
  exit 0
  ;;
esac
set -uo pipefail

[ "${PROJECT_INIT_STOP_GATE:-1}" = "0" ] && exit 0

PY="$(dirname "$0")/python-resolve.sh"
INPUT=$(cat)
# One line: "<event> <stop_hook_active>"; empty on unparseable input (fail open).
META=$(printf '%s' "$INPUT" | "$PY" -c "
import json, sys
try:
    d = json.load(sys.stdin)
except Exception:
    sys.exit(0)
print(d.get('hook_event_name', 'Stop'), 'active' if d.get('stop_hook_active') else 'fresh')
" 2>/dev/null || true)
[ -z "$META" ] && exit 0
EVENT=${META%% *}
[ "${META##* }" = "active" ] && exit 0

ROOT="$(git rev-parse --show-toplevel 2>/dev/null || pwd)"
cd "$ROOT" || exit 0
# Nothing changed in the working tree -> nothing to re-verify.
if ! git rev-parse --git-dir >/dev/null 2>&1; then
  echo "stop-gate: not a git directory; tests were not run" >&2
  exit 0
fi
[ -z "$(git status --porcelain 2>/dev/null)" ] && exit 0

CMD="${PROJECT_INIT_STOP_GATE_COMMAND:-just test-quick}"
if ! command -v "${CMD%% *}" >/dev/null 2>&1 && [ -z "${PROJECT_INIT_STOP_GATE_COMMAND:-}" ]; then
  echo "stop-gate: ${CMD%% *} not found; tests were not run" >&2
  exit 0
fi
# The default needs its recipe. A dry run finds it as the real one does (module, parent justfile) and runs
# nothing. An unreadable justfile falls through and blocks (yard#1203).
if [ -z "${PROJECT_INIT_STOP_GATE_COMMAND:-}" ] && ! SHOWN=$(just --dry-run test-quick 2>&1); then
  case "$SHOWN" in
  *"does not contain recipe"*) WHY="the justfile has no test-quick recipe" ;;
  *[Nn]"o justfile found"*) WHY="there is no justfile" ;;
  *) WHY="" ;;
  esac
  if [ -n "$WHY" ]; then
    echo "stop-gate: $WHY; tests were not run" >&2
    exit 0
  fi
fi
OUT=$(bash -c "$CMD" 2>&1)
RC=$?
[ "$RC" -eq 0 ] && exit 0

TAIL=$(printf '%s\n' "$OUT" | tail -n 40)
MSG="Tests are red (\`$CMD\` exited $RC). Fix them before finishing; last output:
$TAIL"
if [ "$EVENT" = "TaskCompleted" ]; then
  printf '%s\n' "$MSG" >&2
  exit 2
fi
printf '%s' "$MSG" | "$PY" -c "
import json, sys
print(json.dumps({'decision': 'block', 'reason': sys.stdin.read()}))
"
exit 0
