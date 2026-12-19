"""yard#1154: the uv/bun toolchain rule is a shipped ratchet, gates/toolchain-check.sh.

The matcher (gates/toolchain-match.sh) is a separate script so a write-time rule can call it. These
tests run the real scripts: the matcher on lines, the gate on a scratch repo (red, then green).
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

_BASE = Path(__file__).resolve().parents[3] / "templates" / "base" / "gates"
_PIP = "pip " + "install"  # split: a literal pip-install string trips agent guards on this file

pytestmark = pytest.mark.skipif(
    shutil.which("git") is None, reason="the gate lists the tree via git"
)


def _sh(*args: str, cwd: Path, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["sh", *args], cwd=cwd, input=stdin, capture_output=True, text=True, check=False, timeout=60
    )


def _match(text: str, *flags: str, name: str = "x.sh") -> list[str]:
    r = _sh(str(_BASE / "toolchain-match.sh"), *flags, "--path", name, cwd=_BASE, stdin=text)
    assert r.returncode in (0, 1), r.stderr
    return [ln.split("\t")[0] for ln in r.stdout.splitlines()]


class TestMatcher:
    def test_flags_the_wrong_tool(self):
        assert _match(f"RUN {_PIP} -r r.txt\n") == ["toolchain.pip-install"]
        assert _match("python3 -m venv .venv\n") == ["toolchain.venv"]
        assert _match("pipx run tool\n") == ["toolchain.pipx"]
        for cmd in ("npm ci", "npm run b", "yarn publish", "pnpm pack", "npm install"):
            assert _match(cmd + "\n") == ["toolchain.npm"], cmd
        assert _match("npx tsc\n") == ["toolchain.npx"]

    def test_allows_uv_and_bun(self):
        ok = f"uv {_PIP} -r r.txt\nuv venv\nbunx tsc\nbun run b\nnpm-run-all x\n# npm ci in a comment\n"
        assert _match(ok) == []

    def test_each_half_applies_on_its_own_flag(self):
        both = f"{_PIP} x\nnpm ci\n"
        assert _match(both, "--uv") == ["toolchain.pip-install"]
        assert _match(both, "--bun") == ["toolchain.npm"]

    def test_package_json_scripts_are_judged_comments_are_not_skipped(self):
        assert _match('{"scripts":{"a":"npm run b"}}\n', "--bun", name="package.json") == [
            "toolchain.npm"
        ]


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "gates").mkdir()
    for f in ("toolchain-check.sh", "toolchain-match.sh", "toolchain.baseline"):
        shutil.copy(_BASE / f, tmp_path / "gates" / f)
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "uv.lock").write_text("", encoding="utf-8")
    (tmp_path / "bun.lock").write_text("", encoding="utf-8")
    (tmp_path / "package.json").write_text('{"scripts":{"b":"bun run c"}}\n', encoding="utf-8")
    (tmp_path / "justfile").write_text("t:\n    uv run pytest\n    bunx tsc\n", encoding="utf-8")
    return tmp_path


def _gate(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return _sh("gates/toolchain-check.sh", *args, cwd=repo)


class TestGate:
    def test_clean_tree_is_green(self, repo: Path):
        assert _gate(repo).returncode == 0

    def test_a_new_finding_is_red_then_green_when_fixed(self, repo: Path):
        docker = repo / "Dockerfile"
        docker.write_text(f"RUN {_PIP} -r r.txt\n", encoding="utf-8")
        red = _gate(repo)
        assert red.returncode == 1, red.stdout + red.stderr
        assert "NEW" in red.stdout and "Dockerfile" in red.stdout
        docker.write_text(f"RUN uv {_PIP} -r r.txt\n", encoding="utf-8")
        assert _gate(repo).returncode == 0

    def test_a_foreign_lockfile_beside_a_bun_package_is_red(self, repo: Path):
        (repo / "package-lock.json").write_text("{}\n", encoding="utf-8")
        red = _gate(repo)
        assert red.returncode == 1
        assert "toolchain.foreign-lockfile" in red.stdout

    def test_seed_baselines_today_then_a_fix_is_stale_until_the_row_goes(self, repo: Path):
        docker = repo / "Dockerfile"
        docker.write_text(f"RUN {_PIP} x\n", encoding="utf-8")
        assert _gate(repo, "--seed").returncode == 0
        assert _gate(repo).returncode == 0
        assert _gate(repo, "--seed").returncode == 2, "seed refuses a baseline with rows"
        docker.unlink()
        stale = _gate(repo)
        assert stale.returncode == 1 and "STALE" in stale.stdout

    def test_not_applicable_without_a_lockfile(self, repo: Path):
        (repo / "uv.lock").unlink()
        (repo / "bun.lock").unlink()
        (repo / "Dockerfile").write_text(f"RUN {_PIP} x\n", encoding="utf-8")
        r = _gate(repo)
        assert r.returncode == 0 and "not applicable" in r.stdout

    def test_a_missing_baseline_is_red(self, repo: Path):
        (repo / "gates/toolchain.baseline").unlink()
        (repo / "Dockerfile").write_text(f"RUN {_PIP} x\n", encoding="utf-8")
        assert _gate(repo).returncode == 1


class TestScaffoldDeclaresTheRule:
    """Inside a yard scaffold the template owns the rule: no lockfile is needed to be judged."""

    def test_npm_with_only_package_lock_is_red_in_a_scaffold(self, tmp_path: Path):
        (tmp_path / "gates").mkdir()
        for f in ("toolchain-check.sh", "toolchain-match.sh", "toolchain.baseline"):
            shutil.copy(_BASE / f, tmp_path / "gates" / f)
        subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
        (tmp_path / ".agents").mkdir()
        (tmp_path / ".agents/config.yaml").write_text("x: 1\n", encoding="utf-8")
        (tmp_path / "package.json").write_text("{}\n", encoding="utf-8")
        (tmp_path / "package-lock.json").write_text("{}\n", encoding="utf-8")
        (tmp_path / "justfile").write_text("t:\n    npm ci\n    npm run build\n", encoding="utf-8")
        red = _gate(tmp_path)
        assert red.returncode == 1, red.stdout + red.stderr
        assert "toolchain.npm" in red.stdout and "toolchain.foreign-lockfile" in red.stdout
        # The same tree outside a scaffold has no declared owner: nothing to judge.
        (tmp_path / ".agents/config.yaml").unlink()
        assert _gate(tmp_path).returncode == 0

    def test_requirements_without_uv_lock_is_judged_in_a_scaffold(self, tmp_path: Path):
        (tmp_path / "gates").mkdir()
        for f in ("toolchain-check.sh", "toolchain-match.sh", "toolchain.baseline"):
            shutil.copy(_BASE / f, tmp_path / "gates" / f)
        subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
        (tmp_path / ".agents").mkdir()
        (tmp_path / ".agents/config.yaml").write_text("x: 1\n", encoding="utf-8")
        (tmp_path / "requirements.txt").write_text("x\n", encoding="utf-8")
        (tmp_path / "Dockerfile").write_text(f"RUN {_PIP} -r requirements.txt\n", encoding="utf-8")
        assert _gate(tmp_path).returncode == 1
