"""PI-1184: a fresh project's tests run where a sandbox forbids reading `.env*` files.

pytest asks `is_dir()` of every entry it meets in the project folder, so one unreadable
`.env.example` stopped the run before the first test. The sandbox is simulated by a plugin that
raises the same PermissionError: a real one cannot be set up from inside a test.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from project_init.__main__ import main
from project_init.upgrade import _CONFIG_REL, read_base, write_base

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


def _copy(project: Path, tmp_path: Path) -> Path:
    return Path(shutil.copytree(project, tmp_path / "project", symlinks=True))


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
    project = _copy(fresh_project, tmp_path)
    conftest = project / "conftest.py"
    text = conftest.read_text(encoding="utf-8")
    conftest.write_text(text.replace("def pytest_ignore_collect", "def unused"), encoding="utf-8")
    result = _pytest(project, tmp_path, "-q")
    assert result.returncode == 2, "a collection error"
    assert "PermissionError" in result.stdout + result.stderr


def test_a_list_in_tests_conftest_does_not_undo_the_setting(fresh_project: Path, tmp_path: Path):
    project = _copy(fresh_project, tmp_path)
    (project / "tests" / "conftest.py").write_text('collect_ignore_glob = ["nothing_*"]\n')
    (project / "tests" / ".env-unreadable").write_text("")
    result = _pytest(project, tmp_path, "-q")
    assert result.returncode == 0, result.stdout + result.stderr


def test_an_owners_ignore_list_still_works_after_an_upgrade(fresh_project: Path, tmp_path: Path):
    project = _copy(fresh_project, tmp_path)
    conftest = project / "conftest.py"
    # The conftest.py an earlier release rendered, then the owner's own line in it.
    block = r"(?ms)^# Never looked at.*?(?=^def _cargo_home)"
    old, found = re.subn(block, "", conftest.read_text(encoding="utf-8"))
    assert found == 1
    # Above where Yard's block lands, and apart from it, so the merge is clean.
    owned = old.replace("import pytest\n", 'import pytest\n\ncollect_ignore_glob = ["legacy/*"]\n')
    base = read_base(project)
    config = project / _CONFIG_REL
    recorded = hashlib.sha256(base["conftest.py"].encode()).hexdigest()
    assert recorded in config.read_text(encoding="utf-8")
    config.write_text(
        config.read_text(encoding="utf-8").replace(
            recorded, hashlib.sha256(old.encode()).hexdigest()
        ),
        encoding="utf-8",
    )
    write_base(project, {**base, "conftest.py": old})
    conftest.write_text(owned, encoding="utf-8")
    (project / "legacy").mkdir()
    (project / "legacy" / "test_old.py").write_text("raise RuntimeError('collected')\n")

    assert main(["upgrade", str(project), "--apply", "--allow-dirty"]) == 0
    merged = conftest.read_text(encoding="utf-8")
    assert 'collect_ignore_glob = ["legacy/*"]' in merged
    assert "# Never looked at" in merged, "the upgrade did not deliver the setting"
    result = _pytest(project, tmp_path, "-q")
    assert result.returncode == 0, result.stdout + result.stderr
