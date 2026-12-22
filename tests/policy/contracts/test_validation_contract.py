"""#1163: the task template carries a `## Validation` block and check-test-contract.py reads it."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from tests.policy.contracts.test_test_contract_checks import REPO, SCRIPT

TASK = REPO / "templates" / "base" / "dot_agents" / "templates" / "task.md"


def _check(*args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "validation", *args],
        capture_output=True,
        text=True,
        cwd=cwd,
        check=False,
    )


def _task(tmp_path: Path, rows: str, heading: str = "## Validation") -> Path:
    path = tmp_path / "task.md"
    path.write_text(f"# T\n\n{heading}\n\n| command | expected |\n|---|---|\n{rows}\n\n## Scope\n")
    return path


def test_the_shipped_template_has_a_validation_block() -> None:
    assert "## Validation" in TASK.read_text()
    # Placeholder rows are a template, not a contract: filled-in rows must pass, these must not.
    r = _check(str(TASK), cwd=REPO)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "placeholder" in r.stdout


def test_filled_block_passes(tmp_path: Path) -> None:
    p = _task(tmp_path, "| `true` | exit 0 |\n| `echo hi` | contains: `hi` |")
    r = _check(str(p), cwd=tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr


def test_missing_block_fails(tmp_path: Path) -> None:
    p = _task(tmp_path, "| `true` | exit 0 |", heading="## Other")
    r = _check(str(p), cwd=tmp_path)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "no ## Validation" in r.stdout


def test_row_without_expected_fails(tmp_path: Path) -> None:
    p = _task(tmp_path, "| `true` | |")
    assert _check(str(p), cwd=tmp_path).returncode == 1


def test_run_executes_rows_and_goes_red_on_a_wrong_outcome(tmp_path: Path) -> None:
    ok = _task(tmp_path, "| `echo hi` | contains: `hi` |")
    assert _check("--run", str(ok), cwd=tmp_path).returncode == 0
    bad = _task(tmp_path, "| `echo hi` | contains: `bye` |")
    r = _check("--run", str(bad), cwd=tmp_path)
    assert r.returncode == 1, r.stdout + r.stderr
    wrong_exit = _task(tmp_path, "| `false` | exit 0 |")
    assert _check("--run", str(wrong_exit), cwd=tmp_path).returncode == 1


def test_default_scans_tasks_dir_and_no_dir_is_clean(tmp_path: Path) -> None:
    assert _check(cwd=tmp_path).returncode == 0
    tasks = tmp_path / ".agents" / "tasks"
    tasks.mkdir(parents=True)
    (tasks / "a.md").write_text("# no block\n")
    assert _check(cwd=tmp_path).returncode == 1


def test_a_shell_redirect_is_not_a_placeholder(tmp_path: Path) -> None:
    p = _task(tmp_path, "| `wc -l < task.md` | exit 0 |")
    r = _check(str(p), cwd=tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr


def test_run_does_not_use_a_shell(tmp_path: Path) -> None:
    ok = _task(tmp_path, "| `echo a; echo b` | contains: `a; echo b` |")
    assert _check("--run", str(ok), cwd=tmp_path).returncode == 0


class TestOffSwitch:
    """PROJECT_INIT_VALIDATION_CHECK=0 turns off the `--warn` lint call and nothing else."""

    @pytest.fixture(autouse=True)
    def _off(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("PROJECT_INIT_VALIDATION_CHECK", "0")

    def test_the_lint_call_says_it_is_off(self, tmp_path: Path) -> None:
        p = _task(tmp_path, "| `true` | |")
        r = _check("--warn", str(p), cwd=tmp_path)
        assert r.returncode == 0, r.stdout + r.stderr
        assert "PROJECT_INIT_VALIDATION_CHECK=0" in r.stderr
        assert str(p) not in r.stdout

    def test_run_still_runs(self, tmp_path: Path) -> None:
        p = _task(tmp_path, "| `false` | exit 0 |")
        assert _check("--run", str(p), cwd=tmp_path).returncode == 1

    def test_a_missing_file_is_still_an_error(self, tmp_path: Path) -> None:
        assert _check("--warn", "nope.md", cwd=tmp_path).returncode == 2
