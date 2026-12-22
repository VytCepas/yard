"""#1154: the comment and validation checks reach every stack's `just lint`, not Python's only."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from project_init.scaffold import load_preset, scaffold
from tests.helpers import make_variables
from tests.policy.contracts.test_test_contract_checks import _seed_naming

STACKS = ("python", "node", "go", "rust")
SOURCE = {"python": "sample.py", "node": "sample.ts", "go": "sample.go", "rust": "sample.rs"}
MARK = {"python": "#", "node": "//", "go": "//", "rust": "//"}
_GIT_ENV = {
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@t",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@t",
}


def _stubs(root: Path) -> Path:
    """Stack tools that pass, so the run judges only the repo's own checks."""
    stub = root / "stub"
    stub.mkdir()
    for name in ("bunx", "golangci-lint", "cargo"):
        (stub / name).write_text("#!/bin/sh\nexit 0\n")
    (stub / "uv").write_text(
        "#!/usr/bin/env bash\n"
        '[ "$1" = run ] && shift\n'
        'while [ "$1" = --with ]; do shift 2; done\n'
        f'if [ "$1" = python ]; then shift; exec "{sys.executable}" "$@"; fi\n'
        "exit 0\n"
    )
    for path in stub.iterdir():
        path.chmod(0o755)
    return stub


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        env={**os.environ, **_GIT_ENV},
    )


@pytest.fixture(scope="module", params=STACKS)
def project(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory):
    if shutil.which("just") is None:
        pytest.skip("just is not on PATH")
    language = request.param
    root = tmp_path_factory.mktemp(language)
    target = root / "p"
    flags = {"python": "", language: "true"}
    scaffold(target, load_preset("core"), make_variables(language=language, **flags))
    # An existing source file, so its name is baselined (the vendored register lacks go and rs).
    (target / SOURCE[language]).write_text("")
    _seed_naming(target)
    _git(target, "init", "-q", "-b", "main")
    _git(target, "add", "-A")
    _git(target, "commit", "-qm", "init")
    _git(target, "update-ref", "refs/remotes/origin/main", "HEAD")
    return language, target, _stubs(root)


@pytest.fixture
def repo(project):
    language, target, stub = project
    yield language, target, stub
    _git(target, "checkout", "-q", ".")
    _git(target, "clean", "-qfd")


def _lint(target: Path, stub: Path, **extra: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PATH": f"{stub}{os.pathsep}{os.environ['PATH']}", **extra}
    return subprocess.run(
        ["just", "lint"], cwd=target, capture_output=True, text=True, env=env, check=False
    )


def _write(target: Path, rel: str, body: str) -> None:
    path = target / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body)


class TestCommentCheck:
    def test_a_fresh_scaffold_is_clean(self, repo) -> None:
        _, target, stub = repo
        r = _lint(target, stub)
        assert r.returncode == 0, r.stdout + r.stderr

    def test_a_long_added_block_fails_lint(self, repo) -> None:
        language, target, stub = repo
        mark = MARK[language]
        _write(target, SOURCE[language], f"{mark} 1\n{mark} 2\n{mark} 3\n{mark} 4\nx = 1\n")
        r = _lint(target, stub)
        assert r.returncode == 1, r.stdout + r.stderr
        assert f"{SOURCE[language]}:1: 4 added comment lines" in r.stdout

    def test_doc_comments_and_attributes_are_not_comment_blocks(self, repo) -> None:
        language, target, stub = repo
        body = {
            "python": '"""one\ntwo\nthree\nfour\n"""\n',
            "node": "/**\n * one\n * two\n * three\n * four\n */\nexport const x = 1\n",
            "go": "package sample\n\n// F one\n// two\n// three\n// four\nfunc F() {}\n",
            "rust": "/// one\n/// two\n/// three\n/// four\npub fn f() {}\n"
            "#[cfg(test)]\n#[allow(a)]\n#[allow(b)]\n#[allow(c)]\nmod t {}\n",
        }[language]
        _write(target, SOURCE[language], body)
        r = _lint(target, stub)
        assert r.returncode == 0, r.stdout + r.stderr

    def test_scaffold_owned_files_are_not_judged(self, repo) -> None:
        _, target, stub = repo
        _write(target, ".agents/hooks/from_upgrade.sh", "# 1\n# 2\n# 3\n# 4\ntrue\n")
        r = _lint(target, stub)
        assert "added comment lines" not in r.stdout, r.stdout


@pytest.mark.parametrize("language", STACKS)
def test_the_job_that_lints_checks_out_full_history(tmp_path: Path, language: str) -> None:
    """At depth 1 there is no merge-base, so the comment check would judge nothing."""
    target = tmp_path / "p"
    flags = {"python": "", language: "true"}
    scaffold(target, load_preset("core"), make_variables(language=language, **flags))
    jobs = yaml.safe_load((target / ".github" / "workflows" / "ci.yml").read_text())["jobs"]
    linting = [
        job
        for job in jobs.values()
        if any(
            "just lint" in step.get("run", "") or "check-comments.py" in step.get("run", "")
            for step in job.get("steps", [])
        )
    ]
    assert linting
    for job in linting:
        checkout = next(s for s in job["steps"] if "actions/checkout" in s.get("uses", ""))
        assert checkout.get("with", {}).get("fetch-depth") == 0, job["name"]


def test_go_gitignore_keeps_the_vendored_naming_package(tmp_path: Path) -> None:
    target = tmp_path / "p"
    scaffold(target, load_preset("core"), make_variables(language="go", python="", go="true"))
    _git(target, "init", "-q")

    def ignored(rel: str) -> bool:
        proc = subprocess.run(
            ["git", "check-ignore", "-q", "--no-index", rel], cwd=target, check=False
        )
        assert proc.returncode in (0, 1)
        return proc.returncode == 0

    shipped = [p for p in (target / "vendor" / "naming").rglob("*") if p.is_file()]
    assert shipped
    assert [p for p in shipped if ignored(str(p.relative_to(target)))] == []
    assert ignored("vendor/github.com/x/y.go") and ignored("vendor/modules.txt")
    assert ignored("tools/vendor/modules.txt")


class TestValidationCheck:
    TASK = ".agents/tasks/t.md"

    @pytest.mark.parametrize(
        ("body", "finding"),
        [
            ("# T\n", "no ## Validation block"),
            ("# T\n\n## Validation\n\n## Scope\n", "## Validation has no rows"),
        ],
    )
    def test_a_bad_block_is_reported_and_warns(self, repo, body: str, finding: str) -> None:
        _, target, stub = repo
        _write(target, self.TASK, body)
        r = _lint(target, stub)
        assert r.returncode == 0, r.stdout + r.stderr
        assert f"{self.TASK}:" in r.stdout and finding in r.stdout

    def test_lint_never_runs_a_row(self, repo) -> None:
        _, target, stub = repo
        _write(
            target,
            self.TASK,
            "## Validation\n\n| command | expected |\n|---|---|\n| `touch ran` | exit 0 |\n",
        )
        r = _lint(target, stub)
        assert r.returncode == 0, r.stdout + r.stderr
        assert "validation contract" not in r.stderr
        assert not (target / "ran").exists()

    def test_the_off_switch(self, repo) -> None:
        _, target, stub = repo
        _write(target, self.TASK, "# T\n")
        r = _lint(target, stub, PROJECT_INIT_VALIDATION_CHECK="0")
        assert "no ## Validation" not in r.stdout, r.stdout


def test_go_ci_runs_the_checks_its_lint_action_skips(tmp_path: Path) -> None:
    """The go job lints through golangci-lint-action, never `just lint`."""
    target = tmp_path / "p"
    scaffold(target, load_preset("core"), make_variables(language="go", python="", go="true"))
    ci = (target / ".github" / "workflows" / "ci.yml").read_text()
    assert "check-test-contract.py validation --warn" in ci
    assert "check-comments.py" in ci
