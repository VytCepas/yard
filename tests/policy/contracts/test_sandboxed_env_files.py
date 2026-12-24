"""PI-1184: a fresh project's tests run where a sandbox forbids reading `.env*` files.

pytest asks `is_dir()` of every entry it meets in the project folder, so one unreadable
`.env.example` stopped the run before the first test. The sandbox is simulated by a plugin that
raises the same PermissionError: a real one cannot be set up from inside a test.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from project_init.__main__ import main

_SANDBOX = """\
import errno
from pathlib import Path

_is_dir = Path.is_dir


def is_dir(self, *args, **kwargs):
    if self.name.startswith(".env"):
        raise PermissionError(errno.EPERM, "Operation not permitted", str(self))
    return _is_dir(self, *args, **kwargs)


Path.is_dir = is_dir
"""
_TEST = "def test_{name}():\n    assert True\n"


@pytest.fixture(scope="module")
def fresh_project(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A fresh Python project with tests both in `tests/` and outside it."""
    target = tmp_path_factory.mktemp("sandboxed") / "project"
    argv = [str(target), "--non-interactive", "--preset", "core", "--language", "python"]
    assert main([*argv, "--name", "sandboxed", "--description", "sandboxed"]) == 0
    for folder, name in (("tests", "inside"), ("elsewhere", "outside")):
        (target / folder).mkdir(exist_ok=True)
        (target / folder / f"test_{name}.py").write_text(_TEST.format(name=name))
    # Not `.env.*` itself: the sandbox this repository is developed in may not write one.
    for folder in (".", "elsewhere"):
        (target / folder / ".env-unreadable").write_text("")
    return target


def _pytest(project: Path, plugin_dir: Path, *args: str) -> subprocess.CompletedProcess[str]:
    (plugin_dir / "sandbox_sim.py").write_text(_SANDBOX)
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTEST_")}
    env["PYTHONPATH"] = str(plugin_dir)
    # No path argument, as in the shipped `just test` and `just test-quick`.
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "sandbox_sim", "-p", "no:cacheprovider", *args],
        cwd=project,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=180,
    )


@pytest.mark.parametrize("args", [("-n", "2", "-q"), ("-x", "-q")], ids=["test", "test-quick"])
def test_the_tests_run_beside_an_unreadable_env_file(
    fresh_project: Path, tmp_path: Path, args: tuple[str, ...]
):
    result = _pytest(fresh_project, tmp_path, *args)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "sandboxed: 2 passed, 0 failed" in result.stdout, "a test outside tests/ was lost"


def test_the_simulated_sandbox_stops_a_project_without_the_setting(
    fresh_project: Path, tmp_path: Path
):
    project = tmp_path / "project"
    shutil.copytree(fresh_project, project, symlinks=True)
    conftest = project / "conftest.py"
    text = conftest.read_text(encoding="utf-8")
    conftest.write_text(text.replace("collect_ignore_glob", "unused"), encoding="utf-8")
    result = _pytest(project, tmp_path, "-q")
    assert result.returncode == 2, "a collection error"
    assert "PermissionError" in result.stdout + result.stderr
