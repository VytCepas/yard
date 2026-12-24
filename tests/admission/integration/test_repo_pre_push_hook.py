"""PI-1065: the repo's own pre-push hook must not hand its git environment to the suite.

git exports GIT_DIR into a hook pushed from a linked worktree (and a ``git -c``
push exports GIT_CONFIG_PARAMETERS too), so an unguarded ``just fast-ci`` (now ``just lint``) pointed
every test's ``git -C <tmp>`` back at the developer's clone: synthetic commits on
the pushed branch, ``user.name=t`` in the shared config, a stray worktree. These
tests fire the real ``.githooks/pre-push`` from a scratch clone behind a stub
``just`` whose recipe does what those tests did, and check the clone is intact.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

_HOOKS = Path(__file__).resolve().parents[3] / ".githooks"
_BASH = shutil.which("bash")
# Every repo-local variable this git names (the pin in test_git_hook_env_scrub.py).
_SCRUBBED = set(
    subprocess.run(
        ["git", "rev-parse", "--local-env-vars"], capture_output=True, text=True, check=True
    ).stdout.split()
) | {"GIT_QUARANTINE_PATH"}


def _git(*args: str, cwd: Path, env: dict[str, str] | None = None) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, env=env, capture_output=True, text=True, check=True
    ).stdout


def _fake_just(bin_dir: Path, sandbox: Path, ran: Path, seen: Path) -> None:
    """A `just` whose recipe writes to a scratch repo the way #1047's tests did."""
    bin_dir.mkdir(parents=True)
    stub = bin_dir / "just"
    stub.write_text(
        "#!/usr/bin/env bash\n"
        'if [ "$1" = "--show" ]; then exit 0; fi\n'
        f'env > "{seen}"\n'
        f'git init -q "{sandbox}"\n'
        f'git -C "{sandbox}" config user.name t\n'
        f'git -C "{sandbox}" config user.email t@example.com\n'
        f'git -C "{sandbox}" commit -q --allow-empty -m init\n'
        f'git -C "{sandbox}" worktree add -q "{sandbox}-wt" 2>/dev/null\n'
        f': > "{ran}"\n'
        "exit 0\n"
    )
    stub.chmod(0o755)
    # The machine's own gate-push must not answer for the test.
    _fake_gate_push(bin_dir, seen.with_name("gate-push-saw"), answer=1)


def _fake_gate_push(bin_dir: Path, saw: Path, answer: int) -> None:
    stub = bin_dir / "gate-push"
    stub.write_text(f'#!/bin/sh\n{{ echo "$*"; cat; }} > "{saw}"\nexit {answer}\n')
    stub.chmod(0o755)


def _snapshot(clone: Path) -> tuple[str, str, str]:
    """Local refs, local config and worktree list: what the incident rewrote."""
    return (
        _git("for-each-ref", "--format=%(refname) %(objectname)", "refs/heads", cwd=clone),
        _git("config", "--local", "--list", cwd=clone),
        _git("worktree", "list", "--porcelain", cwd=clone),
    )


@pytest.fixture
def clone(tmp_path: Path) -> Path:
    """A scratch clone with a pushable branch checked out in a linked worktree."""
    remote, clone = tmp_path / "remote.git", tmp_path / "clone"
    _git("init", "-q", "--bare", str(remote), cwd=tmp_path)
    _git("init", "-q", "-b", "main", str(clone), cwd=tmp_path)
    _git(
        "-c",
        "user.name=x",
        "-c",
        "user.email=x@x",
        "commit",
        "-q",
        "--allow-empty",
        "-m",
        "base",
        cwd=clone,
    )
    _git("remote", "add", "origin", str(remote), cwd=clone)
    _git("worktree", "add", "-q", "-b", "fix/PI-1-x", str(tmp_path / "wt"), cwd=clone)
    return clone


@pytest.mark.parametrize("wiring", ["config", "dash-c", "exported"])
def test_pre_push_gate_cannot_reach_the_pushing_clone(
    clone: Path, tmp_path: Path, wiring: str
) -> None:
    """config: core.hooksPath set in the clone (the incident). dash-c: `git -c
    core.hooksPath=… push`, which also exports GIT_CONFIG_PARAMETERS. exported:
    the hook run directly under GIT_DIR/GIT_WORK_TREE/GIT_INDEX_FILE, as older
    gits hand a linked worktree's hook."""
    worktree = tmp_path / "wt"
    ran, seen, sandbox = tmp_path / "ran", tmp_path / "seen", tmp_path / "sandbox"
    _fake_just(tmp_path / "bin", sandbox, ran, seen)
    # An exported GIT_CONFIG makes `git config` write to that file, whatever -C says.
    outside = tmp_path / "outside.cfg"
    outside.write_text("")
    env = {
        **os.environ,
        "PATH": f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}",
        "GIT_CONFIG": str(outside),
    }
    before = _snapshot(clone)

    if wiring == "exported":
        gitdir = clone / ".git" / "worktrees" / "wt"
        env |= {
            "GIT_DIR": str(gitdir),
            "GIT_WORK_TREE": str(worktree),
            "GIT_INDEX_FILE": str(gitdir / "index"),
        }
        cmd = [_BASH, str(_HOOKS / "pre-push"), "origin", "unused"]
    elif wiring == "dash-c":
        cmd = ["git", "-c", f"core.hooksPath={_HOOKS}", "push", "-q", "origin", "fix/PI-1-x"]
    else:
        _git("config", "core.hooksPath", str(_HOOKS), cwd=clone)
        before = _snapshot(clone)
        cmd = ["git", "push", "-q", "origin", "fix/PI-1-x"]
    result = subprocess.run(
        cmd, cwd=worktree, env=env, input="", capture_output=True, text=True, check=False
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert ran.exists(), f"the gate never ran, so nothing was tested:\n{result.stderr}"
    assert _snapshot(clone) == before
    assert outside.read_text() == ""
    leaked = [
        line.split("=", 1)[0]
        for line in seen.read_text().splitlines()
        if line.split("=", 1)[0] in _SCRUBBED
    ]
    assert leaked == []


@pytest.mark.parametrize("answer", [0, 1])
def test_a_pass_gate_push_recorded_skips_lint_and_no_pass_runs_it(
    clone: Path, tmp_path: Path, answer: int
) -> None:
    """PI-1023: the hook never called gate-push, which then refuses to push at all."""
    ran, saw = tmp_path / "ran", tmp_path / "gate-push-saw"
    _fake_just(tmp_path / "bin", tmp_path / "sandbox", ran, tmp_path / "seen")
    _fake_gate_push(tmp_path / "bin", saw, answer)
    _git("config", "core.hooksPath", str(_HOOKS), cwd=clone)
    env = {**os.environ, "PATH": f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}"}
    _git("push", "-q", "origin", "fix/PI-1-x", cwd=tmp_path / "wt", env=env)

    sha = _git("rev-parse", "fix/PI-1-x", cwd=clone).strip()
    ref = "refs/heads/fix/PI-1-x"
    remote = tmp_path / "remote.git"
    assert saw.read_text() == f"check origin {remote}\n{ref} {sha} {ref} {'0' * 40}\n"
    assert ran.exists() is (answer == 1)
    # What gate-push binds a pass to beside the hook's own text.
    assert "# gate-push: cmd just --show lint\n" in (_HOOKS / "pre-push").read_text()
