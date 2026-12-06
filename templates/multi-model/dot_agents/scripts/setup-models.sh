#!/usr/bin/env bash
#
# setup-models.sh — one-time installer for the multi-model (CCR) overlay.
#
# Installs claude-code-router (pinned), seeds the machine-global CCR config from
# this project's template + your .env, optionally pulls local Ollama models sized
# to your RAM, and (optionally) wires your shell so plain `claude` routes through
# CCR. Idempotent and safe to re-run. See ADR-016 and .agents/multi-model/README.md.
#
# The scaffolder itself never runs this or calls any model (ADR-001); this script
# is user-run, in your project, exactly like the graphify setup script.
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: .agents/scripts/setup-models.sh [--help]

One-time installer for the multi-model (CCR) overlay. With no arguments it:
  1. installs @musistudio/claude-code-router at the pinned version (bun or npm)
  2. installs Claude Code if it is missing
  3. creates .agents/multi-model/.env from the example if it is missing
  4. seeds ~/.claude-code-router/config.json (backs up an existing one, asks first)
  5. offers to pull a local Ollama model (asks first)
  6. offers to wire `eval "$(ccr activate)"` into your shell rc (asks first)

It never starts the router, and it leaves the apiKeyHelper and env entries of
your Claude Code user settings exactly as it found them.

Options:
  -h, --help   print this help and exit without changing anything
EOF
}

# Arguments are parsed before anything else runs (#1005): `--help` used to fall
# through to the whole installer, which installed and then executed the router.
for arg in "$@"; do
  case "$arg" in
  -h | --help)
    usage
    exit 0
    ;;
  *)
    usage >&2
    printf 'setup-models.sh: unknown argument: %s\n' "$arg" >&2
    exit 2
    ;;
  esac
done

# --- external packages --------------------------------------------------------
# CCR sits on the scaffolded project's request path, so its version is *pinned
# and vetted* (ADR-016 §5; bumped via upgrade-as-PR by
# tools/check-third-party-updates.py, which reads tools/pinned-third-party.toml).
#
# Claude Code is deliberately NOT pinned (#689): it is the operator's own CLI,
# not something this scaffold puts in the request path, and freezing it would
# hold every scaffolded project behind a bump PR on a fast-moving tool. It is
# installed at upstream latest and is absent from the manifest by design.
#
# The pin is held below 3.0.0 (#1005, #870). Every 3.x release ships code that
# rewrites the user's Claude Code settings (an apiKeyHelper plus env *_BASE_URL
# keys pointing at 127.0.0.1:3456), and 3.1.0 was measured doing it on its first
# run. Claude Code reloads those settings live, so every running session on the
# machine then sends its requests to a router that is not listening. 3.x also
# moved its config to SQLite, which seed_config() below does not speak. 2.0.0 is
# the last release with neither, and require_supported_ccr() refuses the rest.
CCR_PKG="@musistudio/claude-code-router"
CCR_VERSION="2.0.0"
CCR_FIRST_UNSUPPORTED_MAJOR=3
CLAUDE_PKG="@anthropic-ai/claude-code"

# --- paths --------------------------------------------------------------------
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# Canonical Python-interpreter resolver shared with the hooks (PI-361).
PY="$SCRIPT_DIR/../hooks/python-resolve.sh"
MM_DIR="$(cd "$SCRIPT_DIR/../multi-model" && pwd)"
TEMPLATE_CONFIG="$MM_DIR/config.json"
ENV_FILE="$MM_DIR/.env"
ENV_EXAMPLE="$MM_DIR/.env.example"
# Upstream-owned path: this is claude-code-router's OWN config directory, not a
# project-init one. It must NOT be swept along by any .claude → .agents rename
# (that regression shipped in PI-606/#620 and silently broke config seeding for
# every --multi-model scaffold — see PI-869).
GLOBAL_DIR="$HOME/.claude-code-router"
GLOBAL_CONFIG="$GLOBAL_DIR/config.json"

# --- tiny output helpers ------------------------------------------------------
info() { printf '\033[0;36m›\033[0m %s\n' "$*"; }
ok() { printf '\033[0;32m✓\033[0m %s\n' "$*"; }
warn() { printf '\033[0;33m!\033[0m %s\n' "$*" >&2; }
die() {
  printf '\033[0;31m✗ %s\033[0m\n' "$*" >&2
  exit 1
}
have() { command -v "$1" >/dev/null 2>&1; }
ask() { # ask "prompt" -> 0 if yes; auto-no when non-interactive
  [ -t 0 ] || return 1
  local reply=""
  read -r -p "$1 [y/N] " reply || true
  [[ "$reply" =~ ^[Yy]$ ]]
}

[ -f "$TEMPLATE_CONFIG" ] || die "missing $TEMPLATE_CONFIG — run from a scaffolded project"

# --- 0. refuse a router that takes over Claude Code (#1005) -------------------
# A second line behind the pin: a hand-edited CCR_VERSION of 3.x or later is
# refused before anything is installed, until the #870 rework lands.
require_supported_ccr() {
  local major="${CCR_VERSION%%.*}"
  [[ "$major" =~ ^[0-9]+$ ]] || die "CCR_VERSION '$CCR_VERSION' is not a version number."
  if [ "$major" -ge "$CCR_FIRST_UNSUPPORTED_MAJOR" ]; then
    die "claude-code-router $CCR_VERSION is not supported: ${CCR_FIRST_UNSUPPORTED_MAJOR}.x rewrites your Claude Code settings on its first run and keeps its config in SQLite (project-init #1005, #870). Nothing was installed."
  fi
}

# --- Claude Code settings guard (#1005) --------------------------------------
# This script has no business in the user's Claude Code settings. Each user-scope
# settings file is snapshotted before anything runs; on exit, however the script
# ends, any apiKeyHelper or env entry that changed while it ran is put back, and
# the script says what it found either way.
CLAUDE_SETTINGS_FILES=("$HOME/.claude/settings.json")
if [ -n "${CLAUDE_CONFIG_DIR:-}" ] && [ "${CLAUDE_CONFIG_DIR%/}/settings.json" != "$HOME/.claude/settings.json" ]; then
  CLAUDE_SETTINGS_FILES+=("${CLAUDE_CONFIG_DIR%/}/settings.json")
fi
SNAP_DIR=""

snapshot_settings() {
  SNAP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/setup-models.XXXXXX")"
  local i=0 f
  for f in "${CLAUDE_SETTINGS_FILES[@]}"; do
    if [ -f "$f" ]; then cp -p "$f" "$SNAP_DIR/$i"; fi
    i=$((i + 1))
  done
}

# Prints one line: `unchanged`, `other` (the file changed, but not apiKeyHelper
# or env), `reverted <keys>`, or `restored` (deleted or unparseable, so the whole
# snapshot was put back).
restore_settings_file() { # <settings file> <snapshot, may not exist>
  "$PY" - "$1" "$2" <<'PY'
import json, os, sys, tempfile

path, snap = sys.argv[1], sys.argv[2]


def raw(p):
    try:
        with open(p, "rb") as fh:
            return fh.read()
    except FileNotFoundError:
        return None


def obj(b):
    try:
        v = json.loads(b)
    except (TypeError, ValueError):
        return None
    return v if isinstance(v, dict) else None


def put(data):
    if data is None:
        if os.path.exists(path):
            os.remove(path)
        return
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path) or ".")
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)
    if os.path.exists(snap):
        os.chmod(tmp, os.stat(snap).st_mode & 0o7777)
    os.replace(tmp, path)


before_b, after_b = raw(snap), raw(path)
if before_b == after_b:
    print("unchanged")
    sys.exit(0)
if after_b is None:
    # Deleted while this ran: nothing is left to merge into, so the whole
    # snapshot goes back, never a file rebuilt from apiKeyHelper and env alone.
    put(before_b)
    print("restored")
    sys.exit(0)
before = obj(before_b) if before_b is not None else {}
after = obj(after_b)
if before is None or after is None:
    put(before_b)
    print("restored")
    sys.exit(0)

fixed, keys = dict(after), []
for key in ("apiKeyHelper", "env"):
    if before.get(key, ...) == after.get(key, ...):
        continue
    if key == "env" and isinstance(before.get("env", {}), dict) and isinstance(after.get("env", {}), dict):
        b_env, a_env = before.get("env", {}), after.get("env", {})
        keys += [f"env.{k}" for k in sorted(set(b_env) | set(a_env)) if b_env.get(k, ...) != a_env.get(k, ...)]
    else:
        keys.append(key)
    if key in before:
        fixed[key] = before[key]
    else:
        fixed.pop(key, None)
if not keys:
    print("other")
    sys.exit(0)
if fixed == before:
    put(before_b)
else:
    put((json.dumps(fixed, indent=2) + "\n").encode("utf-8"))
print("reverted " + " ".join(keys))
PY
}

guard_settings() {
  [ -n "$SNAP_DIR" ] || return 0
  local i=0 f result
  for f in "${CLAUDE_SETTINGS_FILES[@]}"; do
    if ! result="$(restore_settings_file "$f" "$SNAP_DIR/$i" 2>&1)"; then
      # No usable Python: fall back to a byte comparison, and put the whole file
      # back if it moved at all — the conservative answer when keys cannot be read.
      if [ -f "$SNAP_DIR/$i" ]; then
        if cmp -s "$SNAP_DIR/$i" "$f"; then result="unchanged"; else cp -p "$SNAP_DIR/$i" "$f" && result="restored"; fi
      elif [ -f "$f" ]; then
        rm -f "$f" && result="restored"
      else
        result="unchanged"
      fi
    fi
    case "$result" in
    unchanged) ok "Claude Code settings untouched: $f" ;;
    other) info "Claude Code settings changed while this ran, but not apiKeyHelper or env — left as is: $f" ;;
    reverted\ *) warn "Claude Code settings: put back ${result#reverted } in $f — something rewrote them while this ran (claude-code-router 3.x does this on its first run; #1005)." ;;
    restored) warn "Claude Code settings: $f was deleted or could not be read key by key after this ran, so it was put back exactly as it was (#1005)." ;;
    *) warn "Could not check $f: $result" ;;
    esac
    i=$((i + 1))
  done
  rm -rf "$SNAP_DIR"
}

# --- 1. install CCR (bun-preferred, npm fallback; pinned) ---------------------
install_ccr() {
  info "Installing $CCR_PKG@$CCR_VERSION (pinned)…"
  if have bun; then
    bun add -g "${CCR_PKG}@${CCR_VERSION}"
  elif have npm; then
    npm install -g "${CCR_PKG}@${CCR_VERSION}"
  else
    die "need bun or npm (Node >=20). Install bun (https://bun.com) or Node, then re-run."
  fi
  have ccr || warn "'ccr' not on PATH yet — open a new shell or check your global bin dir."
  ok "claude-code-router installed."
}

# --- 2. ensure Claude Code is present -----------------------------------------
ensure_claude() {
  if have claude; then
    ok "Claude Code present."
    return
  fi
  if have bun; then
    bun add -g "$CLAUDE_PKG" && ok "Claude Code installed."
  elif have npm; then
    npm install -g "$CLAUDE_PKG" && ok "Claude Code installed."
  else
    warn "Claude Code not found and no bun/npm to install it — install it manually."
  fi
}

# --- 3. ensure .env exists ----------------------------------------------------
ensure_env() {
  if [ ! -f "$ENV_FILE" ]; then
    cp "$ENV_EXAMPLE" "$ENV_FILE"
    warn "Created $ENV_FILE from the example — fill in provider keys, then re-run to apply."
  fi
}

# --- 4. seed the machine-global config (merge-safe) + substitute keys ---------
# CCR config is machine-level (~/.claude-code-router/config.json), shared across
# projects. We never clobber an existing config silently — it is backed up first.
seed_config() {
  mkdir -p "$GLOBAL_DIR"
  if [ -f "$GLOBAL_CONFIG" ]; then
    local backup="$GLOBAL_CONFIG.bak.$(date +%Y%m%d%H%M%S)"
    cp "$GLOBAL_CONFIG" "$backup"
    warn "Existing global CCR config backed up to: $backup"
    if ! ask "Overwrite ~/.claude-code-router/config.json with this project's template?"; then
      info "Left the existing global config in place. Edit it by hand or run 'ccr ui'."
      return
    fi
  fi

  # Load .env so set keys are substituted into the seeded config; unset $VARs are
  # left intact for CCR to interpolate from the environment at runtime. We parse
  # KEY=VALUE lines rather than sourcing the file, so a stray command in .env is
  # never executed (it is gitignored but still user-editable).
  if [ -f "$ENV_FILE" ]; then
    local line key val
    while IFS= read -r line || [ -n "$line" ]; do
      case "$line" in '' | '#'*) continue ;; esac
      [[ "$line" == *=* ]] || continue
      key=${line%%=*}
      val=${line#*=}
      [[ "$key" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || continue
      val=${val%\"}
      val=${val#\"}
      val=${val%\'}
      val=${val#\'} # strip wrapping quotes
      export "$key=$val"
    done <"$ENV_FILE"
  fi

  # Generate to a temp file and move into place: if the generator fails, the
  # existing global config is left intact (a redirect would truncate it first).
  local tmp="$GLOBAL_CONFIG.tmp.$$"
  # Let python-resolve.sh decide whether a usable Python 3 exists (it rejects Python 2 and
  # only uses uv when present); fall back to envsubst, then a literal copy.
  if "$PY" - "$TEMPLATE_CONFIG" >"$tmp" 2>/dev/null <<'PY'; then
import os, re, sys
text = open(sys.argv[1], encoding="utf-8").read()
sys.stdout.write(re.sub(r"\$([A-Z_][A-Z0-9_]*)",
                        lambda m: os.environ.get(m.group(1)) or m.group(0), text))
PY
    : # rendered via Python
  elif have envsubst; then
    envsubst <"$TEMPLATE_CONFIG" >"$tmp"
  else
    cp "$TEMPLATE_CONFIG" "$tmp"
    warn "No Python/envsubst — copied config with \$VAR placeholders; export the keys in your shell so CCR can read them."
  fi
  mv "$tmp" "$GLOBAL_CONFIG"
  chmod 600 "$GLOBAL_CONFIG" 2>/dev/null || true
  ok "Seeded $GLOBAL_CONFIG (Router: background→DeepSeek to cut cost; default→Claude)."
}

# --- 5. optional local Ollama models, sized to RAM ----------------------------
# Curated for Claude-harness tool-calling (ADR-016 / research §5). "min_gb" is a
# comfortable Q4_K_M load with working context. <7B models are excluded: they
# loop on "Invalid tool parameters".
setup_ollama() {
  if ! have ollama; then
    info "Ollama not installed — skipping local models. Install from https://ollama.com to use them."
    return
  fi
  local ram_gb=0
  if [ -r /proc/meminfo ]; then
    ram_gb=$(awk '/MemTotal/ {printf "%d", $2/1024/1024}' /proc/meminfo)
  elif have sysctl; then
    ram_gb=$(($(sysctl -n hw.memsize 2>/dev/null || echo 0) / 1073741824))
  fi
  info "Detected ~${ram_gb}GB RAM. Curated local models that fit (Q4_K_M):"

  # name|min_gb|why
  local catalog=(
    "qwen3-coder:30b|18|daily driver — best speed+quality balance (MoE, very fast)"
    "devstral:24b|16|big multi-file refactors (dense, SWE-bench ~68%)"
    "gpt-oss:20b|14|stable agent loops on a 16GB GPU"
    "qwen3:14b|10|lighter tasks on a 12GB card"
    "qwen3:9b|8|smallest that still tool-calls reliably (~66%)"
  )
  local fits=() entry name min why
  for entry in "${catalog[@]}"; do
    IFS='|' read -r name min why <<<"$entry"
    if [ "$ram_gb" -ge "$min" ] || [ "$ram_gb" -eq 0 ]; then
      fits+=("$name")
      printf '   %-18s ~%sGB  %s\n' "$name" "$min" "$why"
    fi
  done
  [ "${#fits[@]}" -gt 0 ] || {
    warn "No curated model fits ~${ram_gb}GB — see the guide for tiny-hardware options."
    return
  }

  if ! ask "Pull a local model now?"; then
    info "Skip — pull later with: ollama pull <model>  (then /model ollama,<model>)."
    return
  fi
  local choice=""
  read -r -p "Model to pull (e.g. ${fits[0]}): " choice || true
  [ -n "$choice" ] || {
    info "Nothing entered — skipping."
    return
  }
  info "Pulling ${choice}…"
  ollama pull "$choice" && ok "Pulled $choice. Switch to it with: /model ollama,$choice"
}

# --- 6. optionally wire the shell so plain `claude` routes through CCR ---------
wire_shell() {
  local marker="# >>> project-init multi-model (CCR) >>>"
  local rc=""
  case "${SHELL:-}" in
  *zsh) rc="$HOME/.zshrc" ;;
  *bash) rc="$HOME/.bashrc" ;;
  *) rc="$HOME/.profile" ;;
  esac
  if [ -f "$rc" ] && grep -qF "$marker" "$rc"; then
    ok "Shell already wired for CCR ($rc)."
    return
  fi
  info "Wiring \`eval \"\$(ccr activate)\"\` into $rc makes plain 'claude' route through CCR."
  info "(Alternative, no rc change: just run 'ccr code' instead of 'claude'.)"
  if ! ask "Add the CCR activation line to $rc?"; then
    info "Skipped. Use 'ccr code' to launch Claude Code through CCR."
    return
  fi
  {
    printf '\n%s\n' "$marker"
    printf 'eval "$(ccr activate)"\n'
    printf '%s\n' "# <<< project-init multi-model (CCR) <<<"
  } >>"$rc"
  ok "Added to $rc — open a new shell (or 'source $rc') to activate."
}

# --- 7. verify + cheat sheet --------------------------------------------------
# Deliberately never executes `ccr`, not even `ccr -v` (#1005): running the
# router is the step that rewrites Claude Code's settings in 3.x, and starting
# it is the user's call.
finish() {
  echo
  ok "claude-code-router $CCR_VERSION is installed and has not been started."
  cat <<'EOF'

Done. Multi-model switching is set up.

  ccr start                         # run the local router (or use `ccr code`)
  claude                            # opens as usual (if you wired the shell)
  ccr code                          # …or launch Claude Code through CCR explicitly

  /model deepseek,deepseek-v4-flash # switch mid-session, context kept
  /model ollama,qwen3-coder:30b
  /model anthropic,claude-opus-4-8  # back to Claude

  ccr ui                            # web editor for providers + routing
  ccr model                         # interactive model management

  .agents/scripts/models.sh list                  # day-2: list configured + pulled models
  .agents/scripts/models.sh add ollama qwen3:14b  # add/remove models after setup (needs jq)

Background requests auto-route to DeepSeek (cheap) — the biggest silent saver.
Edit providers/keys in ~/.claude-code-router/config.json (or .agents/multi-model/.env, then re-run).
EOF
}

require_supported_ccr
snapshot_settings
trap guard_settings EXIT
install_ccr
ensure_claude
ensure_env
seed_config
setup_ollama
wire_shell
finish
