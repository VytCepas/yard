"""One git path per step (#1172): Harbor's commands where they are installed, plain git and gh where not."""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPTS = REPO_ROOT / "templates" / "lifecycle" / "dot_agents" / "scripts"
DAG = REPO_ROOT / "templates" / "lifecycle" / "dot_agents" / "hooks" / "dag_workflow.py"
BRANCH = "feat/PI-9-x"


def _sh(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/usr/bin/env bash\n" + body)
    path.chmod(0o755)


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


class _Repo:
    """A clone on a feature branch whose pre-push hook counts its runs."""

    def __init__(self, tmp: Path) -> None:
        self.tmp, self.bin, self.work = tmp, tmp / "bin", tmp / "work"
        self.bin.mkdir()
        _git(tmp, "init", "-q", "--bare", "-b", "main", "origin.git")
        _git(tmp, "clone", "-q", str(tmp / "origin.git"), "work")
        for key, val in (("user.email", "t@t"), ("user.name", "t")):
            _git(self.work, "config", key, val)
        _git(self.work, "checkout", "-q", "-b", "main")
        self.commit("base.txt")
        _git(self.work, "push", "-q", "origin", "main")
        _git(self.work, "checkout", "-q", "-b", BRANCH)

    def commit(self, name: str) -> None:
        (self.work / name).write_text(name)
        _git(self.work, "add", name)
        _git(self.work, "commit", "-q", "-m", f"feat: {name}")

    def hook(self, tail: str, *, wired: bool = True) -> None:
        mark = "# gate-push check\n" if wired else ""
        _sh(
            self.work / ".git/hooks/pre-push", f"{mark}echo run >> '{self.tmp}/hook-runs'\n{tail}\n"
        )

    def gate_push(self, code: int = 0) -> None:
        _sh(self.bin / "gate-push", f"echo \"$@\" >> '{self.tmp}/gate-calls'\nexit {code}\n")

    def lines(self, name: str) -> list[str]:
        path = self.tmp / name
        return path.read_text().splitlines() if path.exists() else []

    def push(self, *args: str) -> subprocess.CompletedProcess[str]:
        # A PATH without the box's own gate-push: only the stub, git and the interpreter.
        env = {**os.environ, "PATH": f"{self.bin}:/usr/bin:/bin"}
        return subprocess.run(
            [sys.executable, str(DAG), "push", *args],
            cwd=self.work,
            env=env,
            capture_output=True,
            text=True,
        )

    def on_remote(self) -> bool:
        return bool(_git(self.work, "ls-remote", "origin", f"refs/heads/{BRANCH}"))


@pytest.fixture
def repo(tmp_path: Path) -> _Repo:
    return _Repo(tmp_path)


class TestPush:
    def test_gate_push_owns_a_changed_branch(self, repo: _Repo):
        repo.hook("exit 0")
        repo.gate_push()
        repo.commit("a.txt")
        out = repo.push()
        assert out.returncode == 0, out.stderr
        assert repo.lines("gate-calls") == ["-u origin"]
        assert not repo.on_remote(), "git push ran beside gate-push"

    def test_a_gate_push_refusal_is_final(self, repo: _Repo):
        repo.hook("exit 0")
        repo.gate_push(1)
        repo.commit("a.txt")
        assert repo.push().returncode == 1
        assert len(repo.lines("gate-calls")) == 1
        assert not repo.on_remote(), "a refused push went round the gate"

    def test_a_branch_with_no_change_yet_is_pushed_plainly(self, repo: _Repo):
        """start-issue.sh pushes an empty seed commit: there is nothing to review."""
        repo.hook("exit 0")
        repo.gate_push(1)
        _git(repo.work, "commit", "-q", "--allow-empty", "-m", "chore: seed")
        assert repo.push(BRANCH).returncode == 0
        assert repo.lines("gate-calls") == []
        assert repo.on_remote()

    @pytest.mark.parametrize("case", ["no-gate-push", "hook-not-wired", "force"])
    def test_plain_git_where_gate_push_cannot_own_it(self, repo: _Repo, case: str):
        repo.hook("exit 0", wired=case != "hook-not-wired")
        if case != "no-gate-push":
            repo.gate_push(1)
        repo.commit("a.txt")
        out = repo.push(*(["--force-with-lease"] if case == "force" else []))
        assert out.returncode == 0, out.stderr
        assert repo.lines("gate-calls") == []
        assert repo.on_remote()

    @pytest.mark.parametrize("words", ["", "; echo 'Connection refused: error: 500' >&2"])
    def test_a_hook_refusal_runs_the_hook_once(self, repo: _Repo, words: str):
        """Network words in the hook's own output are not git's transport failure."""
        repo.hook(f"echo 'lint failed' >&2{words}; exit 1")
        repo.commit("a.txt")
        out = repo.push()
        assert out.returncode == 1
        assert repo.lines("hook-runs") == ["run"]
        assert "lint failed" in out.stderr, "the refusal's own words were lost"

    def test_a_transport_failure_is_still_retried(self, repo: _Repo):
        repo.commit("a.txt")
        real = subprocess.run(
            ["/bin/sh", "-c", "command -v git"], capture_output=True, text=True
        ).stdout.strip()
        _sh(
            repo.bin / "git",
            f"""if [ "$1" = push ]; then
  echo run >> '{repo.tmp}/pushes'
  if [ "$(wc -l < '{repo.tmp}/pushes')" -lt 2 ]; then
    echo 'error: RPC failed; HTTP 502 curl 22' >&2
    echo 'fatal: the remote end hung up unexpectedly' >&2
    exit 1
  fi
fi
exec {real} "$@"
""",
        )
        assert repo.push().returncode == 0
        assert len(repo.lines("pushes")) == 2
        assert repo.on_remote()


@pytest.mark.parametrize(
    ("words", "again"),
    [
        ("error: RPC failed; HTTP 502 curl 22 The requested URL returned error: 502", True),
        ("fatal: unable to access 'https://x/': Could not resolve host: x", True),
        ("Connection reset by 140.82.121.3 port 22", True),
        ("fatal: unable to access 'https://x/': SSL certificate problem: expired", False),
        ("fatal: unable to access 'https://x/': The requested URL returned error: 403", False),
        (" ! [rejected]        feat/x -> feat/x (non-fast-forward)", False),
        ("3 tests failed: Connection refused, HTTP 500", False),
    ],
)
def test_only_a_transport_failure_is_tried_again(words: str, again: bool):
    spec = importlib.util.spec_from_file_location("dag_workflow", DAG)
    assert spec and spec.loader
    dag = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(dag)
    tail = f"{words}\nerror: failed to push some refs to 'x'\n"
    assert bool(dag._TRANSIENT_PUSH_RE.search(tail)) == again


GH = r"""
echo "$@" >> "$CALLS"
case "$*" in
"pr checks"*) echo '[{"name":"ci","state":"SUCCESS","bucket":"pass"}'"$EXTRA_CHECK"']' ;;
"repo view"*nameWithOwner*) echo o/r ;;
*headRefName,isCrossRepository*) echo ;;
*reviewDecision*) echo "$DECISION" ;;
*mergeStateStatus*) echo CLEAN ;;
*"--json state "*) echo OPEN ;;
*"--json url"*) echo https://github.com/o/r/pull/7 ;;
"api graphql"*) echo "$THREADS"; case "$THREADS" in *errors*) exit 1 ;; esac ;;
esac
exit 0
"""

# On a GraphQL error gh skips --jq, prints the error body on stdout and exits 1.
UNREAD = {"THREADS": '{"data":null,"errors":[{"message":"boom"}]}'}
REVIEWED = ',{"name":"agent-review","state":"SUCCESS","bucket":"pass"}'


class TestWatchMerge:
    @staticmethod
    def _watch(
        tmp: Path,
        *args: str,
        harbor: bool = True,
        config: str | None = "method squash\n",
        github: dict[str, str] | None = None,
    ) -> tuple[subprocess.CompletedProcess[str], str]:
        work = tmp / "work"
        agents = work / ".agents"
        (agents / "scripts").mkdir(parents=True)
        (agents / "hooks").mkdir()
        _git(work, "init", "-q", "-b", "main")
        (agents / "scripts/watch-pr.sh").write_text((SCRIPTS / "watch-pr.sh").read_text())
        base = REPO_ROOT / "templates/base/dot_agents"
        (agents / "scripts/gh-host.sh").write_text((base / "scripts/gh-host.sh").read_text())
        _sh(agents / "hooks/python-resolve.sh", f'exec {sys.executable} "$@"\n')
        (agents / "config.yaml").write_text("enforcement: advisory\nis_enforcement_lowered: true\n")
        if config is not None:
            (agents / "ship.config").write_text(config)
        cfg = tmp / "claude"
        (cfg / "bin").mkdir(parents=True)
        if harbor:
            _sh(cfg / "bin/gate-merge.sh", "exit 9\n")
        _sh(tmp / "bin/gh", GH)
        _sh(tmp / "bin/sleep", "exit 0\n")
        calls = tmp / "calls"
        env = {
            **os.environ,
            "PATH": f"{tmp / 'bin'}:/usr/bin:/bin",
            "CLAUDE_CONFIG_DIR": str(cfg),
            "CALLS": str(calls),
            "PI_MERGE_RETRY_DELAYS": "0",
            **{"EXTRA_CHECK": REVIEWED, "DECISION": "", "THREADS": "0", **(github or {})},
        }
        proc = subprocess.run(
            ["bash", str(agents / "scripts/watch-pr.sh"), "7", *args],
            cwd=work,
            env=env,
            capture_output=True,
            text=True,
        )
        return proc, calls.read_text() if calls.exists() else ""

    @pytest.mark.parametrize("flags", [["--merge"], ["--merge", "--no-review"]])
    def test_the_gate_gets_the_merge_as_one_command(self, tmp_path: Path, flags: list[str]):
        out, calls = self._watch(tmp_path, *flags)
        gate = (tmp_path / "claude/bin/gate-merge.sh").resolve()
        assert out.returncode == 3, out.stdout + out.stderr
        assert f"\n  {gate} o/r 7\n" in out.stdout
        assert "pr merge" not in calls

    def test_the_agent_review_is_the_review_on_harbor(self, tmp_path: Path):
        out, _ = self._watch(tmp_path, "--merge")
        assert "Waiting for a review" not in out.stdout

    def test_no_agent_review_still_waits_for_one(self, tmp_path: Path):
        out, calls = self._watch(tmp_path, "--merge", github={"EXTRA_CHECK": ""})
        assert out.returncode == 2, out.stdout + out.stderr
        assert "Waiting for a review" in out.stdout
        assert "pr merge" not in calls

    @pytest.mark.parametrize("kw", [{"DECISION": "CHANGES_REQUESTED"}, {"THREADS": "2"}, UNREAD])
    def test_open_feedback_is_answered_before_the_handover(self, tmp_path: Path, kw: dict):
        out, _ = self._watch(tmp_path, "--merge", github=kw)
        assert out.returncode == 2, out.stdout + out.stderr
        assert ("open review feedback" in out.stdout) == (kw != UNREAD)
        assert ("could not read the review threads" in out.stderr) == (kw == UNREAD)
        assert "gate-merge.sh" not in out.stdout

    def test_unread_threads_stop_a_direct_merge_too(self, tmp_path: Path):
        out, calls = self._watch(
            tmp_path, "--merge", "--review-cycle", "2", harbor=False, github=UNREAD
        )
        assert out.returncode == 2, out.stdout + out.stderr
        assert "pr merge" not in calls

    @pytest.mark.parametrize(("harbor", "merged"), [(True, False), (False, True)])
    def test_no_admin_merge_round_the_gate(self, tmp_path: Path, harbor: bool, merged: bool):
        """Lowered enforcement still admin-merges, but only where no gate owns the merge."""
        github = {"EXTRA_CHECK": "", "DECISION": "REVIEW_REQUIRED"}
        out, calls = self._watch(
            tmp_path, "--merge", "--review-cycle", "2", harbor=harbor, github=github
        )
        assert out.returncode == (0 if merged else 1), out.stdout + out.stderr
        assert ("pr merge 7 --squash --delete-branch --admin" in calls) == merged

    @pytest.mark.parametrize("kw", [{"harbor": False}, {"config": None}])
    def test_without_harbor_or_an_opt_in_it_merges_itself(self, tmp_path: Path, kw: dict):
        out, calls = self._watch(tmp_path, "--merge", "--no-review", **kw)
        assert out.returncode == 0, out.stdout + out.stderr
        assert "pr merge 7 --squash --delete-branch" in calls

    @pytest.mark.parametrize(
        ("declared", "flag"),
        [("merge-commit", "--merge"), ("merge", "--merge"), ("rebase", "--rebase")],
    )
    def test_a_direct_merge_uses_the_declared_method(
        self, tmp_path: Path, declared: str, flag: str
    ):
        out, calls = self._watch(
            tmp_path, "--merge", "--no-review", harbor=False, config=f"method {declared}\n"
        )
        assert out.returncode == 0, out.stdout + out.stderr
        assert f"pr merge 7 {flag} --delete-branch" in calls

    def test_an_unknown_method_is_refused(self, tmp_path: Path):
        out, calls = self._watch(
            tmp_path, "--merge", "--no-review", harbor=False, config="method fast\n"
        )
        assert out.returncode == 2
        assert "pr merge" not in calls
        assert "fast" in out.stderr


def test_temp_files_honour_tmpdir():
    """A bare mktemp ignores TMPDIR on macOS, so a sandboxed session could not run the script."""
    shipped = [
        *SCRIPTS.glob("*.sh"),
        REPO_ROOT / "templates/base/dot_agents/scripts/setup-environment-protection.sh.tmpl",
        REPO_ROOT / "templates/base/dot_github/hooks/pre-commit",
        REPO_ROOT / "templates/base/justfile.tmpl",
    ]
    bare = [
        f"{path.name}:{num}"
        for path in shipped
        for num, line in enumerate(path.read_text().splitlines(), 1)
        if "$(mktemp)" in line or "$(mktemp -d)" in line
    ]
    assert bare == []
