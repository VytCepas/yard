"""yard#1079: suites whose fixtures commit leave the worktree they run from as it was.

A copy of this checkout gets a linked worktree, the suites run from it with the
variables git exports into a hook (the route that reached a real index and
reflog, #1065), and its branch, reflog, index, HEAD and parent directory must
not change. Nothing here can touch the real checkout's repository.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[3]
# One node per kind of committing fixture; none of them scaffolds a project.
_SUITES = (
    "tests/deploy/integration/test_install_script.py",
    "tests/admission/contracts/test_lifecycle_script_hardening.py::TestStartIssueWorktreeKey",
    "tests/admission/contracts/test_lifecycle_script_hardening.py::TestStartIssueSeedCommit",
    "tests/admission/contracts/test_lifecycle_script_hardening.py::TestMonitorPrLocalBranchCleanup",
    "tests/deploy/integration/test_upgrade.py::TestDirtyTreeGuard",
)


def _clean_env() -> dict[str, str]:
    """No GIT_* variable: a hook's GIT_DIR would aim every call here at its repository."""
    return {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", "-c", "core.hooksPath=", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
        env=_clean_env(),
    ).stdout


def _linked_worktree(box: Path) -> Path:
    main, tree = box / "main", box / "tree"
    for rel in _git(_ROOT, "ls-files", "-z").split("\0"):
        source = _ROOT / rel
        if rel and (source.is_file() or source.is_symlink()):
            (main / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, main / rel, follow_symlinks=False)
    _git(main, "init", "-q", "-b", "main")
    _git(main, "add", "-A")
    _git(main, "commit", "-q", "-m", "checkout under test")
    _git(main, "worktree", "add", "-q", "-b", "under-test", str(tree))
    return tree


def _snapshot(tree: Path) -> dict[str, object]:
    return {
        "HEAD": _git(tree, "rev-parse", "HEAD"),
        "branch": _git(tree, "rev-parse", "--abbrev-ref", "HEAD"),
        "branches": _git(tree, "for-each-ref", "refs/heads", "refs/tags"),
        "reflog": _git(tree, "reflog", "show", "--all"),
        "index": _git(tree, "ls-files", "--stage"),
        "status": _git(tree, "status", "--porcelain"),
        "parent": sorted(p.name for p in tree.parent.iterdir()),
    }


def test_the_helpers_ignore_hook_variables(tmp_path: Path, monkeypatch) -> None:
    hooked, other = tmp_path / "box" / "hooked", tmp_path / "other"
    for repo in (hooked, other):
        repo.mkdir(parents=True)
    _git(hooked, "init", "-q")
    _git(hooked, "commit", "-q", "--allow-empty", "-m", "hooked")
    before = _snapshot(hooked)
    monkeypatch.setenv("GIT_DIR", str(hooked / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(hooked))
    monkeypatch.setenv("GIT_INDEX_FILE", str(hooked / ".git/index"))
    _git(other, "init", "-q")
    (other / "file").write_text("x\n")
    _git(other, "add", "-A")
    _git(other, "commit", "-q", "-m", "other")
    during = _snapshot(hooked)
    monkeypatch.undo()
    assert during == before
    assert _snapshot(hooked) == before


def test_committing_suites_leave_their_worktree_unchanged(tmp_path: Path) -> None:
    tree = _linked_worktree(tmp_path)
    before = _snapshot(tree)
    git_dir = _git(tree, "rev-parse", "--absolute-git-dir").strip()
    hook_env = {
        "GIT_DIR": git_dir,
        "GIT_WORK_TREE": str(tree),
        "GIT_INDEX_FILE": f"{git_dir}/index",
    }
    inner = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:randomly", "-p", "no:cacheprovider"]
        + list(_SUITES),
        cwd=tree,
        env={**_clean_env(), **hook_env, "PYTHONPATH": str(tree / "src")},
        capture_output=True,
        text=True,
    )
    assert _snapshot(tree) == before, inner.stdout[-3000:]
    assert inner.returncode == 0, inner.stdout[-3000:] + inner.stderr[-2000:]
