"""#1154: the gate-weakening guard. A baseline only shrinks; config-check holds the prose rules.

Both gates are POSIX sh scripts run here on a throwaway git repo, so the test needs no scaffold.
Each red case is asserted red, and its fixed twin green, so the guard cannot pass on silence.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

GATES = Path(__file__).resolve().parents[3] / "templates" / "base" / "gates"


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def _repo(tmp_path: Path) -> Path:
    (tmp_path / "gates").mkdir()
    for name in ("baseline-growth.sh", "config-check.sh"):
        shutil.copy(GATES / name, tmp_path / "gates" / name)
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "config", "user.email", "t@example.invalid")
    _git(tmp_path, "config", "user.name", "t")
    (tmp_path / "gates" / "naming.baseline").write_text("# seed\nrule\tone\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "base")
    _git(tmp_path, "checkout", "-qb", "pr")
    return tmp_path


def _run(repo: Path, script: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "BASELINE_BASE": "main"}
    env.pop("CI", None)
    env.pop("GITHUB_BASE_REF", None)
    return subprocess.run(
        ["sh", f"gates/{script}"], cwd=repo, env=env, capture_output=True, text=True, check=False
    )


def test_growth_is_red_marker_and_shrink_are_green(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = repo / "gates" / "naming.baseline"
    assert _run(repo, "baseline-growth.sh").returncode == 0

    base.write_text("# seed\nrule\tone\nrule\ttwo\n")
    red = _run(repo, "baseline-growth.sh")
    assert red.returncode == 1 and "rule\ttwo" in red.stdout

    base.write_text("# seed\nrule\tone\nrule\ttwo\n# baseline-growth-ok: #1 vendored tree\n")
    assert _run(repo, "baseline-growth.sh").returncode == 0

    base.write_text("# seed\n")
    assert _run(repo, "baseline-growth.sh").returncode == 0


def test_a_new_baseline_file_with_rows_is_growth(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / "gates" / "doc.baseline").write_text("finding\n")
    assert _run(repo, "baseline-growth.sh").returncode == 1


def test_config_check_catches_each_rule(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    assert _run(repo, "config-check.sh").returncode == 0
    cases = {
        "mise.toml": "[tools]\njust = '1'\n[tasks.x]\nrun = 'y'\n",
        "bunfig.toml": "[install]\nminimumReleaseAge = 100\n",
        "tsconfig.json": '{"compilerOptions": {"allowJs": true}}\n',
    }
    for name, text in cases.items():
        (repo / name).write_text(text)
        assert _run(repo, "config-check.sh").returncode == 1, name
        (repo / name).unlink()
    (repo / "tsconfig.json").write_text("{}\n")
    (repo / "app.js").write_text("1\n")
    assert _run(repo, "config-check.sh").returncode == 1
    (repo / "gates" / "js.baseline").write_text("app.js\n")
    assert _run(repo, "config-check.sh").returncode == 0
