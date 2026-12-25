"""A merge gate the project declares, or one on PATH, gets the merge (yard#1203)."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.ci.integration.test_one_git_path import TestWatchMerge, _sh

_watch = TestWatchMerge._watch


@pytest.mark.parametrize("flags", [["--merge"], ["--merge", "--no-review"]])
def test_a_declared_gate_needs_no_harbor(tmp_path: Path, flags: list[str]):
    out, calls = _watch(
        tmp_path, *flags, harbor=False, config="method squash\nmerge-gate our-gate --strict # us\n"
    )
    assert out.returncode == 3, out.stdout + out.stderr
    assert "\n  our-gate --strict o/r 7\n" in out.stdout
    assert "pr merge" not in calls


def test_a_gate_row_with_windows_line_ends_prints_a_clean_command(tmp_path: Path):
    out, _ = _watch(tmp_path, "--merge", harbor=False, config="merge-gate our-gate\r\n")
    assert "\n  our-gate o/r 7\n" in out.stdout


def test_a_declared_gate_wins_over_harbor(tmp_path: Path):
    out, _ = _watch(tmp_path, "--merge", config="merge-gate our-gate\n")
    assert out.returncode == 3, out.stdout + out.stderr
    assert "\n  our-gate o/r 7\n" in out.stdout


def test_a_gate_on_path_is_used_by_a_repo_that_opted_in(tmp_path: Path):
    _sh(tmp_path / "bin/gate-merge.sh", "exit 9\n")
    out, calls = _watch(tmp_path, "--merge", "--no-review", harbor=False)
    assert out.returncode == 3, out.stdout + out.stderr
    assert f"\n  {tmp_path / 'bin/gate-merge.sh'} o/r 7\n" in out.stdout
    assert "pr merge" not in calls


def test_a_gate_on_path_leaves_other_repos_alone(tmp_path: Path):
    """Harbor's gate refuses a repository with no ship.config: handing over would strand the PR."""
    _sh(tmp_path / "bin/gate-merge.sh", "exit 9\n")
    out, calls = _watch(tmp_path, "--merge", "--no-review", harbor=False, config=None)
    assert out.returncode == 0, out.stdout + out.stderr
    assert "pr merge 7" in calls
