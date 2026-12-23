"""PI-200: the root validate-pr workflow must verify the PR title's scope key
number is among the Closes numbers — a `type(PI-N): ...` PR must `Closes #N`
(PI-N maps to issue #N), so it can't auto-close an unrelated issue.

The check runs as written: the step's `run:` block is read out of the workflow
and executed with sample inputs.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from tests.workflow import job, load_workflow, run_commands

_REPO_ROOT = Path(__file__).resolve().parents[3]


def _run(title: str, body: str, branch: str = "") -> subprocess.CompletedProcess:
    workflow = load_workflow(_REPO_ROOT, "validate-pr.yml")
    (script,) = run_commands(job(workflow, "closes-keyword"))
    env = {**os.environ, "PR_TITLE": title, "PR_BODY": body, "PR_BRANCH": branch}
    # `bash -e` is what Actions runs a step with when it names no shell.
    return subprocess.run(["bash", "-e", "-c", script], env=env, capture_output=True, text=True)


def test_branch_and_title_key_must_agree():
    # Copilot scenario: issue-linked branch PI-99, title scope PI-1, Closes #1.
    # The title<->Closes check alone passes, but the wrong issue would close.
    r = _run("fix(PI-1): bug", "Closes #1", branch="fix/PI-99-bug")
    assert r.returncode == 1 and "reference different issues" in r.stdout


def test_matching_branch_and_title_key_passes():
    r = _run("fix(PI-99): bug", "Closes #99", branch="fix/PI-99-bug")
    assert r.returncode == 0 and "matches the title scope key" in r.stdout


def test_scopeless_title_on_an_issue_branch_fails():
    r = _run("fix: typo", "", branch="fix/PI-99-bug")
    assert r.returncode == 1 and "is issue-linked" in r.stdout


def test_issue_pr_without_closes_fails():
    r = _run("fix(PI-99): bug", "no keyword here")
    assert r.returncode == 1 and "must include 'Closes #<number>'" in r.stdout


def test_matching_key_and_closes_passes():
    r = _run("fix(PI-99): bug", "Closes #99")
    assert r.returncode == 0 and "matches the title scope key" in r.stdout


def test_mismatched_key_and_closes_fails():
    r = _run("fix(PI-99): bug", "Closes #1")
    assert r.returncode == 1 and "is not among the Closes numbers" in r.stdout


def test_scopeless_title_is_not_checked():
    r = _run("fix: typo", "")
    assert r.returncode == 0 and "skipping Closes keyword check" in r.stdout


def test_multiple_closes_with_key_among_them_passes():
    r = _run("fix(PI-99): bug", "Closes #1\nCloses #99")
    assert r.returncode == 0 and "matches the title scope key" in r.stdout
