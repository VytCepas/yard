"""#1163: the scaffold ships a Stop / TaskCompleted gate that sends the agent back on red.

Runs the real hook against a throwaway git repo. The test command is overridden
through PROJECT_INIT_STOP_GATE_COMMAND so the probe does not depend on uv or network.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
HOOK = REPO / "templates" / "fallback" / "dot_agents" / "hooks" / "stop-gate.sh"
RESOLVE = REPO / "templates" / "base" / "dot_agents" / "hooks" / "python-resolve.sh"
PLUGIN_HOOKS = REPO / "plugins" / "project-init-workflow" / "hooks"


def _project(tmp_path: Path, dirty: bool = True) -> Path:
    hooks = tmp_path / ".agents" / "hooks"
    hooks.mkdir(parents=True)
    shutil.copy(HOOK, hooks / "stop-gate.sh")
    shutil.copy(RESOLVE, hooks / "python-resolve.sh")
    env = {
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@t",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@t",
        "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin",
    }
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True, env=env)
    (tmp_path / "a.py").write_text("x = 1\n")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True, env=env)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=tmp_path, check=True, env=env)
    if dirty:
        (tmp_path / "a.py").write_text("x = 2\n")
    return tmp_path


def _run(root: Path, payload: dict, cmd: str, **extra: str):
    import os

    env = {**os.environ, "PROJECT_INIT_STOP_GATE_COMMAND": cmd, **extra}
    return subprocess.run(
        ["bash", str(root / ".agents" / "hooks" / "stop-gate.sh")],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        cwd=root,
        env=env,
        timeout=60,
    )


def test_red_tests_block_the_stop(tmp_path: Path):
    root = _project(tmp_path)
    r = _run(root, {"hook_event_name": "Stop"}, "echo FAILED test_x; exit 1")
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out["decision"] == "block"
    assert "FAILED test_x" in out["reason"]


def test_green_tests_let_the_stop_through(tmp_path: Path):
    root = _project(tmp_path)
    r = _run(root, {"hook_event_name": "Stop"}, "exit 0")
    assert r.returncode == 0
    assert r.stdout.strip() == ""


def test_stop_hook_active_never_loops(tmp_path: Path):
    root = _project(tmp_path)
    r = _run(root, {"hook_event_name": "Stop", "stop_hook_active": True}, "exit 1")
    assert r.returncode == 0
    assert r.stdout.strip() == ""


def test_clean_tree_skips_the_run(tmp_path: Path):
    root = _project(tmp_path, dirty=False)
    r = _run(root, {"hook_event_name": "Stop"}, "echo RAN > ran.txt; exit 1")
    assert r.returncode == 0
    assert r.stdout.strip() == ""
    assert not (root / "ran.txt").exists()


def test_escape_hatch(tmp_path: Path):
    root = _project(tmp_path)
    r = _run(root, {"hook_event_name": "Stop"}, "exit 1", PROJECT_INIT_STOP_GATE="0")
    assert r.returncode == 0
    assert r.stdout.strip() == ""


def test_task_completed_exits_2_with_stderr(tmp_path: Path):
    root = _project(tmp_path)
    r = _run(root, {"hook_event_name": "TaskCompleted"}, "echo FAILED test_y; exit 1")
    assert r.returncode == 2
    assert "FAILED test_y" in r.stderr


def test_wired_in_plugin_and_no_plugin_settings():
    hooks = json.loads((PLUGIN_HOOKS / "hooks.json").read_text())["hooks"]
    assert "Stop" in hooks and "TaskCompleted" in hooks
    assert (PLUGIN_HOOKS / "stop-gate.sh").read_bytes() == HOOK.read_bytes()
    settings = (REPO / "templates" / "base" / "dot_agents" / "settings.json.tmpl").read_text()
    assert '"Stop"' in settings and '"TaskCompleted"' in settings


@pytest.mark.parametrize("name", ["Stop", "TaskCompleted"])
def test_scaffold_wires_gate(tmp_path: Path, name: str):
    from project_init.scaffold import scaffold
    from tests.helpers import fallback_preset, fallback_variables

    dest = tmp_path / "proj"
    scaffold(dest, fallback_preset(), fallback_variables())
    settings = json.loads((dest / ".agents" / "settings.json").read_text())
    assert name in settings["hooks"]
    assert (dest / ".agents" / "hooks" / "stop-gate.sh").exists()


def test_a_non_git_directory_says_so(tmp_path: Path):
    root = _project(tmp_path)
    shutil.rmtree(root / ".git")
    r = _run(root, {"hook_event_name": "Stop"}, "exit 1")
    assert r.returncode == 0
    assert "not a git" in r.stderr


def test_missing_just_says_so(tmp_path: Path):
    root = _project(tmp_path)
    import os

    env = {**os.environ, "PATH": "/usr/bin:/bin"}
    env.pop("PROJECT_INIT_STOP_GATE_COMMAND", None)
    r = subprocess.run(
        ["bash", str(root / ".agents" / "hooks" / "stop-gate.sh")],
        input=json.dumps({"hook_event_name": "Stop"}),
        capture_output=True,
        text=True,
        cwd=root,
        env=env,
        timeout=60,
    )
    if shutil.which("just", path="/usr/bin:/bin"):
        pytest.skip("just is on the minimal PATH")
    assert r.returncode == 0
    assert "just not found" in r.stderr
