"""Package-existence guard (PI-564): supply-chain check before any install.

PreToolUse hook on Bash. Intercepts `uv add`, `bun add`, `pip install`,
`npm install`, and `cargo add` in their common spellings, also on a later
line, behind `sudo` or inside `sh -c '…'`, and checks each package name
against its registry before letting the install through:

- a name that doesn't exist on the registry (404) is very likely a typo or a
  hallucinated dependency name — flagged before the install can typosquat
  or simply fail with a confusing error further down;
- a name that DOES exist but sits within a small edit distance of a
  well-known popular package (e.g. ``reqeusts`` vs ``requests``) is flagged
  as a possible typosquat.

Same ask/deny split as prod_guard.py (ADR-012):

- ``ask``  where a person answers the prompt — they confirm or reject;
- ``deny`` in auto mode and fully autonomous sessions — a question there waits
  with no time limit. The refusal names a way for a name that is right.

The popular-package lists below are a small curated subset per ecosystem,
not a literal top-1000 — good enough to catch the common typosquat targets
without embedding (and maintaining) a large static list.

Fail-open by design, in two senses: a network failure never blocks an
install (better to skip the check than to wedge the agent when offline),
and any internal error lets the command proceed, same as prod_guard.py.
It reads the text of a command and runs none of it: what is piped into a
shell, or a tool name the shell puts together, is not seen.
This is a guardrail, not the security boundary (ADR-007) — lockfile pinning
and hash verification are what actually stop a compromised dependency.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

# (the first two words of a command, ecosystem)
_INSTALL_VERBS: dict[tuple[str, str], str] = {
    ("uv", "add"): "pypi",
    ("pip", "install"): "pypi",  # `pip3`, `python -m pip` and `uv pip` are read as pip
    ("bun", "add"): "npm",
    ("bun", "install"): "npm",
    ("npm", "install"): "npm",
    ("npm", "i"): "npm",
    ("npm", "add"): "npm",
    ("cargo", "add"): "crates",
}

# A command that names none of these installs nothing, so it is not taken apart.
_MENTIONS_TOOL = re.compile(r"\b(?:uv|pip[\d.]*|bun|npm|cargo)\b")

# Words that run a later word as the command. Their options are not modelled
# (`sudo -u NAME uv add …`): behind one, an install is looked for at every word.
_RUNS_A_COMMAND = frozenset(
    [
        "sudo",
        "doas",
        "env",
        "time",
        "timeout",
        "nice",
        "nohup",
        "command",
        "builtin",
        "exec",
        "xargs",
        "then",
        "do",
        "else",
        "if",
        "while",
        "until",
        "!",
        "{",
    ]
)
_SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ksh"})
_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\+?=")
_HEREDOC = re.compile(r"<<-?[ \t]*(?:'([^'\n]*)'|\"([^\"\n]*)\"|\\?([^\s;&|<>()]+))")

# Registry lookup base URLs — overridable via env for tests (a local mock
# HTTP server) without touching the real network.
_REGISTRY_URL_TEMPLATES = {
    "pypi": os.environ.get("PACKAGE_GUARD_PYPI_URL", "https://pypi.org/pypi/{name}/json"),
    "npm": os.environ.get("PACKAGE_GUARD_NPM_URL", "https://registry.npmjs.org/{name}"),
    "crates": os.environ.get("PACKAGE_GUARD_CRATES_URL", "https://crates.io/api/v1/crates/{name}"),
}

_TIMEOUT_SECONDS = 2.0

# Curated top packages per ecosystem — typosquat reference set, not exhaustive.
_POPULAR: dict[str, set[str]] = {
    "pypi": {
        "requests",
        "numpy",
        "pandas",
        "flask",
        "django",
        "pytest",
        "boto3",
        "urllib3",
        "click",
        "pyyaml",
        "setuptools",
        "pip",
        "wheel",
        "certifi",
        "idna",
        "charset-normalizer",
        "six",
        "python-dateutil",
        "attrs",
        "packaging",
        "cryptography",
        "jinja2",
        "markupsafe",
        "sqlalchemy",
        "pydantic",
        "aiohttp",
        "fastapi",
        "uvicorn",
        "scipy",
        "matplotlib",
        "pillow",
        "beautifulsoup4",
        "lxml",
        "pyjwt",
        "redis",
        "celery",
        "gunicorn",
        "httpx",
        "typer",
        "rich",
    },
    "npm": {
        "react",
        "react-dom",
        "lodash",
        "express",
        "axios",
        "vue",
        "webpack",
        "typescript",
        "eslint",
        "prettier",
        "jest",
        "babel",
        "chalk",
        "commander",
        "moment",
        "dayjs",
        "uuid",
        "async",
        "underscore",
        "jquery",
        "next",
        "vite",
        "rollup",
        "yargs",
        "dotenv",
        "cors",
        "body-parser",
        "mongoose",
        "socket.io",
        "prop-types",
        "classnames",
        "redux",
        "rxjs",
        "tslib",
        "semver",
        "glob",
        "minimist",
        "debug",
        "chokidar",
    },
    "crates": {
        "serde",
        "tokio",
        "clap",
        "rand",
        "regex",
        "log",
        "anyhow",
        "thiserror",
        "reqwest",
        "async-trait",
        "futures",
        "chrono",
        "uuid",
        "serde_json",
        "itertools",
        "once_cell",
        "lazy_static",
        "bytes",
        "hyper",
        "tracing",
        "clap_derive",
        "num_cpus",
        "crossbeam",
        "parking_lot",
        "rayon",
        "syn",
        "quote",
        "proc-macro2",
        "libc",
        "cfg-if",
        "bitflags",
    },
}

# Flags that consume the NEXT token as a value, not a package name (e.g.
# `uv add --group dev requests` — "dev" is a PEP 735 group name, not a
# package). Not exhaustive — a missed flag just means one extra registry
# lookup, which is harmless.
_VALUE_TAKING_FLAGS: dict[str, set[str]] = {
    # Every one in the help of `uv add`, `uv pip install` and `pip install`.
    "pypi": set(
        [
            "-b",
            "-C",
            "-c",
            "-e",
            "-f",
            "-g",
            "-i",
            "-m",
            "-P",
            "-p",
            "-r",
            "-t",
            "--abi",
            "--all-releases",
            "--allow-insecure-host",
            "--bounds",
            "--branch",
            "--build-constraint",
            "--build-constraints",
            "--cache-dir",
            "--cert",
            "--client-cert",
            "--color",
            "--config-file",
            "--config-setting",
            "--config-settings",
            "--config-settings-package",
            "--constraint",
            "--constraints",
            "--default-index",
            "--directory",
            "--editable",
            "--exclude-newer",
            "--exclude-newer-package",
            "--excludes",
            "--exists-action",
            "--extra",
            "--extra-index-url",
            "--find-links",
            "--fork-strategy",
            "--group",
            "--implementation",
            "--index",
            "--index-strategy",
            "--index-url",
            "--keyring-provider",
            "--link-mode",
            "--log",
            "--marker",
            "--no-binary",
            "--no-binary-package",
            "--no-build-isolation-package",
            "--no-build-package",
            "--no-editable-package",
            "--no-install-package",
            "--no-sources-package",
            "--only-binary",
            "--only-final",
            "--optional",
            "--overrides",
            "--package",
            "--platform",
            "--prefix",
            "--prerelease",
            "--progress-bar",
            "--project",
            "--proxy",
            "--python",
            "--python-platform",
            "--python-version",
            "--refresh-package",
            "--reinstall-package",
            "--report",
            "--requirement",
            "--requirements",
            "--requirements-from-script",
            "--resolution",
            "--resume-retries",
            "--retries",
            "--rev",
            "--root",
            "--root-user-action",
            "--script",
            "--src",
            "--tag",
            "--target",
            "--timeout",
            "--torch-backend",
            "--trusted-host",
            "--upgrade-group",
            "--upgrade-package",
            "--upgrade-strategy",
            "--uploaded-prior-to",
            "--use-deprecated",
            "--use-feature",
        ]
    ),
    "npm": {"--registry", "--tag", "--save-prefix"},
    "crates": {"--features", "-F", "--rename", "--target", "--registry"},
}

# Nobody answers the prompt in these modes, so refuse. `auto` is one: Claude Code puts
# a hook's "ask" to the person there too, with no time limit (prod_guard, ADR-012).
_AUTONOMOUS_MODES = {"auto", "bypassPermissions", "dangerouslySkipPermissions"}

# Said with a refusal only: there nobody can say yes to a name that is right.
_WAY_FOR_A_RIGHT_NAME = (
    ". If a name is right, the operator can run this exact command themselves; or, "
    "once its spelling is checked, write it into the project's dependency file by hand "
    "and install from that file (`uv sync`, `npm install`, `bun install`, "
    "`pip install -r requirements.txt`, `cargo build`)"
)


def _find_obs_dir(start: Path) -> Path | None:
    """Locate the overlay marker dir (.agents/observability/), or None.

    Prefers ``$CLAUDE_PROJECT_DIR``; otherwise walks up from *start* (the Bash
    cwd, which may be a subdirectory after ``cd``), mirroring ``_find_config``.
    """
    env = os.environ.get("CLAUDE_PROJECT_DIR")
    if env:
        obs = Path(env) / ".agents" / "observability"
        return obs if obs.is_dir() else None
    for candidate in (start, *start.parents):
        obs = candidate / ".agents" / "observability"
        if obs.is_dir():
            return obs
    return None


def _redact_command(command: str) -> str:
    """Truncate to 500 chars and redact common secret patterns."""
    cmd = command[:500]
    cmd = re.sub(r"(?i)(token|key|secret|password|auth|api_key)=[\w-]+", r"\1=***", cmd)
    return re.sub(r"://[^@]+@", r"://***@", cmd)


def usage_log(payload: dict, root: Path, decision: str, command: str) -> None:
    """Append a self-log line iff the observability overlay is installed (#406).

    Shipped-always-dormant: no-ops unless ``.agents/observability/`` exists.
    Uses the *already-parsed* ``payload`` (no second stdin read) and is fully
    fail-open — it must never raise or block the guard.
    """
    try:
        obs = _find_obs_dir(root)
        if obs is None:
            return
        line = {
            # time.gmtime keeps this portable across every Python 3 (no
            # datetime.UTC, which is 3.11+) — scaffolded projects may run older.
            "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "hook": "package_guard",
            "event": "PreToolUse",
            "project": str(obs.parent.parent),
            "decision": decision,
            "command": _redact_command(command),
        }
        session = payload.get("session_id") or os.environ.get("CLAUDE_SESSION_ID")
        if session:
            line["session"] = session
        with (obs / "usage.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(line) + "\n")
    except Exception:  # noqa: BLE001 — logging must never break the guard
        return


def _quoted(text: str, i: int, escapes: bool) -> int:
    """Where the quote opened just before *i* ends (the index of its closing mark)."""
    mark = text[i - 1]
    while i < len(text) and text[i] != mark:
        i += 2 if escapes and text[i] == "\\" else 1
    return min(i, len(text))


def _heredoc(text: str, i: int) -> re.Match[str] | None:
    return None if text.startswith("<<<", i) else _HEREDOC.match(text, i)


def _bodies(text: str, i: int, heredocs: list[re.Match[str]]) -> tuple[list[str], int]:
    """The texts of the heredocs opened on the line before *i*, and where the last one ends."""
    bodies: list[str] = []
    for opened in heredocs:
        closing = next(g for g in opened.groups() if g is not None)
        tabs = "\t" if opened[0].startswith("<<-") else ""
        lines: list[str] = []
        while i < len(text):
            end = text.find("\n", i)
            end = len(text) if end < 0 else end
            line, i = text[i:end], end + 1
            if line.lstrip(tabs) == closing:
                break
            lines.append(line)
        bodies.append("\n".join(lines))
    return bodies, i


def _inside(text: str, i: int) -> tuple[str, int]:
    """The text of the substitution opened at *i* (`$(` or a backtick) and where it ends."""
    if text[i] == "`":
        end = _quoted(text, i + 1, escapes=True)
        return text[i + 1 : end], end + 1
    depth, j = 1, i + 2
    heredocs: list[re.Match[str]] = []
    while j < len(text):
        if opened := _heredoc(text, j):
            heredocs.append(opened)
            j = opened.end()
            continue
        ch = text[j]
        j += 1
        if ch == "\n":
            j, heredocs = _bodies(text, j, heredocs)[1], []
        elif ch in "'\"":
            j = _quoted(text, j, escapes=ch == '"') + 1
        elif ch == "\\":
            j += 1
        depth += {"(": 1, ")": -1}.get(ch, 0)
        if not depth:
            return text[i + 2 : j - 1], j
    return text[i + 2 :], len(text)


def _commands(text: str) -> list[list[str]]:
    """The commands in a shell text, each as its words.

    A command ends where a shell ends it: a new line, `;`, `&`, `|`, a bracket
    of a subshell. Quotes hold words together, a backslash joins a line to the
    next, a comment is nothing. What runs inside another text counts too: a
    substitution, `sh -c '…'`, and a heredoc that a shell reads. The body of
    any other heredoc is data: it may quote an install, it does not run one.
    """
    found: list[list[str]] = []
    words: list[str] = []
    word: list[str] | None = None  # the pieces of the word being read
    redirected = False  # the next word is a file, not an argument
    heredocs: list[re.Match[str]] = []  # the ones opened on this line
    line_from = 0  # the first command of this line
    i, n = 0, len(text)

    def add(piece: str) -> None:
        nonlocal word
        if word is None:
            word = []
        word.append(piece)

    def end_word() -> None:
        nonlocal word, redirected
        if word is not None:
            if not redirected:
                words.append("".join(word))
            redirected = False
        word = None

    def end_command() -> None:
        nonlocal words, redirected
        end_word()
        redirected = False
        if words:
            found.append(words)
        words = []

    while i < n:
        ch = text[i]
        if text.startswith("\\\n", i):
            i += 2
        elif ch == "\\":
            add(text[i + 1 : i + 2])
            i += 2
        elif ch == "'" or text.startswith("$'", i):
            i += 1 if ch == "'" else 2
            end = _quoted(text, i, escapes=ch == "$")
            add(text[i:end])
            i = end + 1
        elif ch == '"':
            add("")
            i += 1
            while i < n and text[i] != '"':
                if text[i] == "`" or text.startswith("$(", i):
                    inner, i = _inside(text, i)
                    found.extend(_commands(inner))
                elif text.startswith("\\\n", i):
                    i += 2
                else:
                    i += text[i] == "\\"
                    add(text[i : i + 1])
                    i += 1
            i += 1
        elif ch == "`" or text.startswith("$(", i):
            inner, i = _inside(text, i)
            found.extend(_commands(inner))
            add("")
        elif ch == "#" and word is None:
            end = text.find("\n", i)
            i = n if end < 0 else end
        elif opened := _heredoc(text, i):
            end_word()
            heredocs.append(opened)
            i = opened.end()
        elif ch in "<>" or text.startswith("&>", i):
            if word is not None and "".join(word).isdigit():  # the 2 of `2>&1`
                word = None
            end_word()
            while i < n and text[i] in "<>&|!":
                i += 1
            redirected = True
        elif ch == "\n":
            end_command()
            runs = any(map(_reads_commands, found[line_from:]))
            bodies, i = _bodies(text, i + 1, heredocs)
            for body in bodies if runs else []:
                found.extend(_commands(body))
            heredocs, line_from = [], len(found)
        elif ch in ";&|()":
            end_command()
            i += 1
        elif ch in " \t":
            end_word()
            i += 1
        else:
            add(ch)
            i += 1
    end_command()
    return found


def _name(word: str) -> str:
    return word.rpartition("/")[2]


def _starts(words: list[str]) -> list[int]:
    """Where the command itself may start: past assignments, and behind a word
    that runs another command at any later word."""
    start = 0
    while start < len(words) and _ASSIGNMENT.match(words[start]):
        start += 1
    if start < len(words) and _name(words[start]) in _RUNS_A_COMMAND:
        return list(range(start + 1, len(words)))
    return [start] if start < len(words) else []


def _reads_commands(words: list[str]) -> bool:
    """True for a shell with nothing to run but its input: `bash`, `sudo sh -s`."""
    at = next((i for i in _starts(words) if _name(words[i]) in _SHELLS), None)
    return at is not None and all(w.startswith("-") for w in words[at + 1 :])


def _given_text(name: str, args: list[str]) -> str:
    """The commands that `eval …` or `sh -c '…'` is given as text."""
    if name == "eval":
        return " ".join(args)
    given = next((k for k, w in enumerate(args) if re.fullmatch(r"-[a-z]*c[a-z]*", w)), None)
    return "" if given is None else " ".join(args[given + 1 : given + 2])


def _tool(words: list[str]) -> tuple[str, list[str]]:
    """The tool a command starts and what follows it, with every way to start pip read as `pip`."""
    name, args = _name(words[0]), words[1:]
    if re.fullmatch(r"python[\d.]*", name) and args[:1] == ["-m"]:
        name, args = "".join(args[1:2]), args[2:]
    elif name == "uv" and args[:1] == ["pip"]:
        name, args = "pip", args[1:]
    return ("pip" if re.fullmatch(r"pip[\d.]*", name) else name), args


def _installs(words: list[str]) -> list[tuple[str, list[str]]]:
    """Each install that one command runs: its ecosystem and its arguments."""
    for i in _starts(words):
        name, args = _tool(words[i:])
        if name in _SHELLS or name == "eval":
            inner = _commands(_given_text(name, args))
            return [install for command in inner for install in _installs(command)]
        for at, verb in enumerate(args):
            if ecosystem := _INSTALL_VERBS.get((name, verb)):
                return [(ecosystem, args[at + 1 :])]
            if not verb.startswith("-") and not (at and args[at - 1].startswith("-")):
                break  # past the tool's own options and their values: another verb
    return []


def _extract_packages(tokens: list[str], ecosystem: str) -> list[str]:
    """Pull candidate package names out of the args after the install verb.

    Best-effort tokenizer, not a full CLI-argument parser, but flags that
    take a value (e.g. `--group dev`, `-F derive`) have that value skipped
    too — otherwise `uv add --group dev requests` would check "dev" against
    PyPI and false-positive-flag an extremely common, entirely legitimate
    command. `--flag=value` inline form carries its own value already, so
    only the separate `--flag value` form needs the lookahead skip.
    Local paths and VCS URLs are skipped outright (not registry packages).
    """
    value_flags = _VALUE_TAKING_FLAGS.get(ecosystem, set())
    packages: list[str] = []
    skip_next = False
    for tok in tokens:
        if skip_next:
            skip_next = False
            continue
        if not tok:
            continue
        if tok.startswith("-"):
            if "=" not in tok and tok in value_flags:
                skip_next = True
            continue
        if tok.startswith(("git+", "http://", "https://", "git@", ".", "/")) or "$" in tok:
            continue  # nor is a name that only the shell will know
        if tok.endswith((".whl", ".gz", ".tgz", ".zip")) or re.match(r"[\w.-]+[:/]", tok):
            continue  # a file, `github:owner/repo`, `owner/repo`
        name = tok
        if ecosystem == "pypi":
            m = re.match(r"^([A-Za-z0-9_.-]+)", tok)
            name = m.group(1) if m else tok
        elif ecosystem == "npm":
            if name.startswith("@"):
                at_positions = [i for i, c in enumerate(name) if c == "@"]
                if len(at_positions) > 1:
                    name = name[: at_positions[1]]
            elif "@" in name:
                name = name.split("@", 1)[0]
        elif ecosystem == "crates" and "@" in name:
            name = name.split("@", 1)[0]
        if name:
            packages.append(name)
    return packages


def _registry_status(ecosystem: str, name: str) -> int | None:
    """HTTP status for *name* on its registry, or None on any network failure
    (fail-open — a check that can't complete must never block the install)."""
    template = _REGISTRY_URL_TEMPLATES.get(ecosystem)
    if template is None:
        return None
    url = template.format(name=urllib.parse.quote(name, safe=""))
    try:
        req = urllib.request.Request(  # noqa: S310 — url is built from a fixed https:// template
            url, headers={"User-Agent": "project-init-package-guard"}
        )
        with urllib.request.urlopen(req, timeout=_TIMEOUT_SECONDS) as resp:  # noqa: S310 — same fixed https:// template
            return resp.status
    except urllib.error.HTTPError as exc:
        return exc.code
    except Exception:  # noqa: BLE001 — any network failure fails open
        return None


def _edit_distance(a: str, b: str) -> int:
    if a == b:
        return 0
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        curr = [i] + [0] * len(b)
        for j, cb in enumerate(b, 1):
            cost = 0 if ca == cb else 1
            curr[j] = min(prev[j] + 1, curr[j - 1] + 1, prev[j - 1] + cost)
        prev = curr
    return prev[-1]


def check_package(ecosystem: str, name: str) -> str | None:
    """Return a flagged-reason string for *name*, or None if it's fine."""
    popular = _POPULAR.get(ecosystem, set())
    lname = name.lower()
    if lname in popular:
        return None
    status = _registry_status(ecosystem, name)
    if status is None:
        return None  # network unavailable — fail open
    if status == 404:
        return f"{name!r} was not found on {ecosystem} — check for a typo before installing"
    if len(lname) > 4:
        for candidate in popular:
            if lname != candidate and _edit_distance(lname, candidate) <= 2:
                return (
                    f"{name!r} exists on {ecosystem} but is suspiciously close to the "
                    f"popular package {candidate!r} — possible typosquat, verify before installing"
                )
    return None


def evaluate(command: str, permission_mode: str) -> dict | None:
    """Return the hook verdict for *command*, or None to let it through."""
    if not _MENTIONS_TOOL.search(command):
        return None
    flags: list[str] = []
    for words in _commands(command):
        for ecosystem, args in _installs(words):
            for name in _extract_packages(args, ecosystem):
                warning = check_package(ecosystem, name)
                if warning:
                    flags.append(warning)
    if not flags:
        return None
    reason = "package_guard: " + "; ".join(flags)
    decision = "deny" if permission_mode in _AUTONOMOUS_MODES else "ask"
    if decision == "deny":
        reason += _WAY_FOR_A_RIGHT_NAME
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": decision,
            "permissionDecisionReason": reason,
        }
    }


def main() -> int:
    """Read the PreToolUse payload from stdin; print a verdict if any."""
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError:
        return 0
    if not isinstance(payload, dict):
        return 0
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        tool_input = {}
    command = (tool_input.get("command") or "").strip()
    if not command:
        return 0
    mode = payload.get("permission_mode") or payload.get("permissionMode") or ""
    root = Path(payload.get("cwd") or ".")
    try:
        verdict = evaluate(command, mode)
    except Exception:  # noqa: BLE001 — guardrail must never break the session
        verdict = None

    decision = "allow"
    if verdict is not None:
        raw_decision = verdict.get("hookSpecificOutput", {}).get("permissionDecision", "allow")
        decision = "block" if raw_decision == "deny" else raw_decision

    # Self-log this firing from the same parsed payload (no second stdin read,
    # #406). Dormant unless the observability overlay is installed; fail-open.
    usage_log(payload, root, decision, command)

    if verdict is not None:
        sys.stdout.write(json.dumps(verdict))
    return 0


if __name__ == "__main__":
    if sys.argv[1:2] in (["-h"], ["--help"]):  # --help does no work (#992)
        print((__doc__ or "").strip())
        sys.exit(0)
    sys.exit(main())
