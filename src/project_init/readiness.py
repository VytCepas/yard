"""``project-init doctor --readiness`` — how ready a repo is for an agent to work in (#1163).

Five levels, each needing the one below it:

- L1 tests exist
- L2 lint is green (``just lint`` exits 0)
- L3 the environment reproduces (a lockfile and a toolchain pin)
- L4 the default branch requires the ``ci-gate`` check (read from GitHub, never assumed)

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

_TEST_GLOBS = ("test_*.py", "*_test.py", "*.test.ts", "*.test.js", "*.spec.ts", "*_test.go")
_LOCKFILES = ("uv.lock", "bun.lock", "bun.lockb", "go.sum", "Cargo.lock", "package-lock.json")
_PINS = ("mise.toml", ".mise.toml", ".tool-versions", ".python-version", ".devcontainer")
_SKIP_DIRS = {".git", "node_modules", ".venv", "target", "__pycache__"}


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


def read_required_checks(repo: str, root: Path) -> list[str] | None:
    """Required status-check contexts on the default branch (classic + rulesets); None if unreadable."""
    branch = (_gh([f"repos/{repo}", "--jq", ".default_branch"]) or "").strip()
    if not branch:
        return None
    classic = _gh(
        [
            f"repos/{repo}/branches/{branch}/protection/required_status_checks",
            "--jq",
            ".contexts[]?",
        ]
    )
    rules = _gh(
        [
            "--paginate",
            f"repos/{repo}/rules/branches/{branch}",
            "--jq",
            '.[]? | select(.type == "required_status_checks")'
            " | .parameters.required_status_checks[]?.context",
        ]
    )
    if classic is None and rules is None:
        return None
    return [ln for ln in ((classic or "") + (rules or "")).splitlines() if ln.strip()]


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
    contexts = read_required_checks(repo, root)
    if contexts is None:
        return Criterion(
            4, name, "not checked", "branch protection not readable (gh auth or access)"
        )
    if "ci-gate" in contexts:
        return Criterion(4, name, "pass")
    return Criterion(4, name, "fail", "ci-gate is not a required check")


def assess(root: Path, *, run_lint: bool = True) -> Readiness:
    """Assess *root*; the level is the highest rung whose criterion and all below it pass."""
    root = root.resolve()
    tests = _has_tests(root)
    lock = any((root / n).exists() for n in _LOCKFILES) and any((root / n).exists() for n in _PINS)
    criteria = [
        Criterion(1, "tests exist", "pass" if tests else "fail"),
        _lint(root, run_lint),
        Criterion(
            3,
            "reproducible env",
            "pass" if lock else "fail",
            ""
            if lock
            else "needs a lockfile and a toolchain pin (mise.toml, .python-version, ...)",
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
