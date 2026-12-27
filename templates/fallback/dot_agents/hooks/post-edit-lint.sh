#!/usr/bin/env bash
# post-edit-lint.sh — runs linter on edited files after Edit/Write/MultiEdit,
# and after a Bash call on the files it can tell the command wrote (redirect, tee,
# sed/perl -i, Python writing a literal path). Where it cannot tell, it is silent.
# Invoked by Claude Code's PostToolUse hook.
# Outputs additionalContext JSON if unfixable lint errors remain so Claude
# self-corrects in the same turn.

case "${1-}" in
-h | --help) # the header above is the help; nothing else runs (#992)
  sed -n '2,/^[^#]/s/^# \{0,1\}//p' "$0"
  exit 0
  ;;
esac
set -euo pipefail

INPUT=$(cat)

# Every Bash call lands here: leave before git, Python or a linter unless the raw
# payload names a linted suffix and something that writes.
SHELL_CALL=0
case "$INPUT" in
*'"file_path"'* | *'"filePath"'*) ;;
*'"command"'*)
  case "$INPUT" in *.py* | *.js* | *.ts* | *.sh*) ;; *) exit 0 ;; esac
  case "$INPUT" in *'>'* | *tee* | *sed* | *perl* | *'open('* | *write_*) ;; *) exit 0 ;; esac
  SHELL_CALL=1
  ;;
esac

ROOT="$(git rev-parse --show-toplevel 2>/dev/null || pwd)"
# Resolve the Python interpreter through the canonical helper (PI-361).
PY="$(dirname "$0")/python-resolve.sh"

# The files a shell command wrote: named as a write target, linted suffix, inside
# the project, not git-ignored, modified during the call. Capped at MAX_FILES.
MAX_FILES=5
read -r -d '' FINDER <<'PY' || true
import json, os, re, shlex, subprocess, sys, time

root = sys.argv[1]
d = json.load(sys.stdin)
command = (d.get('tool_input') or {}).get('command') or ''
targets, code = [], []

# Heredoc bodies are data, not shell: cut them out; keep those fed to Python.
shell, lines = [], command.replace('\\\n', '').split('\n')
while lines:
    line = lines.pop(0)
    shell.append(line)
    for dash, _, word in re.findall(r'(?<!<)<<(?!<)(-?)\s*([\'"\\]?)([A-Za-z_]\w*)', line):
        ends = [i for i, x in enumerate(lines) if (x.lstrip('\t') if dash else x) == word]
        if not ends:
            continue
        body, lines = lines[:ends[0]], lines[ends[0] + 1:]
        if re.search(r'\bpython', line):
            code.append('\n'.join(body))

# Comments go first: an apostrophe in one is no quote to the shell.
QUOTED = r'''('[^']*'|"(?:\\.|[^"\\])*"|\\.)'''
text = re.sub(QUOTED + r'|(?<![^\s;&|()])#[^\n]*', lambda m: m.group(1) or '', '\n'.join(shell), flags=re.S)
lex = shlex.shlex(text, posix=True, punctuation_chars='();<>|&\n')
lex.whitespace, lex.whitespace_split, lex.commenters = ' \t\r', True, ''
segments, words, redirect = [], [], ''
for tok in list(lex) + ['\n']:
    punct = bool(tok) and not tok.strip('();<>|&\n')
    if punct:
        redirect = tok if ('>' in tok or '<' in tok) else ''
        if not redirect:
            segments.append(words)
            words = []
    elif redirect:
        if '>' in redirect:
            targets.append(tok)
        redirect = ''
    else:
        words.append(tok)

dirs = []
for words in segments:
    while words and (re.match(r'\w+=', words[0]) or words[0] in ('sudo', 'env', 'command', 'time', 'nohup', 'then', 'do', 'else', '{')):
        words = words[1:]
    if not words:
        continue
    name, args = os.path.basename(words[0]), words[1:]
    plain = [a for a in args if not a.startswith('-')]
    if name == 'cd' and plain:
        dirs.append(os.path.expanduser(plain[0]))
    elif name == 'tee':
        targets += plain
    elif name in ('sed', 'gsed', 'perl') and any(re.match(r'--in-place|-[A-Za-hj-z0]*i', a) for a in args):
        targets += plain
    for i, w in enumerate(words):
        if re.match(r'python[0-9.]*$', os.path.basename(w)) and '-c' in words[i:]:
            code += words[words.index('-c', i) + 1:][:1]
            break

# Python: a literal path (or a name bound to one) that is opened for writing.
LIT = r"""[rbu]?(?:'[^'\n]*'|"[^"\n]*")"""
PATH = r'(?:(?:pathlib\.)?Path\(\s*(?:%s|\w+)\s*\)|%s|\w+)' % (LIT, LIT)
MODE = r"""\s*(?:mode\s*=\s*)?['"][rbt]*[wax+][rwaxbt+]*['"]"""
WRITES = (r'\bopen\(\s*(%s)\s*,' % PATH + MODE,
          r'(%s)\.open\(' % PATH + MODE,
          r'(%s)\.write_(?:text|bytes)\(' % PATH)
for src in code:
    bound = {}
    for var, lit in re.findall(r'\b(\w+)\s*=\s*(?:(?:pathlib\.)?Path\(\s*)?(%s)' % LIT, src):
        bound.setdefault(var, []).append(lit)
    for pattern in WRITES:
        for expr in re.findall(pattern, src):
            lits = re.findall(LIT, expr)
            if not lits:
                lits = bound.get(re.sub(r'.*Path\(|[\s)]', '', expr), [])
            targets += [x.lstrip('rbu')[1:-1] for x in lits]

# duration_ms where the host sends it, so a long command still counts.
since = time.time() - max(10.0, float(d.get('duration_ms') or 0) / 1000 + 2)
start = d.get('cwd') or os.getcwd()
bases = [start, root] + [os.path.join(start, x) for x in dirs]
real_root = os.path.realpath(root)
found = []
for t in targets:
    if not t.endswith(('.py', '.js', '.ts', '.jsx', '.tsx', '.sh')) or '\n' in t:
        continue
    for base in bases:
        p = os.path.realpath(os.path.join(base, os.path.expanduser(t)))
        if p.startswith(real_root + os.sep) and os.path.isfile(p) and os.path.getmtime(p) >= since:
            rel = os.path.relpath(p, real_root)
            if rel not in found:
                found.append(rel)
if found:
    r = subprocess.run(['git', '-C', root, 'check-ignore', '-z', '--stdin'],
                       input='\0'.join(found), capture_output=True, text=True)
    ignored = set(r.stdout.split('\0'))
    for rel in found:
        if rel not in ignored:
            print(os.path.join(root, rel))
PY

FILES=()
SKIPPED=0
if [ "$SHELL_CALL" = 1 ]; then
  WRITTEN=$(printf '%s' "$INPUT" | "$PY" -c "$FINDER" "$ROOT" 2>/dev/null || true)
  [ -z "$WRITTEN" ] && exit 0
  while IFS= read -r f; do
    if [ "${#FILES[@]}" -lt "$MAX_FILES" ]; then FILES+=("$f"); else SKIPPED=$((SKIPPED + 1)); fi
  done <<<"$WRITTEN"
else
  FILE=$(printf '%s' "$INPUT" | "$PY" -c "
import json, sys
try:
    d = json.load(sys.stdin)
except Exception:
    sys.exit(0)
ti = d.get('tool_input', {}) or {}
print(ti.get('file_path') or ti.get('filePath') or '')
" 2>/dev/null || true)

  [ -z "$FILE" ] && exit 0
  # A repo-relative file_path (e.g. "src/foo.py") must be anchored at the repo
  # root, or a hook firing from a subdirectory fails to find it and silently skips
  # linting (2026-07 review). An absolute path is used as-is.
  case "$FILE" in
  /*) ;;
  *) FILE="$ROOT/$FILE" ;;
  esac
  [ ! -f "$FILE" ] && exit 0
  FILES=("$FILE")
fi

# Self-log this firing (dormant unless the observability overlay is installed;
# reads no stdin, so the payload below is untouched).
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
  usage_log post_edit_lint PostToolUse "$ROOT" </dev/null || true
fi

# A shell edit is auto-fixed like a file-tool edit: one behaviour, no second mode.
lint_file() {
  local FILE="$1" IN_SRC
  ERRORS=""

  case "$FILE" in
  *.py)
    # Prefer 'uv run ruff' inside a uv-managed project so the hook uses
    # the same ruff the project itself uses; fall back to a system ruff.
    #
    # F401 (unused import) is reported but never auto-fixed here (PI-839):
    # agents make paired edits — edit k adds an import, edit k+1 adds its
    # usage — and this hook fires between them, when the import is
    # momentarily "unused". Auto-removing it turns edit k+1 into F821
    # undefined-name churn. Genuinely dead imports still fail `just lint`
    # and pre-commit, where the file set is settled.
    if { [ -f "$ROOT/pyproject.toml" ] || [ -f "$ROOT/uv.lock" ]; } && command -v uv &>/dev/null; then
      uv run ruff check --fix --unfixable F401 --quiet "$FILE" >/dev/null 2>&1 || true
      uv run ruff format --quiet "$FILE" >/dev/null 2>&1 || true
      ERRORS=$(uv run ruff check --quiet "$FILE" 2>&1 || true)
    elif command -v ruff &>/dev/null; then
      ruff check --fix --unfixable F401 --quiet "$FILE" >/dev/null 2>&1 || true
      ruff format --quiet "$FILE" >/dev/null 2>&1 || true
      ERRORS=$(ruff check --quiet "$FILE" 2>&1 || true)
    fi
    # mypy has no --fix; it only surfaces errors (strict mode, per mypy.ini).
    # Scoped to src/ — matches the `just typecheck` recipe's scope. FILE may
    # arrive absolute (rooted at $ROOT) or repo-relative ("src/foo.py"),
    # depending on the caller's tool payload — match both forms.
    IN_SRC=false
    case "$FILE" in
    "$ROOT"/src/* | src/*) IN_SRC=true ;;
    esac
    if [ -z "$ERRORS" ] && [ -f "$ROOT/mypy.ini" ] && [ "$IN_SRC" = true ]; then
      # --config-file is explicit (not cwd-relative discovery) so $ROOT/mypy.ini
      # loads correctly even if the hook fires from a subdirectory.
      if command -v uv &>/dev/null; then
        ERRORS=$(uv run --with "mypy>=1.10" mypy --config-file "$ROOT/mypy.ini" "$FILE" 2>&1 || true)
      elif command -v mypy &>/dev/null; then
        ERRORS=$(mypy --config-file "$ROOT/mypy.ini" "$FILE" 2>&1 || true)
      fi
    fi
    ;;
  *.js | *.ts | *.jsx | *.tsx)
    # Use bunx (bun's package runner) — consistent with project convention (PI-15).
    if command -v bunx &>/dev/null; then
      bunx eslint --fix --quiet "$FILE" 2>/dev/null || true
      ERRORS=$(bunx eslint --quiet "$FILE" 2>&1 || true)
    fi
    # tsc has no --fix and no single-file mode that respects tsconfig; it only
    # surfaces errors (strict mode, per tsconfig.base.json). .ts/.tsx only —
    # plain .js/.jsx isn't type-checked without checkJs.
    case "$FILE" in
    *.ts | *.tsx)
      if [ -z "$ERRORS" ] && [ "$TSC_DONE" = 0 ] && [ -f "$ROOT/tsconfig.json" ] && command -v bunx &>/dev/null; then
        TSC_DONE=1 # project-wide: once per call
        ERRORS=$(cd "$ROOT" && bunx tsc --noEmit 2>&1 || true)
      fi
      ;;
    esac
    ;;
  *.sh)
    # shfmt auto-fixes (like ruff format); shellcheck only surfaces errors.
    if command -v shfmt &>/dev/null; then
      shfmt -w -i 2 "$FILE" 2>/dev/null || true
    fi
    if command -v shellcheck &>/dev/null; then
      ERRORS=$(shellcheck -S error -x "$FILE" 2>&1 || true)
    fi
    ;;
  esac
}

TSC_DONE=0
BAD=()
REPORTS=()
for f in "${FILES[@]}"; do
  lint_file "$f"
  if [ -n "$ERRORS" ]; then
    BAD+=("$f")
    REPORTS+=("$ERRORS")
  fi
done

if [ "${#BAD[@]}" -gt 0 ] || [ "$SKIPPED" -gt 0 ]; then
  # Reports travel via stdin, not argv: a single argv entry is capped by the
  # OS (~128KB on Linux), so exactly the hugest reports — the ones the cap
  # exists for — would fail the exec with E2BIG and emit nothing (Codex review).
  {
    i=0
    while [ "$i" -lt "${#BAD[@]}" ]; do
      printf '%s\0%s\0' "${BAD[$i]}" "${REPORTS[$i]}"
      i=$((i + 1))
    done
  } | "$PY" -c "
import json, sys
parts = sys.stdin.read().split('\0')
chunks = []
for file, errors in zip(parts[0::2], parts[1::2]):
    # Token-efficiency (PI-651, epic #641): injected context persists in the
    # transcript and is re-sent every turn — cap the error text; the first lines
    # carry the actionable findings and the linter has the full report.
    lines = errors.splitlines()
    if len(lines) > 40:
        errors = '\n'.join(lines[:40]) + (
            f'\n… output truncated ({len(lines)} lines total) — run \`just lint\` for the full report.'
        )
    chunks.append(f'Lint errors in {file} (after auto-fix attempt) — please fix before continuing:\n{errors}')
if int(sys.argv[1]):
    chunks.append(f'Capped at {sys.argv[2]} files: {sys.argv[1]} more written by this command were not linted — run \`just lint\`.')
ctx = '\n\n'.join(chunks)
print(json.dumps({'hookSpecificOutput': {'hookEventName': 'PostToolUse', 'additionalContext': ctx}}))
" "$SKIPPED" "$MAX_FILES"
fi

exit 0
