"""``project-init doctor --readiness`` — how ready a repo is for an agent to work in (#1163).

Five levels, each needing the one below it:

- L1 tests exist: a test file by name, or a ``.sh``, ``.bats`` or ``.sql`` file under
  ``tests/``. A justfile ``test`` recipe alone does not count: the scaffold ships one that
  runs with no tests.
- L2 lint is green (``just lint`` exits 0)
- L3 the environment reproduces (a toolchain pin, and a lockfile where there is a package
  ecosystem)
- L4 the default branch requires the check that the ``ci-gate`` job reports, under its name
  (read from GitHub, never assumed)

A criterion that cannot be read (no ``gh``, no GitHub origin, ``--no-run``) is
``not checked``: it stops the climb and is reported as such, so a level is never
claimed on a guess. Deterministic: no LLM.
"""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

Status = Literal["pass", "fail", "not checked"]

_TEST_GLOBS = (
    "test_*.py",
    "*_test.py",
    "*.test.ts",
    "*.test.js",
    "*.spec.ts",
    "*_test.go",
    "tests/**/*.sh",
    "tests/**/*.bats",
    "tests/**/*.sql",
)
_LOCKFILES = ("uv.lock", "bun.lock", "bun.lockb", "go.sum", "Cargo.lock", "package-lock.json")
_PINS = ("mise.toml", ".mise.toml", ".tool-versions", ".python-version", ".devcontainer")
_ECOSYSTEMS = ("pyproject.toml", "requirements.txt", "package.json", "go.mod", "Cargo.toml")
_SKIP_DIRS = {".git", "node_modules", ".venv", "target", "__pycache__"}
_GATE_JOB = "ci-gate"


@dataclass(frozen=True)
class Criterion:
    """One readiness criterion and what was found."""

    level: int
    name: str
    status: Status
    detail: str = ""


@dataclass(frozen=True)
class Readiness:
    """The assessed level of a repo and the criteria behind it."""

    repo: Path
    level: int
    criteria: list[Criterion]


def _gh(args: list[str]) -> str | None:
    """Stdout of ``gh api <args>``, or None when it cannot be read."""
    try:
        proc = subprocess.run(
            ["gh", "api", *args], capture_output=True, text=True, timeout=30, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return proc.stdout if proc.returncode == 0 else None


def github_repo(root: Path) -> str | None:
    """``owner/name`` of the GitHub origin of *root*, else None."""
    try:
        url = subprocess.run(
            ["git", "-C", str(root), "remote", "get-url", "origin"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        ).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return None
    m = re.search(
        r"^(?:https?://(?:[^/@]+@)?github\.com/|git@github\.com:|ssh://git@github\.com/)"
        r"([A-Za-z0-9._-]+/[A-Za-z0-9._-]+?)(?:\.git)?/?$",
        url,
    )
    return m.group(1) if m else None


def required_check_name(root: Path) -> str | None:
    """The check name GitHub reports for the ``ci-gate`` job: its job-level ``name:``, else its id.

    None when the repo has no such job.
    """
    for wf in sorted((root / ".github" / "workflows").glob("*.y*ml")):
        text = wf.read_text(errors="ignore") + "\n"
        job = re.search(rf"^  {_GATE_JOB}:.*\n((?:    .*\n| *(?:#.*)?\n)*)", text, re.M)
        if job:
            name = re.search(r"""^    name: *(["']?)(.+?)\1(?: +#.*)? *$""", job[1], re.M)
            return name[2] if name else _GATE_JOB
    return None


def gate_is_required(repo: str, gate: str) -> bool | None:
    """Whether *gate* is a required check on the default branch; None when that cannot be known.

    Both the branch endpoint and the rulesets endpoint are read. A check either one lists is
    required. A failed read may be the one that lists it, so a check missing from the readable
    endpoint is None, not False.
    """
    branch = (_gh([f"repos/{repo}", "--jq", ".default_branch"]) or "").strip()
    if not branch:
        return None
    reads = [
        _gh(
            [
                f"repos/{repo}/branches/{branch}",
                "--jq",
                ".protection.required_status_checks.contexts[]?",
            ]
        ),
        _gh(
            [
                "--paginate",
                f"repos/{repo}/rules/branches/{branch}",
                "--jq",
                '.[]? | select(.type == "required_status_checks")'
                " | .parameters.required_status_checks[]?.context",
            ]
        ),
    ]
    listed = {ln.strip() for read in reads if read for ln in read.splitlines()}
    if gate in listed:
        return True
    if any(read is None for read in reads):
        return None
    return False


def _has_tests(root: Path) -> bool:
    for pattern in _TEST_GLOBS:
        for hit in root.rglob(pattern):
            if not _SKIP_DIRS & set(hit.relative_to(root).parts):
                return True
    return False


def _lint(root: Path, run: bool) -> Criterion:
    if not run:
        return Criterion(2, "lint green", "not checked", "skipped (--no-run)")
    if not (root / "justfile").exists():
        return Criterion(2, "lint green", "fail", "no justfile with a `lint` recipe")
    try:
        proc = subprocess.run(
            ["just", "lint"], cwd=root, capture_output=True, text=True, timeout=600, check=False
        )
    except FileNotFoundError:
        return Criterion(2, "lint green", "not checked", "`just` is not installed")
    except subprocess.TimeoutExpired:
        return Criterion(2, "lint green", "not checked", "`just lint` timed out")
    if proc.returncode == 0:
        return Criterion(2, "lint green", "pass")
    return Criterion(2, "lint green", "fail", f"`just lint` exited {proc.returncode}")


def _protection(root: Path) -> Criterion:
    name = "required checks on default branch"
    repo = github_repo(root)
    if repo is None:
        return Criterion(4, name, "not checked", "no GitHub origin")
    gate = required_check_name(root)
    if gate is None:
        return Criterion(4, name, "fail", "no ci-gate job in .github/workflows")
    required = gate_is_required(repo, gate)
    if required is None:
        return Criterion(
            4, name, "not checked", "branch protection not readable (gh auth or access)"
        )
    if required:
        return Criterion(4, name, "pass")
    return Criterion(4, name, "fail", f"{gate} is not a required check")


def assess(root: Path, *, run_lint: bool = True) -> Readiness:
    """Assess *root*; the level is the highest rung whose criterion and all below it pass."""
    root = root.resolve()
    tests = _has_tests(root)
    ecosystem = any((root / n).exists() for n in _ECOSYSTEMS)
    lock = not ecosystem or any((root / n).exists() for n in _LOCKFILES)
    pin = any((root / n).exists() for n in _PINS)
    criteria = [
        Criterion(1, "tests exist", "pass" if tests else "fail"),
        _lint(root, run_lint),
        Criterion(
            3,
            "reproducible env",
            "pass" if lock and pin else "fail",
            ""
            if lock and pin
            else "needs a toolchain pin (mise.toml, .python-version, ...) and, in a package ecosystem, a lockfile",
        ),
        _protection(root),
    ]
    level = 0
    for crit in criteria:
        if crit.status != "pass":
            break
        level = crit.level
    return Readiness(root, level, criteria)


def render(result: Readiness) -> str:
    """Plain-text report for one repo."""
    lines = [f"{result.repo}: L{result.level}"]
    for c in result.criteria:
        extra = f" ({c.detail})" if c.detail else ""
        lines.append(f"  L{c.level}  {c.status.upper():<11} {c.name}{extra}")
    return "\n".join(lines)


def to_json(result: Readiness) -> dict[str, object]:
    """JSON-ready form for ``--json`` and ``--fleet``."""
    return {
        "repo": str(result.repo),
        "level": result.level,
        "criteria": [
            {"level": c.level, "name": c.name, "status": c.status, "detail": c.detail}
            for c in result.criteria
        ],
    }


def dump(results: list[Readiness]) -> str:
    """The fleet as JSON text."""
    return json.dumps([to_json(r) for r in results], indent=2)
