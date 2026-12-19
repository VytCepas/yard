#!/usr/bin/env bash
# SessionStart bootstrap (PI-146): make a fresh/remote container immediately
# usable — sync dependencies so tests and linters run instead of failing on
# a missing venv. Fast on warm environments: a content stamp of the
# dependency manifests short-circuits before any tool runs.
case "${1-}" in
-h | --help) # the header above is the help; nothing else runs (#992)
  sed -n '2,/^[^#]/s/^# \{0,1\}//p' "$0"
  exit 0
  ;;
esac
set -uo pipefail # not -e: a failed bootstrap must never break the session

# Native Windows is refused before anything is written: WSL2 only (#1070).
_pi_os="$(uname -s 2>/dev/null)"
case "$_pi_os" in
MINGW* | MSYS* | CYGWIN*)
  echo "session_setup: native Windows shell ($_pi_os) is not supported; run Claude Code inside WSL2 (https://learn.microsoft.com/windows/wsl/install)" >&2
  exit 2
  ;;
esac

ROOT="${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel 2>/dev/null || pwd)}"
cd "$ROOT" || exit 0
STAMP=".agents/.session_setup_stamp"
LOG=".agents/logs/session_setup.log"
mkdir -p .agents/logs

# Self-log this firing (dormant unless the observability overlay is installed;
# reads no stdin, so the SessionStart payload is untouched).
# shellcheck source=/dev/null
# Optional include. The shape is load-bearing and non-obvious — a failed `.`
# exits a `set -e` shell despite `|| true`, because it is a special builtin.
# Full measurement and the four file states it covers: usage-log.sh's header
# (PI-946).
_pi_errexit=0
case $- in *e*) _pi_errexit=1 ;; esac
set +e
[ -r "$(dirname "$0")/usage-log.sh" ] && . "$(dirname "$0")/usage-log.sh"
if [ "$_pi_errexit" = 1 ]; then set -e; else set +e; fi
if command -v usage_log >/dev/null 2>&1; then
  usage_log session_setup SessionStart "$ROOT" </dev/null || true
fi

# macOS BSD coreutils ship `shasum`, not GNU `sha256sum`. Pick whichever the
# host provides; fall back to POSIX `cksum` so the fingerprint is always defined
# even on a minimal host with neither hasher (an empty fingerprint would force a
# re-bootstrap every session). cksum isn't cryptographic, but a stable content
# digest is all this stamp needs.
if command -v sha256sum >/dev/null 2>&1; then
  _sha256() { sha256sum; }
elif command -v shasum >/dev/null 2>&1; then
  _sha256() { shasum -a 256; }
else
  _sha256() { cksum; }
fi

fingerprint() {
  cat pyproject.toml uv.lock package.json bun.lock bun.lockb go.mod go.sum 2>/dev/null |
    _sha256 | cut -d' ' -f1
}

# The stamp alone is not enough: an ephemeral container can restore the repo
# (stamp included) without the synced environment, so check for it too.
env_present() {
  { [ ! -f pyproject.toml ] || [ -d .venv ]; } &&
    { [ ! -f package.json ] || [ -d node_modules ]; }
}

# Git hooks install themselves (#1154): a fresh clone gets pre-commit, pre-push
# and commit-msg without anyone running install-hooks.sh. Runs before the warm
# shortcut below; the installer is idempotent and a failure never breaks the session.
if [ -f .agents/scripts/install-hooks.sh ] && [ -d .git ]; then
  bash .agents/scripts/install-hooks.sh >>"$LOG" 2>&1 || true
fi

CURRENT="$(fingerprint)"
if [ -f "$STAMP" ] && [ "$(cat "$STAMP" 2>/dev/null)" = "$CURRENT" ] && env_present; then
  exit 0 # warm environment — nothing to do
fi

bootstrap() {
  # Prefer the justfile setup recipe — the canonical bootstrap entry point.
  if command -v just >/dev/null 2>&1 && [ -f justfile ] &&
    just --show setup >/dev/null 2>&1; then
    just setup
  elif [ -f pyproject.toml ] && command -v uv >/dev/null 2>&1; then
    # PEP 735: project-init scaffolds `dev` as a [dependency-groups] table, so
    # sync the group (PI #552). A single command with no `2>/dev/null || uv sync`
    # masking: a real failure must surface as a nonzero exit (→ the "bootstrap
    # failed" branch below) instead of silently falling back to a dev-less venv
    # that lies "synced" and caches the stamp so the next session never retries
    # (PI #553).
    uv sync --group dev
  elif [ -f package.json ] && command -v bun >/dev/null 2>&1; then
    bun install
  elif [ -f go.mod ] && command -v go >/dev/null 2>&1; then
    go mod download
  else
    return 2 # nothing recognized to set up
  fi
}

bootstrap >"$LOG" 2>&1
case $? in
0)
  echo "$CURRENT" >"$STAMP"
  echo "session_setup: dependencies synced for fresh environment"
  ;;
2)
  # No manifest/tool to bootstrap: stamp silently so later sessions skip
  # the probe, but claim nothing — no sync happened.
  echo "$CURRENT" >"$STAMP"
  ;;
*)
  echo "session_setup: bootstrap failed — see $LOG" >&2
  ;;
esac
exit 0
