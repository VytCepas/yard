"""Scaffolded paths renamed to the naming standard (naming standard, 1.2.3), for the upgrade to migrate.

A project scaffolded before the rename still has the old names. ``upgrade`` reads this
table to move each old path to its new one before it measures drift, so the moved file
3-way merges against its recorded base like any other managed file, and a hand-edit
survives the rename. A row names a file or a whole directory, relative to the project
root; a directory row also carries every file the scaffolder does not own (a team's own
decision records under ``.agents/docs/adr/``, Terraform's lock file under ``infra/``).

File rows come before the directory that holds them, so a renamed file inside a renamed
directory lands at its final name. ``memory/`` and ``vault/`` are absent on purpose:
the upgrade never touches them, so a project keeps its seeded memory notes as they are.
The one exception is memory's own rules file, which the always-refreshed README links.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import PurePosixPath

#: The scaffolder version that renamed these paths.
RENAMED_IN = "1.2.3"

_SKILLS = (
    ("add_adr", "add-decision-record"),
    ("add_command", "add-command"),
    ("add_hook", "add-hook"),
    ("create_issue", "create-issue"),
    ("github_workflow", "github-workflow"),
    ("local_ci", "local-ci"),
    ("report_upstream_issue", "report-upstream-issue"),
    ("request_review", "request-review"),
    ("save_memory", "save-memory"),
    ("session_summary", "session-summary"),
    ("start_task", "start-task"),
    ("token_efficiency", "token-efficiency"),
)

_HOOKS = (
    ("_py.sh", "python-resolve.sh"),
    ("_usage_log.sh", "usage-log.sh"),
    ("workflow_state_reminder.sh", "workflow-state-reminder.sh"),
    ("pre_edit_issue_guard.py", "admission_issue_edit.py"),
    ("package_guard.py", "admission_package.py"),
    ("agent_guard_adapter.py", "admission_agent_adapter.py"),
    ("graphify_guard.sh", "admission-graphify.sh"),
    ("github_command_guard.sh", "admission-github-command.sh"),
    ("post_edit_lint.sh", "post-edit-lint.sh"),
    ("pre_commit_gate.sh", "pre-commit-gate.sh"),
    ("session_setup.sh", "session-setup.sh"),
)

_SCRIPTS = (
    ("backfill_board_done.sh", "backfill-board-done.sh"),
    ("check_branch_protection.sh", "check-branch-protection.sh"),
    ("check_test_contract.py", "check-test-contract.py"),
    ("contract_line.py", "contract-line.py"),
    ("create_issue.sh", "create-issue.sh"),
    ("create_nojira_pr.sh", "create-pr-without-issue.sh"),
    ("finish_pr.sh", "finish-pr.sh"),
    ("gen_code_map.py", "generate-code-map.py"),
    ("gh_host.sh", "gh-host.sh"),
    ("governance_gate.sh", "governance-gate.sh"),
    ("install_hooks.sh", "install-hooks.sh"),
    ("lint_context_budget.sh", "lint-context-budget.sh"),
    ("lint_memory.sh", "lint-memory.sh"),
    ("monitor_pr.sh", "watch-pr.sh"),
    ("promote_review.sh", "promote-review.sh"),
    ("push_branch.sh", "push-branch.sh"),
    ("push_wiki.sh", "push-wiki.sh"),
    ("setup_env_protection.sh", "setup-environment-protection.sh"),
    ("setup_github.sh", "setup-github.sh"),
    ("setup_graphify.sh", "setup-graphify.sh"),
    ("setup_rag.sh", "setup-rag.sh"),
    ("setup_models.sh", "setup-models.sh"),
    ("start_issue.sh", "start-issue.sh"),
    ("whats_deployed.sh", "what-is-deployed.sh"),
)

_GOVERNANCE = ".agents/governance"

#: ``(old, new)`` paths relative to a scaffolded project's root, files before directories.
TEMPLATE_RENAMES: tuple[tuple[str, str], ...] = (
    *((f".agents/hooks/{o}", f".agents/hooks/{n}") for o, n in _HOOKS),
    *((f".agents/scripts/{o}", f".agents/scripts/{n}") for o, n in _SCRIPTS),
    (".agents/docs/CODE_MAP.md", ".agents/docs/code-map.md"),
    (".agents/docs/adr/adr-template.md", ".agents/docs/adr/template.md"),
    (".agents/docs/adr/adr-001-memory-stack.md", ".agents/docs/adr/memory-stack.md"),
    (".agents/docs/adr/adr-002-mcp-choices.md", ".agents/docs/adr/mcp-choices.md"),
    # One decision series (yard#1168): both older homes end where the scaffold starts it.
    (".agents/docs/adr", "docs/decisions"),
    (".agents/docs/decisions", "docs/decisions"),
    (".agents/skills/INDEX.md", ".agents/skills/index.md"),
    # The one template-owned rules file in memory/: the refreshed README links schema.md (yard#1162 #4).
    (".agents/memory/SCHEMA.md", ".agents/memory/schema.md"),
    *((f".agents/skills/{o}", f".agents/skills/{n}") for o, n in _SKILLS),
    *((f".junie/skills/{o}", f".junie/skills/{n}") for o, n in _SKILLS),
    (f"{_GOVERNANCE}/AI_USAGE_POLICY.md", f"{_GOVERNANCE}/ai-usage-policy.md"),
    (
        f"{_GOVERNANCE}/NIST_RMF_CROSSWALK.md",
        f"{_GOVERNANCE}/nist-risk-management-framework-crosswalk.md",
    ),
    (
        f"{_GOVERNANCE}/examples/SYSTEM_CARD.template.md",
        f"{_GOVERNANCE}/examples/system-card-template.md",
    ),
    (
        f"{_GOVERNANCE}/examples/SYSTEM_CARD.example.md",
        f"{_GOVERNANCE}/examples/system-card-example.md",
    ),
    (
        f"{_GOVERNANCE}/examples/NO_AI_SYSTEM.template.md",
        f"{_GOVERNANCE}/examples/no-ai-system-template.md",
    ),
    ("PLAN.md", "plan.md"),
    ("infra", "infrastructure"),
    (".github/workflows/infra.yml", ".github/workflows/infrastructure.yml"),
)

#: Renamed leaf names (a hook, script or skill) that are distinctive enough to rewrite in text.
RENAMED_LEAVES: tuple[tuple[str, str], ...] = (*_HOOKS, *_SCRIPTS, *_SKILLS)

#: Old names the template rendered as a shim to the new one. Emptied when the shims retired
#: on 2026-12-01 (yard#1146); kept so a later rename can shim again without new plumbing.
SHIMMED_OLD_PATHS: frozenset[str] = frozenset()


def renamed(rel: str) -> str | None:
    """Return *rel*'s path after the rename, or ``None`` when no row moves it.

    Rows apply in order and each sees the previous one's result, so a file renamed
    inside a renamed directory gets both moves.
    """
    path = PurePosixPath(rel)
    moved = False
    for old, new in TEMPLATE_RENAMES:
        o = PurePosixPath(old)
        if path == o or o in path.parents:
            path = PurePosixPath(new) / path.relative_to(o)
            moved = True
    return path.as_posix() if moved else None


_FILE_LEAVES = tuple((o, n) for o, n in RENAMED_LEAVES if "." in o)
_MENTION = re.compile(
    r"(?<![A-Za-z0-9_-])("
    + "|".join(re.escape(o) for o, _n in sorted(_FILE_LEAVES, key=lambda p: -len(p[0])))
    + r")(?![A-Za-z0-9_])"
)


def rename_mentions(text: str) -> str:
    """Spell every renamed script or hook file name in *text* with its new name.

    For the text an upgrade does not re-render but the template wrote, such as the
    comments in ``.agents/config.yaml``. Bare words are left alone: ``create_issue``
    may be a key, while ``create_issue.sh`` is only ever the file.
    """
    new = dict(_FILE_LEAVES)
    return _MENTION.sub(lambda m: new[m.group(1)], text)


#: Old script or hook file name -> (its directory under ``.agents/``, new file name).
_SCRIPT_FILES = {
    **{o: ("hooks", n) for o, n in _HOOKS},
    **{o: ("scripts", n) for o, n in _SCRIPTS},
}
_CALL = re.compile(
    r"(?<![A-Za-z0-9_.-])("
    + "|".join(re.escape(o) for o in sorted(_SCRIPT_FILES, key=len, reverse=True))
    + r")(?![A-Za-z0-9_-]|\.[A-Za-z0-9])"
)
# The word a mention may sit in to be this project's own path: a flag or quote at most,
# never a variable, a URL or another directory.
_OWN_PATH = re.compile(r"""(?:[A-Za-z0-9_.-]*=)?["'`(\[@]*(?:\./)?\.agents/(hooks|scripts)/""")
# A change of directory, other than to the repository root.
_CHDIR = re.compile(
    r"(?<![\w-])(?:cd|pushd|chdir)(?![\w.-])"
    r"(?!\s*[\"']?\$(?:\(git rev-parse --show-toplevel\)|\{?(?:CLAUDE_PROJECT_DIR|GITHUB_WORKSPACE)\}?)"
    r"[\"']?(?:[\s;&)]|$))"
)
# Anything in a command that may run it in another directory, host or container.
_ELSEWHERE = re.compile(
    r"(?<!\S)(?:-[Cw]|--(?:directory|cwd|workdir|chdir)(?![\w-]))"
    r"|(?<![\w./-])(?:ssh|scp|docker|podman|kubectl|nsenter|chroot|git\s+clone)(?![\w./-])"
)
# A YAML folded scalar: its lines are one command.
_FOLDED = re.compile(r"(?m):\s*>[0-9+-]*\s*$")
_STEP = re.compile(
    r"\s*- (?:name|uses|run|id|if|env|shell|with|working-directory|continue-on-error|timeout-minutes):"
)


@dataclass(frozen=True)
class ScriptCall:
    """One old script or hook file name found in a line of an owner's file."""

    kind: str
    old: str
    new: str
    token: str  #: the name with whatever path is written before it
    own_path: bool  #: the project's ``.agents/`` path, run from the repository root


def _block_starts(lines: list[str], style: str) -> list[int]:
    """Where a new working directory may begin: a workflow step, a justfile recipe."""
    if style == "workflow":
        return [0, *(i for i, line in enumerate(lines) if i and _STEP.match(line))]
    if style == "justfile":
        return [0] + [
            i
            for i, line in enumerate(lines)
            if i and line[:1].strip() and (not lines[i - 1].strip() or lines[i - 1][:1].isspace())
        ]
    return [0]


def _whole_file_elsewhere(text: str, style: str, starts: list[int]) -> bool:
    """A file-wide setting, or a checkout that puts something else where the project was."""
    if style == "justfile":
        return re.search(r"(?m)^set\s+working-directory", text) is not None
    if style != "workflow":
        return False
    if re.search(r"(?m)(?:^\s*|[{,]\s*)(?:defaults|repository):", text):
        return True
    lines = text.split("\n")
    steps = ("\n".join(lines[a:b]) for a, b in zip(starts, [*starts[1:], len(lines)], strict=True))
    return any("actions/checkout" in s and re.search(r"(?m)^\s*path:", s) for s in steps)


def _command(lines: list[str], index: int, start: int, end: int) -> str:
    """The logical command *index* is part of: continued lines, or a folded step, joined."""
    if _FOLDED.search("\n".join(lines[start:end])):
        return "\n".join(lines[start:end])
    first = last = index
    while first and lines[first - 1].rstrip().endswith("\\"):
        first -= 1
    while last + 1 < len(lines) and lines[last].rstrip().endswith("\\"):
        last += 1
    return "\n".join(lines[first : last + 1])


def rewrite_script_calls(
    text: str, decide: Callable[[ScriptCall], str], style: str = ""
) -> tuple[str, list[tuple[int, ScriptCall]]]:
    """Apply *decide* (``rewrite``, ``report`` or ``leave``) to every old script name in *text*.

    *style* is ``workflow``, ``justfile`` or empty, and says how far a ``cd`` reaches.
    Returns the text, in which only the names answered with ``rewrite`` changed, and
    ``(line number, call)`` for each one answered with ``report``.
    """
    reported: list[tuple[int, ScriptCall]] = []
    original = text.split("\n")
    lines = list(original)
    starts = _block_starts(original, style)
    everywhere = _whole_file_elsewhere(text, style, starts)
    for index, line in enumerate(original):
        if not _CALL.search(line):
            continue
        start = max(s for s in starts if s <= index)
        end = min((s for s in starts if s > index), default=len(original))
        other = (
            everywhere
            or any("working-directory" in row for row in original[start:end])
            or _ELSEWHERE.search(_command(original, index, start, end)) is not None
        )

        def _one(
            match: re.Match[str],
            line: str = line,
            number: int = index + 1,
            above: tuple[str, ...] = tuple(original[start:index]),
            other: bool = other,  # noqa: FBT001 — bound per line, never passed
        ) -> str:
            old = match.group(1)
            kind, new = _SCRIPT_FILES[old]
            before = line[: match.start()]
            word = re.search(r"\S*$", before)
            path = re.search(r"""[^\s"'`=(]*$""", before)
            assert word is not None and path is not None
            found = _OWN_PATH.fullmatch(word.group(0))
            own = (
                found is not None
                and found.group(1) == kind
                and not other
                and _CHDIR.search("\n".join([*above, before])) is None
            )
            call = ScriptCall(kind, old, new, path.group(0) + old, own)
            answer = decide(call)
            if answer == "report":
                reported.append((number, call))
            return new if answer == "rewrite" else old

        lines[index] = _CALL.sub(_one, line)
    return "\n".join(lines), reported
