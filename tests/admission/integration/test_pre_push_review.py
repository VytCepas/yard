"""PI-1023: a plain `git push` in a scaffolded project asks for the review its config requires.

Real pushes to a local bare remote, through the rendered hook, with a stand-in
`gate-review` that knows the commits listed in a file. The hook asks only when that
tool is on PATH and the pushed commit's own .agents/ship.config says
`agent-review required`; every other push goes through as before.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from project_init.scaffold import _render
from tests.helpers import make_variables

_HOOK = Path(__file__).resolve().parents[3] / "templates/base/dot_github/hooks/pre-push.tmpl"
_OPTED_IN = "repo owner/name\nagent-review required  # every head\n"
_FIX = "gate-review record 0 '<summary>' --evidence <file>"
BRANCH = "feat/PI-1-x"


class _Project:
    """A clone whose main is on the remote, with a changed feature branch checked out."""

    def __init__(self, tmp: Path) -> None:
        self.tmp, self.work, self.bin = tmp, tmp / "work", tmp / "bin"
        self.records, self.calls = tmp / "records", tmp / "calls"
        self.bin.mkdir()
        self.records.touch()
        self.git("init", "-q", "--bare", "-b", "main", str(tmp / "remote.git"), cwd=tmp)
        self.git("init", "-q", "-b", "main", str(self.work), cwd=tmp)
        self.git("config", "user.name", "t")
        self.git("config", "user.email", "t@example.com")
        self.git("remote", "add", "origin", str(tmp / "remote.git"))
        self.install()
        self.tool("just", "exit 1")  # no lint recipe: only the review is under test
        # Swallows its stdin, as a tool may: the hook's ref lines must survive it.
        self.gate_review(
            f'grep -qx "$2" "{self.records}" && {{ echo "reviewed at $2"; exit 0; }}\n'
            'echo "FAIL: no review covers $2" >&2; exit 1'
        )
        self.commit({"app.py": "a = 1\n", ".agents/ship.config": _OPTED_IN})
        self.git("push", "-q", "--no-verify", "origin", "main")
        self.git("switch", "-q", "-c", BRANCH)

    def git(self, *args: str, cwd: Path | None = None) -> str:
        return subprocess.run(
            ["git", *args], cwd=cwd or self.work, capture_output=True, text=True, check=True
        ).stdout.strip()

    def install(self, **variables: str) -> None:
        hook = self.work / ".git" / "hooks" / "pre-push"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text(_render(_HOOK.read_text(), make_variables(**variables)))
        hook.chmod(0o755)

    def tool(self, name: str, body: str) -> None:
        path = self.bin / name
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)

    def gate_review(self, check: str) -> None:
        self.tool(
            "gate-review",
            f'cat > /dev/null\n[ "$1" != route ] || {{ echo "{_FIX}"; exit 0; }}\n'
            f'echo "$*" >> "{self.calls}"\n{check}',
        )

    def commit(self, files: dict[str, str]) -> str:
        for name, text in files.items():
            path = self.work / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "feat: change")
        return self.git("rev-parse", "HEAD")

    def review(self, sha: str) -> None:
        with self.records.open("a") as records:
            records.write(f"{sha}\n")

    def push(self, *args: str) -> subprocess.CompletedProcess[str]:
        # A PATH without the machine's own gate-review and gate-push.
        env = {**os.environ, "PATH": f"{self.bin}{os.pathsep}/usr/bin{os.pathsep}/bin"}
        return subprocess.run(
            ["git", "push", "-q", "origin", *args],
            cwd=self.work,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    def on_remote(self, ref: str = f"refs/heads/{BRANCH}") -> str:
        return self.git("ls-remote", "origin", ref).split("\t")[0]

    def asked(self) -> list[str]:
        return self.calls.read_text().splitlines() if self.calls.exists() else []


@pytest.fixture
def project(tmp_path: Path) -> _Project:
    return _Project(tmp_path)


@pytest.mark.parametrize("tier", ["github", "none"])
def test_an_unreviewed_push_is_refused_with_the_command_that_fixes_it(
    project: _Project, tier: str
) -> None:
    project.install(lifecycle_tier=tier)
    sha = project.commit({"app.py": "a = 2\n"})
    result = project.push(BRANCH)
    said = result.stdout + result.stderr
    assert result.returncode == 1, said
    assert not project.on_remote()
    assert _FIX in said
    assert BRANCH in said
    assert "--no-verify" not in said, "a missing review is fixed by a review, not a bypass"
    assert project.asked() == [f"check {sha}"]


def test_a_reviewed_push_goes_through(project: _Project) -> None:
    sha = project.commit({"app.py": "a = 2\n"})
    project.review(sha)
    result = project.push(BRANCH)
    assert result.returncode == 0, result.stdout + result.stderr
    assert project.on_remote() == sha


@pytest.mark.parametrize("case", ["no-gate-review", "not-opted-in", "commented-out", "docs-only"])
def test_a_push_that_owes_no_review_is_never_asked_for_one(project: _Project, case: str) -> None:
    if case == "docs-only":
        sha = project.commit({"docs/guides/a.md": "text\n", "README.md": "text\n"})
    else:
        sha = project.commit({"app.py": "a = 2\n"})
    if case == "no-gate-review":
        (project.bin / "gate-review").unlink()
    elif case == "not-opted-in":
        project.git("rm", "-q", ".agents/ship.config")
        sha = project.commit({})
    elif case == "commented-out":
        sha = project.commit({".agents/ship.config": "# agent-review required\nmethod squash\n"})
    result = project.push(BRANCH)
    assert result.returncode == 0, result.stdout + result.stderr
    assert project.on_remote() == sha
    assert project.asked() == []


def test_a_tag_and_a_branch_deletion_are_never_asked_for_a_review(project: _Project) -> None:
    project.commit({"app.py": "a = 2\n"})
    project.git("tag", "v1")
    project.git("push", "-q", "--no-verify", "origin", BRANCH)
    for args, ref, there in (
        (("v1",), "refs/tags/v1", True),
        (("--delete", BRANCH), f"refs/heads/{BRANCH}", False),
    ):
        result = project.push(*args)
        assert result.returncode == 0, result.stdout + result.stderr
        assert bool(project.on_remote(ref)) is there
    assert project.asked() == []


@pytest.mark.parametrize("change", ["with-code", "agent-rules", "code-renamed", "own-tiers"])
def test_a_change_that_is_not_only_docs_is_asked(project: _Project, change: str) -> None:
    """A project with its own review tiers leaves the docs question to gate-review."""
    if change == "code-renamed":
        (project.work / "docs").mkdir()
        project.git("mv", "app.py", "docs/app.md")
    if change == "own-tiers":
        project.git("switch", "-q", "main")
        project.commit({".agents/review-tiers.tsv": "docs/agent/**\tproduct\n"})
        project.git("push", "-q", "--no-verify", "origin", "main")
        project.git("switch", "-q", "-C", BRANCH)
    extra = {"with-code": {"app.py": "a = 2\n"}, "agent-rules": {"AGENTS.md": "rule\n"}}
    sha = project.commit({"docs/a.md": "text\n", **extra.get(change, {})})
    assert project.push(BRANCH).returncode == 1
    assert project.asked() == [f"check {sha}"]


def test_docs_are_not_waved_through_when_the_default_branch_is_unknown(project: _Project) -> None:
    sha = project.commit({"docs/a.md": "text\n"})
    project.git("update-ref", "-d", "refs/remotes/origin/main")
    assert project.push(BRANCH).returncode == 1
    assert project.asked() == [f"check {sha}"]


@pytest.mark.parametrize("opted_in", ["commit", "worktree"])
def test_the_pushed_commit_decides_not_the_working_tree(project: _Project, opted_in: str) -> None:
    config = project.work / ".agents" / "ship.config"
    if opted_in == "commit":
        project.commit({"app.py": "a = 2\n"})
        config.unlink()
    else:
        project.commit({"app.py": "a = 2\n", ".agents/ship.config": "method squash\n"})
        config.write_text(_OPTED_IN)
    assert project.push(BRANCH).returncode == (1 if opted_in == "commit" else 0)


@pytest.mark.parametrize("reviewed", ["first", "second", "both"])
def test_every_branch_of_one_push_needs_its_review(project: _Project, reviewed: str) -> None:
    first = project.commit({"app.py": "a = 2\n"})
    project.git("switch", "-q", "-c", "feat/PI-2-y")
    second = project.commit({"app.py": "a = 3\n"})
    for sha, name in ((first, "first"), (second, "second")):
        if reviewed in (name, "both"):
            project.review(sha)
    result = project.push(BRANCH, "feat/PI-2-y")
    pushed = [bool(project.on_remote(f"refs/heads/{b}")) for b in (BRANCH, "feat/PI-2-y")]
    if reviewed == "both":
        assert result.returncode == 0, result.stdout + result.stderr
        assert pushed == [True, True]
        assert sorted(project.asked()) == sorted([f"check {first}", f"check {second}"])
    else:
        assert result.returncode == 1
        assert pushed == [False, False]


@pytest.mark.parametrize("crash", ["exit 2", "exit 127", "kill -9 $$", "exit 0"])
def test_a_crashed_gate_review_is_never_a_review(project: _Project, crash: str) -> None:
    """`exit 0` with nothing printed is no answer either: a covered commit is always named."""
    project.commit({"app.py": "a = 2\n"})
    project.gate_review(crash)
    result = project.push(BRANCH)
    said = result.stdout + result.stderr
    assert result.returncode == 1, said
    assert not project.on_remote()
    assert "gate-review gave no answer" in said
    assert "--no-verify" in said, "a broken tool must leave a way out"
