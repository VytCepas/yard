"""#606: pre-edit issue guard — verdicts + wiring.

The guard flags edits made while a repo is on its default branch (main/master)
and lets everything else through, fail-open. Modeled on test_prod_guard.py.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from project_init.scaffold import scaffold
from tests.helpers import fallback_preset, fallback_variables

_REPO_ROOT = Path(__file__).resolve().parents[3]
_HOOK = (
    _REPO_ROOT
    / "templates"
    / "lifecycle-fallback"
    / "dot_agents"
    / "hooks"
    / "admission_issue_edit.py"
)


def _git_repo(path: Path, branch: str, *, scripts: bool = True) -> Path:
    """Create a git repo at ``path`` with one commit on ``branch``.

    ``scripts`` puts the lifecycle script the guard's message names into it.
    """
    path.mkdir(parents=True, exist_ok=True)
    env = ["-c", "user.email=t@t", "-c", "user.name=t"]
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    (path / ".keep").write_text("", encoding="utf-8")
    if scripts:
        _add_issue_script(path)
    subprocess.run(["git", "-C", str(path), *env, "add", "."], check=True)
    subprocess.run(["git", "-C", str(path), *env, "commit", "-q", "-m", "init"], check=True)
    subprocess.run(["git", "-C", str(path), "branch", "-m", branch], check=True)
    return path


def _add_issue_script(project: Path) -> None:
    (project / ".agents" / "scripts").mkdir(parents=True)
    (project / ".agents" / "scripts" / "create-issue.sh").write_text("", encoding="utf-8")


def _run_hook(payload: dict) -> dict | None:
    result = subprocess.run(
        ["python3", str(_HOOK)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout) if result.stdout.strip() else None


def _payload(file_path: Path, mode: str = "default") -> dict:
    return {"tool_input": {"file_path": str(file_path)}, "permission_mode": mode}


class TestVerdicts:
    @pytest.mark.parametrize("mode", ["default", "acceptEdits"])
    def test_edit_on_main_asks_where_a_person_is_there(self, tmp_path: Path, mode: str):
        repo = _git_repo(tmp_path / "r", "main")
        verdict = _run_hook(_payload(repo / "src" / "x.py", mode))
        assert verdict["hookSpecificOutput"]["permissionDecision"] == "ask"

    @pytest.mark.parametrize("mode", ["auto", "bypassPermissions", "dangerouslySkipPermissions"])
    def test_edit_on_main_is_refused_where_nobody_answers(self, tmp_path: Path, mode: str):
        repo = _git_repo(tmp_path / "r", "main")
        verdict = _run_hook(_payload(repo / "x.py", mode))
        assert verdict["hookSpecificOutput"]["permissionDecision"] == "deny"

    def test_a_refusal_names_a_way_where_the_start_script_is_missing(self, tmp_path: Path):
        repo = _git_repo(tmp_path / "r", "main")  # has create-issue.sh only
        verdict = _run_hook(_payload(repo / "x.py", "auto"))
        reason = verdict["hookSpecificOutput"]["permissionDecisionReason"]
        assert "git switch -c <type>/<name>" in reason
        assert ".agents/scripts/" not in reason

    def test_deny_reason_names_the_branch(self, tmp_path: Path):
        repo = _git_repo(tmp_path / "r", "master")
        verdict = _run_hook(_payload(repo / "x.py", "bypassPermissions"))
        assert "master" in verdict["hookSpecificOutput"]["permissionDecisionReason"]

    def test_edit_on_main_passes_when_the_script_is_missing(self, tmp_path: Path):
        """PI-1023: no verdict that routes to a script the repository does not have."""
        repo = _git_repo(tmp_path / "r", "main", scripts=False)
        assert _run_hook(_payload(repo / "src" / "x.py", "bypassPermissions")) is None

    def test_edit_on_main_guards_a_project_below_the_git_root(self, tmp_path: Path):
        repo = _git_repo(tmp_path / "mono", "main", scripts=False)
        _add_issue_script(repo / "api")
        verdict = _run_hook(_payload(repo / "api" / "src" / "x.py", "bypassPermissions"))
        assert verdict["hookSpecificOutput"]["permissionDecision"] == "deny"

    def test_edit_on_main_guards_a_path_through_a_symlink(self, tmp_path: Path):
        repo = _git_repo(tmp_path / "r", "main")
        (repo / "pkg").mkdir()
        (tmp_path / "link").symlink_to(repo / "pkg")
        verdict = _run_hook(_payload(tmp_path / "link" / "x.py", "bypassPermissions"))
        assert verdict["hookSpecificOutput"]["permissionDecision"] == "deny"

    def test_edit_in_a_nested_clone_without_the_script_passes(self, tmp_path: Path):
        outer = _git_repo(tmp_path / "outer", "main")
        inner = _git_repo(outer / "vendor" / "other", "main", scripts=False)
        assert _run_hook(_payload(inner / "x.py", "bypassPermissions")) is None

    def test_edit_in_a_nested_worktree_without_the_script_passes(self, tmp_path: Path):
        """A worktree's ``.git`` is a file, as a submodule's is."""
        outer = _git_repo(tmp_path / "outer", "main")
        other = _git_repo(tmp_path / "other", "main", scripts=False)
        tree = outer / "vendor" / "tree"
        subprocess.run(
            ["git", "-C", str(other), "worktree", "add", "-q", "-b", "master", str(tree)],
            check=True,
        )
        assert (tree / ".git").is_file()
        assert _run_hook(_payload(tree / "x.py", "bypassPermissions")) is None

    def test_edit_on_issue_branch_passes(self, tmp_path: Path):
        repo = _git_repo(tmp_path / "r", "feat/PI-1-thing")
        assert _run_hook(_payload(repo / "x.py")) is None

    def test_edit_on_issueless_branch_passes(self, tmp_path: Path):
        repo = _git_repo(tmp_path / "r", "chore/cleanup")
        assert _run_hook(_payload(repo / "x.py")) is None

    def test_edit_outside_repo_passes(self, tmp_path: Path):
        assert _run_hook(_payload(tmp_path / "loose.py")) is None

    def test_missing_file_path_passes(self):
        assert _run_hook({"tool_input": {}, "permission_mode": "default"}) is None

    def test_garbage_stdin_fails_open(self):
        result = subprocess.run(
            ["python3", str(_HOOK)], input="not json", capture_output=True, text=True, timeout=30
        )
        assert result.returncode == 0
        assert result.stdout == ""

    def test_non_dict_json_fails_open(self):
        result = subprocess.run(
            ["python3", str(_HOOK)], input="[]", capture_output=True, text=True, timeout=30
        )
        assert result.returncode == 0
        assert result.stdout == ""

    def test_non_dict_tool_input_fails_open(self):
        result = subprocess.run(
            ["python3", str(_HOOK)],
            input='{"tool_input": ["x"]}',
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert result.returncode == 0
        assert result.stdout == ""


class TestWiring:
    def test_lifecycle_plugin_ships_the_guard(self):
        plugin_hooks = json.loads(
            (_REPO_ROOT / "plugins/project-init-lifecycle/hooks/hooks.json").read_text()
        )
        commands = [
            h["command"] for entry in plugin_hooks["hooks"]["PreToolUse"] for h in entry["hooks"]
        ]
        assert any("admission_issue_edit.py" in c for c in commands)

    def test_fallback_lifecycle_settings_wire_the_guard(self, tmp_path: Path):
        target = tmp_path / "p"
        scaffold(target, fallback_preset(), fallback_variables(), strict=True)
        settings = json.loads((target / ".agents" / "settings.json").read_text())
        commands = [
            h["command"] for entry in settings["hooks"]["PreToolUse"] for h in entry["hooks"]
        ]
        assert any("admission_issue_edit.py" in c for c in commands)
        assert (target / ".agents" / "hooks" / "admission_issue_edit.py").is_file()
