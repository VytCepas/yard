"""#1163: import-layer lint template and the short why-comment policy (no forced docstrings)."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

import pytest

from project_init.scaffold import load_preset, scaffold
from tests.helpers import make_variables
from tools.sync_agents_from_templates import strip_conditional_wrapper

REPO = Path(__file__).resolve().parents[3]
SCRIPTS = REPO / "templates" / "base" / "dot_agents" / "scripts"
_OUT = Path(tempfile.mkdtemp(prefix="arch-comments-"))


def _render(name: str) -> Path:
    out = _OUT / name
    text = strip_conditional_wrapper((SCRIPTS / f"{name}.tmpl").read_text())
    out.write_text(text.replace("{{base_branch}}", "main"))
    return out


LAYERS = _render("check-layers.py")
COMMENTS = _render("check-comments.py")


def _run(script: Path, cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(script), *args], capture_output=True, text=True, cwd=cwd, check=False
    )


def _write(root: Path, rel: str, body: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(body)


LAYER_CFG = """
[[layer]]
name = "domain"
paths = ["src/app/domain"]
may_import = []

[[layer]]
name = "api"
paths = ["src/app/api"]
may_import = ["domain"]
"""


class TestLayers:
    def test_no_config_is_off(self, tmp_path: Path) -> None:
        _write(tmp_path, "src/app/domain/a.py", "import app.api.x\n")
        assert _run(LAYERS, tmp_path).returncode == 0

    def test_seeded_cross_layer_import_is_rejected_with_the_fix(self, tmp_path: Path) -> None:
        _write(tmp_path, ".agents/layers.toml", LAYER_CFG)
        _write(tmp_path, "src/app/api/x.py", "X = 1\n")
        _write(tmp_path, "src/app/domain/a.py", "from app.api import x\n")
        r = _run(LAYERS, tmp_path)
        assert r.returncode == 1, r.stdout + r.stderr
        assert "src/app/domain/a.py:1" in r.stdout
        assert "domain" in r.stdout and "api" in r.stdout
        assert "interface" in r.stdout  # states the fix

    def test_allowed_direction_passes(self, tmp_path: Path) -> None:
        _write(tmp_path, ".agents/layers.toml", LAYER_CFG)
        _write(tmp_path, "src/app/domain/d.py", "D = 1\n")
        _write(tmp_path, "src/app/api/x.py", "import app.domain.d\nfrom ..domain import d\n")
        r = _run(LAYERS, tmp_path)
        assert r.returncode == 0, r.stdout + r.stderr

    def test_relative_cross_layer_import_is_rejected(self, tmp_path: Path) -> None:
        _write(tmp_path, ".agents/layers.toml", LAYER_CFG)
        _write(tmp_path, "src/app/domain/a.py", "from ..api import x\n")
        assert _run(LAYERS, tmp_path).returncode == 1

    def test_shipped_template_config_is_valid_and_off(self) -> None:
        cfg = REPO / "templates" / "base" / "dot_agents" / "layers.toml"
        data = tomllib.loads(cfg.read_text())
        assert data.get("layer", []) == []


def _git(root: Path, *args: str) -> None:
    env = {
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@t",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@t",
        "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin",
    }
    subprocess.run(["git", *args], cwd=root, check=True, env=env, capture_output=True)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q", "-b", "main")
    _write(tmp_path, "a.py", "x = 1\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-qm", "init")
    return tmp_path


class TestComments:
    def test_long_added_block_is_flagged(self, repo: Path) -> None:
        _write(repo, "a.py", "x = 1\n# one\n# two\n# three\n# four\ny = 2\n")
        r = _run(COMMENTS, repo, "--base", "HEAD")
        assert r.returncode == 1, r.stdout + r.stderr
        assert "a.py" in r.stdout

    def test_short_why_comment_passes(self, repo: Path) -> None:
        _write(repo, "a.py", "x = 1\n# why: the API rounds up\n# see #12\ny = 2\n")
        assert _run(COMMENTS, repo, "--base", "HEAD").returncode == 0

    def test_marker_exempts_a_block(self, repo: Path) -> None:
        body = "x = 1\n# comment-ok: protocol note\n# two\n# three\n# four\ny = 2\n"
        _write(repo, "a.py", body)
        assert _run(COMMENTS, repo, "--base", "HEAD").returncode == 0

    def test_limit_is_configurable(self, repo: Path) -> None:
        _write(repo, "a.py", "x = 1\n# one\n# two\ny = 2\n")
        assert _run(COMMENTS, repo, "--base", "HEAD", "--max-lines", "1").returncode == 1
        _write(repo, ".agents/comments.toml", "max_block_lines = 1\n")
        assert _run(COMMENTS, repo, "--base", "HEAD").returncode == 1

    def test_no_base_outside_ci_is_one_line_and_clean(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("CI", raising=False)
        r = _run(COMMENTS, tmp_path)
        assert r.returncode == 0, r.stdout + r.stderr
        assert len((r.stdout + r.stderr).splitlines()) == 1
        assert "nothing checked" in r.stderr

    def test_a_folder_that_is_no_repo_is_clean_in_ci(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A scaffold runs `just ci` before `git init` (test_day_one_gates.py)."""
        monkeypatch.setenv("CI", "true")
        r = _run(COMMENTS, tmp_path)
        assert r.returncode == 0, r.stdout + r.stderr
        assert "nothing checked" in r.stderr

    def test_a_repo_git_cannot_read_is_red_in_ci(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Git also fails on a repo it refuses to open; that must not read as "no repo"."""
        monkeypatch.setenv("CI", "true")
        (tmp_path / ".git").mkdir()
        r = _run(COMMENTS, tmp_path)
        assert r.returncode == 1, r.stdout + r.stderr
        assert "nothing was judged" in r.stderr and "fetch-depth: 0" in r.stderr

    def test_a_repo_with_no_remote_has_no_base_and_is_clean_in_ci(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A fresh scaffold's day-one `just ci`: no remote, so no base can exist."""
        monkeypatch.setenv("CI", "true")
        r = _run(COMMENTS, repo)
        assert r.returncode == 0, r.stdout + r.stderr
        assert "nothing checked" in r.stderr

    def test_a_first_commit_pushed_to_main_passes_in_ci(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("CI", "true")
        _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
        assert _run(COMMENTS, repo).returncode == 0

    def test_a_push_to_main_passes_in_ci(self, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("CI", "true")
        _write(repo, "a.py", "x = 1\n# one\n# two\n# three\n# four\n")
        _git(repo, "commit", "-qam", "second")
        _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
        assert _run(COMMENTS, repo).returncode == 0

    def test_a_pull_request_is_judged_against_its_own_base(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("CI", "true")
        monkeypatch.setenv("GITHUB_BASE_REF", "develop")
        _git(repo, "update-ref", "refs/remotes/origin/develop", "HEAD")
        _write(repo, "a.py", "x = 1\n# one\n# two\n# three\n# four\n")
        r = _run(COMMENTS, repo)
        assert r.returncode == 1, r.stdout + r.stderr
        assert "a.py:2" in r.stdout


class TestWhichLinesAreComments:
    def _judge(self, repo: Path, rel: str, body: str) -> subprocess.CompletedProcess[str]:
        _write(repo, rel, body)
        return _run(COMMENTS, repo, "--base", "HEAD")

    def test_a_tmpl_suffix_does_not_hide_the_real_one(self, repo: Path) -> None:
        r = self._judge(repo, "notes.md.tmpl", "# one\n# two\n# three\n# four\n")
        assert r.returncode == 0, r.stdout

    @pytest.mark.parametrize(
        ("rel", "body"),
        [
            ("m.c", "#include <a.h>\n#include <b.h>\n#include <c.h>\n#include <d.h>\n"),
            ("x.unknown", "# a\n# b\n# c\n# d\n"),
            ("x.py", "# fine\nflags = [\n]\nUSAGE = '''\n# a\n# b\n# c\n# d\n'''\n"),
            ("x.sh", "cat <<E\n--a\n--b\n--c\n--d\nE\n"),
            ("noext", "# a\n# b\n# c\n# d\n"),
        ],
    )
    def test_what_is_not_a_comment_is_not_counted(self, repo: Path, rel: str, body: str) -> None:
        r = self._judge(repo, rel, body)
        assert r.returncode == 0, r.stdout

    @pytest.mark.parametrize(
        ("rel", "body"),
        [
            ("q.sql", "-- a\n-- b\n-- c\n-- d\n"),
            ("m.c", "// a\n// b\n// c\n// d\n"),
            ("t.rb", "# a\n# b\n# c\n# d\n"),
            ("tool", "#!/bin/sh\n# a\n# b\n# c\n# d\n"),
            ("bad.py", "# a\n# b\n# c\n# d\nx = '''\n"),
            ("run.sh.tmpl", "# a\n# b\n# c\n# d\n"),
        ],
    )
    def test_real_comment_blocks_still_fail(self, repo: Path, rel: str, body: str) -> None:
        r = self._judge(repo, rel, body)
        assert r.returncode == 1, r.stdout + r.stderr
        assert f"{rel}:" in r.stdout

    def test_head_compared_with_itself_says_so(self, repo: Path) -> None:
        r = _run(COMMENTS, repo, "--base", "HEAD")
        assert r.returncode == 0, r.stdout + r.stderr
        assert "nothing compared" in r.stderr
        assert len(r.stderr.splitlines()) == 1


class TestShallowClone:
    """A repo that keeps its depth-1 checkout after an upgrade: the base is fetched once."""

    @pytest.fixture
    def clone(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
        monkeypatch.setenv("CI", "1")
        monkeypatch.delenv("GITHUB_BASE_REF", raising=False)
        work, bare, clone = tmp_path / "work", tmp_path / "origin.git", tmp_path / "clone"
        work.mkdir()
        _git(work, "init", "-q", "-b", "main")
        _write(work, "a.py", "x = 1\n")
        _git(work, "add", ".")
        _git(work, "commit", "-qm", "init")
        _git(work, "checkout", "-qb", "feature")
        _write(work, "a.py", "x = 1\n# one\n# two\n# three\n# four\n")
        _git(work, "commit", "-qam", "comment")
        _git(tmp_path, "clone", "-q", "--bare", str(work), str(bare))
        _git(tmp_path, "clone", "-q", "--depth", "1", "-b", "feature", bare.as_uri(), str(clone))
        return clone

    def test_the_base_is_fetched_and_the_branch_is_judged(self, clone: Path) -> None:
        r = _run(COMMENTS, clone)
        assert r.returncode == 1, r.stdout + r.stderr
        assert "a.py:2: 4 added comment lines" in r.stdout

    def test_an_unreachable_origin_says_nothing_was_judged(self, clone: Path) -> None:
        _git(clone, "remote", "set-url", "origin", (clone.parent / "gone.git").as_uri())
        r = _run(COMMENTS, clone)
        assert r.returncode == 1, r.stdout + r.stderr
        assert "nothing was judged" in r.stderr

    def test_outside_ci_nothing_is_fetched(
        self, clone: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("CI")
        assert _run(COMMENTS, clone).returncode == 0
        assert not (clone / ".git" / "refs" / "remotes" / "origin" / "main").exists()


class TestRuffPolicy:
    def _cfg(self) -> dict:
        text = (REPO / "templates" / "base" / "ruff.toml.tmpl").read_text()
        return tomllib.loads(strip_conditional_wrapper(text))

    def test_docstrings_are_not_forced(self) -> None:
        assert "D" not in self._cfg()["lint"]["select"]

    def test_commented_out_code_is_flagged(self) -> None:
        assert "ERA" in self._cfg()["lint"]["select"]


def test_scaffold_ships_the_files(tmp_path: Path) -> None:
    dest = tmp_path / "p"
    scaffold(dest, load_preset("core"), make_variables())
    for rel in (
        ".agents/scripts/check-layers.py",
        ".agents/scripts/check-comments.py",
        ".agents/layers.toml",
        ".agents/templates/task.md",
    ):
        assert (dest / rel).exists(), rel
    just = (dest / "justfile").read_text()
    assert "check-layers.py" in just and "check-comments.py" in just


def test_a_mistyped_explicit_layers_config_is_a_usage_error(tmp_path: Path) -> None:
    assert _run(LAYERS, tmp_path, "--config", "nope.toml").returncode == 2


def test_an_unparsable_file_in_a_layer_is_reported(tmp_path: Path) -> None:
    _write(tmp_path, ".agents/layers.toml", LAYER_CFG)
    _write(tmp_path, "src/app/domain/bad.py", "import app.api.x\ndef (:\n")
    r = _run(LAYERS, tmp_path)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "src/app/domain/bad.py" in r.stdout and "cannot parse" in r.stdout


class TestCommentsCoverEveryAddedFile:
    BLOCK = "x = 1\n# one\n# two\n# three\n# four\n"

    def test_untracked_file_is_checked(self, repo: Path) -> None:
        _write(repo, "new.py", self.BLOCK)
        r = _run(COMMENTS, repo, "--base", "HEAD")
        assert r.returncode == 1, r.stdout + r.stderr
        assert "new.py" in r.stdout

    def test_non_ascii_path_is_checked(self, repo: Path) -> None:
        _write(repo, "café.py", self.BLOCK)
        _git(repo, "add", ".")
        r = _run(COMMENTS, repo, "--base", "HEAD")
        assert r.returncode == 1, r.stdout + r.stderr
        assert "café.py" in r.stdout

    def test_an_unknown_base_is_an_error_not_a_pass(self, repo: Path) -> None:
        assert _run(COMMENTS, repo, "--base", "nosuchref").returncode == 2
