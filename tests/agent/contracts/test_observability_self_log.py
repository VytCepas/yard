"""ADR-019 / #406: guarded hook self-log (usage-log.sh + prod_guard.py).

Shipped-always-dormant: the helper and the five always-on shell hooks carry the
self-log, but it no-ops unless the overlay marker (.agents/observability/)
exists. Asserts: marker gating in both directions, JSON validity, the
never-reads-stdin invariant, every hook wiring (fallback + plugin copies), and
that prod_guard logs while STILL blocking a destructive command (regression).
"""

from __future__ import annotations

import json
import shlex
import subprocess
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[3]
_FALLBACK_HOOKS = _REPO_ROOT / "templates" / "fallback" / "dot_agents" / "hooks"
_PLUGIN_HOOKS = _REPO_ROOT / "plugins" / "project-init-workflow" / "hooks"
# The lifecycle guard hooks moved to the lifecycle-fallback overlay + the
# project-init-lifecycle plugin (#476).
_LIFECYCLE_FALLBACK_HOOKS = _REPO_ROOT / "templates" / "lifecycle-fallback" / "dot_agents" / "hooks"
_LIFECYCLE_PLUGIN_HOOKS = _REPO_ROOT / "plugins" / "project-init-lifecycle" / "hooks"
_LIFECYCLE_HOOK_NAMES = {"admission-github-command.sh", "workflow-state-reminder.sh"}
_HELPER = _FALLBACK_HOOKS / "usage-log.sh"
_PROD_GUARD = _REPO_ROOT / "templates" / "base" / "dot_agents" / "hooks" / "prod_guard.py"
_PACKAGE_GUARD = _REPO_ROOT / "templates" / "base" / "dot_agents" / "hooks" / "admission_package.py"
_DAG_GUARD = _REPO_ROOT / "templates" / "lifecycle" / "dot_agents" / "hooks" / "dag_workflow.py"
_USAGE_EVENT_SCHEMA = _REPO_ROOT / "schemas" / "usage-event.schema.json"


def _source_dir(hook: str) -> Path:
    return _LIFECYCLE_FALLBACK_HOOKS if hook in _LIFECYCLE_HOOK_NAMES else _FALLBACK_HOOKS


def _plugin_dir(hook: str) -> Path:
    return _LIFECYCLE_PLUGIN_HOOKS if hook in _LIFECYCLE_HOOK_NAMES else _PLUGIN_HOOKS


# The always-on shell hooks that self-log via usage-log.sh, with the
# (hook, event) each records. admission-github-command.sh is deliberately absent: it
# `exec`s the guard, so it can't see the outcome — dag_workflow.py records the
# event itself with the decision + command (see TestDagGuardSelfLog).
_WIRED_HOOKS = {
    "session-setup.sh": ("session_setup", "SessionStart"),
    "pre-commit-gate.sh": ("pre_commit_gate", "PreToolUse"),
    "post-edit-lint.sh": ("post_edit_lint", "PostToolUse"),
    "workflow-state-reminder.sh": ("workflow_state_reminder", "UserPromptSubmit"),
}


def _call_helper(root: Path, *args: str, stdin: str | None = None) -> subprocess.CompletedProcess:
    """Source the helper and invoke usage_log with CLAUDE_PROJECT_DIR=root."""
    quoted = " ".join(shlex.quote(a) for a in args)
    script = f". {shlex.quote(str(_HELPER))}\nusage_log {quoted}\n"
    return subprocess.run(
        ["bash", "-c", script],
        input=stdin,
        capture_output=True,
        text=True,
        env={"PATH": "/usr/bin:/bin", "CLAUDE_PROJECT_DIR": str(root)},
        cwd=str(root),
        timeout=30,
    )


class TestHelperGating:
    def test_dormant_without_marker(self, tmp_path: Path):
        _call_helper(tmp_path, "session_setup", "SessionStart")
        assert not (tmp_path / ".agents" / "observability" / "usage.jsonl").exists()

    def test_writes_valid_json_with_marker(self, tmp_path: Path):
        (tmp_path / ".agents" / "observability").mkdir(parents=True)
        _call_helper(tmp_path, "session_setup", "SessionStart")
        log = tmp_path / ".agents" / "observability" / "usage.jsonl"
        assert log.is_file()
        rows = [json.loads(line) for line in log.read_text().splitlines() if line.strip()]
        assert len(rows) == 1
        row = rows[0]
        assert row["hook"] == "session_setup"
        assert row["event"] == "SessionStart"
        assert row["project"] == str(tmp_path)
        assert "ts" in row
        # No session env set → the optional field is omitted.
        assert "session" not in row

    def test_session_emitted_when_env_present(self, tmp_path: Path):
        (tmp_path / ".agents" / "observability").mkdir(parents=True)
        script = f'. "{_HELPER}"\nusage_log pre_commit_gate PreToolUse\n'
        subprocess.run(
            ["bash", "-c", script],
            capture_output=True,
            text=True,
            env={
                "PATH": "/usr/bin:/bin",
                "CLAUDE_PROJECT_DIR": str(tmp_path),
                "CLAUDE_SESSION_ID": "sess-42",
            },
            cwd=str(tmp_path),
            timeout=30,
        )
        log = tmp_path / ".agents" / "observability" / "usage.jsonl"
        row = json.loads(log.read_text().splitlines()[0])
        assert row["session"] == "sess-42"

    def test_control_chars_stay_single_valid_json_line(self, tmp_path: Path):
        """A tab/newline in a field must be escaped, not split the JSONL line
        or produce invalid JSON (Copilot review)."""
        (tmp_path / ".agents" / "observability").mkdir(parents=True)
        script = f". {shlex.quote(str(_HELPER))}\nusage_log pre_commit_gate PreToolUse\n"
        subprocess.run(
            ["bash", "-c", script],
            capture_output=True,
            text=True,
            env={
                "PATH": "/usr/bin:/bin",
                "CLAUDE_PROJECT_DIR": str(tmp_path),
                "CLAUDE_SESSION_ID": "ab\tcd\nef",
            },
            cwd=str(tmp_path),
            timeout=30,
        )
        raw = (tmp_path / ".agents" / "observability" / "usage.jsonl").read_text()
        # Exactly one physical line — the embedded newline did not split it.
        assert len([line for line in raw.splitlines() if line.strip()]) == 1
        row = json.loads(raw)  # valid JSON despite the control chars
        assert row["session"] == "ab\tcd\nef"  # round-trips intact

    def test_never_consumes_stdin(self, tmp_path: Path):
        """usage_log must not read stdin — the payload belongs to the real hook
        body. Source it, call it, then `cat`: stdin must still be intact."""
        (tmp_path / ".agents" / "observability").mkdir(parents=True)
        script = (
            f'. "{_HELPER}"\n'
            "usage_log github_command_guard PreToolUse </dev/null\n"
            "cat\n"  # whatever usage_log left on stdin
        )
        result = subprocess.run(
            ["bash", "-c", script],
            input="PAYLOAD_STILL_HERE",
            capture_output=True,
            text=True,
            env={"PATH": "/usr/bin:/bin", "CLAUDE_PROJECT_DIR": str(tmp_path)},
            cwd=str(tmp_path),
            timeout=30,
        )
        assert result.stdout == "PAYLOAD_STILL_HERE"

    def test_governance_fields_and_escaping(self, tmp_path: Path):
        (tmp_path / ".agents" / "observability").mkdir(parents=True)
        decision = "block"
        command = 'echo "hello\nworld" && curl https://user:pass@example.com'
        quoted_decision = shlex.quote(decision)
        quoted_command = shlex.quote(command)
        script = f'. {shlex.quote(str(_HELPER))}\nusage_log pre_commit_gate PreToolUse "" {quoted_decision} {quoted_command}\n'
        subprocess.run(
            ["bash", "-c", script],
            capture_output=True,
            text=True,
            env={"PATH": "/usr/bin:/bin", "CLAUDE_PROJECT_DIR": str(tmp_path)},
            cwd=str(tmp_path),
            timeout=30,
        )
        raw = (tmp_path / ".agents" / "observability" / "usage.jsonl").read_text()
        assert len([line for line in raw.splitlines() if line.strip()]) == 1
        row = json.loads(raw)
        assert row["decision"] == "block"
        # ensure redaction occurred
        assert row["command"] == 'echo "hello\nworld" && curl https://***@example.com'


class TestHookWiring:
    @pytest.mark.parametrize("hook,expected", _WIRED_HOOKS.items())
    def test_fallback_hook_sources_and_calls(self, hook: str, expected: tuple[str, str]):
        text = (_source_dir(hook) / hook).read_text(encoding="utf-8")
        assert "usage-log.sh" in text, f"{hook} does not source the helper"
        name, event = expected
        assert f"usage_log {name} {event}" in text, f"{hook} missing usage_log call"

    @pytest.mark.parametrize("hook", _WIRED_HOOKS)
    def test_plugin_copy_in_sync(self, hook: str):
        """Plugin-mode hooks self-log too — the synced copy must carry the call.

        The lifecycle guard hooks ship in the project-init-lifecycle plugin; the
        rest in project-init-workflow (#476)."""
        plugin = _plugin_dir(hook) / hook
        assert plugin.is_file(), f"{hook} missing from plugin (run just sync-plugin)"
        assert "usage-log.sh" in plugin.read_text(encoding="utf-8")

    def test_helper_synced_to_plugin(self):
        assert (_PLUGIN_HOOKS / "usage-log.sh").is_file()
        assert (_PLUGIN_HOOKS / "usage-log.sh").read_bytes() == _HELPER.read_bytes()

    def test_helper_never_reads_stdin_source(self):
        """No stdin-consuming construct in the helper (cat/read/$(<)/</dev/stdin).

        COMMENTS ARE STRIPPED FIRST. The check is on what the shell executes,
        and prose about the helper is not that: the phrase "read as safe" in a
        comment tripped this as though the helper consumed stdin (PI-946). A
        guard that fires on documentation gets the documentation deleted.
        """
        src = "\n".join(
            line
            for line in _HELPER.read_text(encoding="utf-8").splitlines()
            if not line.lstrip().startswith("#")
        )
        for bad in ("$(cat", "read ", "</dev/stdin", "$(<"):
            assert bad not in src, f"helper appears to read stdin: {bad!r}"


def _run_prod_guard(payload: dict, root: Path) -> tuple[dict | None, Path]:
    result = subprocess.run(
        ["python3", str(_PROD_GUARD)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env={"PATH": "/usr/bin:/bin", "CLAUDE_PROJECT_DIR": str(root)},
        cwd=str(root),
        timeout=30,
    )
    assert result.returncode == 0, "guard must always exit 0 (fail-open)"
    verdict = json.loads(result.stdout) if result.stdout.strip() else None
    return verdict, root / ".agents" / "observability" / "usage.jsonl"


class TestProdGuardSelfLog:
    def test_blocks_destructive_and_logs_with_observability_on(self, tmp_path: Path):
        """Regression: enabling observability must not weaken the guard."""
        (tmp_path / ".agents" / "observability").mkdir(parents=True)
        payload = {
            "tool_input": {"command": "terraform destroy"},
            "permission_mode": "bypassPermissions",
            "cwd": str(tmp_path),
            "session_id": "sess-xyz",
        }
        verdict, log = _run_prod_guard(payload, tmp_path)
        # Still blocks.
        assert verdict["hookSpecificOutput"]["permissionDecision"] == "deny"
        # And logged exactly one prod_guard line carrying the session.
        rows = [json.loads(line) for line in log.read_text().splitlines() if line.strip()]
        assert len(rows) == 1
        assert rows[0]["hook"] == "prod_guard"
        assert rows[0]["session"] == "sess-xyz"

    def test_dormant_without_marker(self, tmp_path: Path):
        payload = {"tool_input": {"command": "ls"}, "cwd": str(tmp_path)}
        _, log = _run_prod_guard(payload, tmp_path)
        assert not log.exists()

    def test_logs_even_when_command_is_safe(self, tmp_path: Path):
        (tmp_path / ".agents" / "observability").mkdir(parents=True)
        payload = {"tool_input": {"command": "ls -la"}, "cwd": str(tmp_path)}
        verdict, log = _run_prod_guard(payload, tmp_path)
        assert verdict is None  # safe command → no verdict
        assert log.is_file()  # but the firing is still recorded


def _run_package_guard(payload: dict, root: Path) -> tuple[dict | None, Path]:
    result = subprocess.run(
        ["python3", str(_PACKAGE_GUARD)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env={"PATH": "/usr/bin:/bin", "CLAUDE_PROJECT_DIR": str(root)},
        cwd=str(root),
        timeout=30,
    )
    assert result.returncode == 0, "guard must always exit 0 (fail-open)"
    verdict = json.loads(result.stdout) if result.stdout.strip() else None
    return verdict, root / ".agents" / "observability" / "usage.jsonl"


class TestPackageGuardSelfLog:
    def test_blocks_destructive_and_logs_with_observability_on(self, tmp_path: Path):
        (tmp_path / ".agents" / "observability").mkdir(parents=True)
        payload = {
            "tool_input": {"command": "npm install totally-nonexistent-package-name-1234"},
            "permission_mode": "bypassPermissions",
            "cwd": str(tmp_path),
            "session_id": "sess-pkg",
        }
        verdict, log = _run_package_guard(payload, tmp_path)
        assert verdict["hookSpecificOutput"]["permissionDecision"] == "deny"
        rows = [json.loads(line) for line in log.read_text().splitlines() if line.strip()]
        assert len(rows) == 1
        assert rows[0]["hook"] == "package_guard"
        assert rows[0]["session"] == "sess-pkg"
        assert rows[0]["decision"] == "block"
        assert rows[0]["command"] == "npm install totally-nonexistent-package-name-1234"

    def test_dormant_without_marker(self, tmp_path: Path):
        payload = {
            "tool_input": {"command": "npm install totally-nonexistent-package-name-1234"},
            "cwd": str(tmp_path),
        }
        _, log = _run_package_guard(payload, tmp_path)
        assert not log.exists()

    def test_logs_even_when_command_is_safe(self, tmp_path: Path):
        (tmp_path / ".agents" / "observability").mkdir(parents=True)
        payload = {"tool_input": {"command": "npm run build"}, "cwd": str(tmp_path)}
        verdict, log = _run_package_guard(payload, tmp_path)
        assert verdict is None  # safe command → no verdict
        assert log.is_file()  # but the firing is still recorded


def _run_dag_guard(payload: dict, root: Path) -> tuple[dict | None, Path]:
    result = subprocess.run(
        ["python3", str(_DAG_GUARD), "guard"],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env={"PATH": "/usr/bin:/bin", "CLAUDE_PROJECT_DIR": str(root)},
        cwd=str(root),
        timeout=30,
    )
    assert result.returncode == 0, "guard must always exit 0 (fail-open)"
    verdict = json.loads(result.stdout) if result.stdout.strip() else None
    return verdict, root / ".agents" / "observability" / "usage.jsonl"


class TestDagGuardSelfLog:
    """WS3: the DAG command guard records its decision + redacted command, so a
    root orchestrator's governance signal isn't `action=unknown`. The shim
    `exec`s the guard, so dag_workflow.py logs the event itself."""

    _BLOCK = "git push origin main"
    _SECRET = "git push https://u:s3cr3t@h/r main"

    def test_blocks_and_logs_decision_and_command(self, tmp_path: Path):
        (tmp_path / ".agents" / "observability").mkdir(parents=True)
        payload = {"tool_input": {"command": self._BLOCK}, "session_id": "sess-dag"}
        verdict, log = _run_dag_guard(payload, tmp_path)
        assert verdict["hookSpecificOutput"]["permissionDecision"] == "deny"  # still blocks
        rows = [json.loads(x) for x in log.read_text().splitlines() if x.strip()]
        assert len(rows) == 1
        assert rows[0]["hook"] == "github_command_guard"
        assert rows[0]["decision"] == "block"
        assert rows[0]["command"] == self._BLOCK
        assert rows[0]["session"] == "sess-dag"

    def test_allowed_command_logs_allow(self, tmp_path: Path):
        (tmp_path / ".agents" / "observability").mkdir(parents=True)
        verdict, log = _run_dag_guard({"tool_input": {"command": "ls -la"}}, tmp_path)
        assert verdict is None
        row = json.loads(log.read_text().splitlines()[0])
        assert row["decision"] == "allow"

    def test_command_is_redacted(self, tmp_path: Path):
        (tmp_path / ".agents" / "observability").mkdir(parents=True)
        _, log = _run_dag_guard({"tool_input": {"command": self._SECRET}}, tmp_path)
        raw = log.read_text()
        assert "s3cr3t" not in raw
        assert "://***@" in raw

    def test_dormant_without_marker(self, tmp_path: Path):
        _, log = _run_dag_guard({"tool_input": {"command": self._BLOCK}}, tmp_path)
        assert not log.exists()

    def test_emitted_line_validates_against_usage_event_schema(self, tmp_path: Path):
        import jsonschema

        (tmp_path / ".agents" / "observability").mkdir(parents=True)
        _run_dag_guard({"tool_input": {"command": self._BLOCK}, "session_id": "s"}, tmp_path)
        _, log2 = _run_dag_guard({"tool_input": {"command": "ls"}}, tmp_path)
        schema = json.loads(_USAGE_EVENT_SCHEMA.read_text())
        for line in log2.read_text().splitlines():
            if line.strip():
                jsonschema.validate(json.loads(line), schema)
