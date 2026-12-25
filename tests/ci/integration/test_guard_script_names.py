"""The plugins name the wrapper a project really has, and keep the rule without one (yard#1203)."""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

import pytest

from project_init import renames
from tests.ci.integration.test_dag_workflow import (
    TEMPLATE_HOOK,
    _denied,
    _deny_reason,
    _load_module,
    _project_with_hook,
    _run_guard_hook,
)

REPO = Path(__file__).resolve().parents[3]
FALLBACK_HOOKS = REPO / "templates" / "lifecycle-fallback" / "dot_agents" / "hooks"
PLUGIN_HOOKS = REPO / "plugins" / "project-init-lifecycle" / "hooks"

# command, newer spelling, older spelling
_SPELLED = [
    ("git push --force-with-lease", "push-branch.sh", "push_branch.sh"),
    ("gh pr merge 42", "watch-pr.sh", "monitor_pr.sh"),
    ("gh pr ready", "promote-review.sh", "promote_review.sh"),
    ("gh issue create --title x", "create-issue.sh", "create_issue.sh"),
]


def _scripts(root: Path, *names: str) -> None:
    (root / ".agents" / "scripts").mkdir(parents=True, exist_ok=True)
    for name in names:
        (root / ".agents" / "scripts" / name).write_text("#!/bin/sh\n")


def _guard_with(root: Path, cmd: str, *names: str) -> dict | None:
    hook = _project_with_hook(root)
    _scripts(root, *names)
    return _run_guard_hook(hook, {"tool_input": {"command": cmd}}, cwd=root)


@pytest.mark.parametrize(("cmd", "new", "old"), _SPELLED)
def test_the_guard_names_the_script_that_is_there(tmp_path: Path, cmd: str, new: str, old: str):
    out = _guard_with(tmp_path, cmd, old)
    assert _denied(out)
    assert old in _deny_reason(out)
    assert new not in _deny_reason(out)


@pytest.mark.parametrize(("cmd", "new", "old"), _SPELLED)
def test_a_missing_script_drops_the_hint_and_keeps_the_rule(
    tmp_path: Path, cmd: str, new: str, old: str
):
    out = _guard_with(tmp_path, cmd, "start_issue.sh")
    assert _denied(out)
    assert ".agents/scripts" not in _deny_reason(out)


def test_the_guard_knows_every_renamed_wrapper():
    dag = _load_module(TEMPLATE_HOOK)
    old = {new: before for before, new in renames._SCRIPTS}
    assert {new: dag._old_name(new) for new in dag._WRAPPERS} == {n: old[n] for n in dag._WRAPPERS}
    named = {n for *_, m in dag.COMMAND_RULES for n in re.findall(r"scripts/([\w-]+\.sh)", m)}
    assert named <= set(dag._WRAPPERS)


def _edit_on_main(root: Path, *names: str) -> str:
    subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
    _scripts(root, *names)
    env = ["-c", "user.email=t@t", "-c", "user.name=t"]
    subprocess.run(["git", "-C", str(root), *env, "add", "."], check=True)
    subprocess.run(["git", "-C", str(root), *env, "commit", "-qm", "i"], check=True)
    out = subprocess.run(
        ["python3", str(FALLBACK_HOOKS / "admission_issue_edit.py")],
        input=json.dumps({"tool_input": {"file_path": str(root / "x.py")}}),
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return json.loads(out)["hookSpecificOutput"]["permissionDecisionReason"] if out else ""


def test_the_edit_guard_holds_in_an_older_project(tmp_path: Path):
    reason = _edit_on_main(tmp_path, "create_issue.sh", "start_issue.sh")
    assert ".agents/scripts/create_issue.sh" in reason
    assert ".agents/scripts/start_issue.sh" in reason


def test_the_edit_guard_holds_without_the_issue_script(tmp_path: Path):
    reason = _edit_on_main(tmp_path, "push_branch.sh")
    assert "default branch" in reason
    assert ".agents/scripts" not in reason


def test_the_reminder_names_the_scripts_that_are_there(tmp_path: Path):
    _scripts(tmp_path, "push_branch.sh", "monitor_pr.sh", "create-issue.sh")
    (tmp_path / "tmp").mkdir()
    out = subprocess.run(
        ["bash", str(PLUGIN_HOOKS / "workflow-state-reminder.sh")],  # its siblings sit here
        input=json.dumps({"prompt": "push it"}),
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, "CLAUDE_PROJECT_DIR": str(tmp_path), "TMPDIR": str(tmp_path / "tmp")},
    ).stdout
    text = json.loads(out)["hookSpecificOutput"]["additionalContext"]
    assert "push_branch.sh" in text and "monitor_pr.sh" in text
    assert "push-branch.sh" not in text and "watch-pr.sh" not in text
    assert "create-issue.sh" in text
