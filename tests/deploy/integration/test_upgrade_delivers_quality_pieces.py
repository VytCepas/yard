"""yard#1162: an upgrade of a repo scaffolded at 1.2.2 / plugin 0.9.x delivers what Yard shipped since.

Fifteen repos recorded project_init_version 1.2.2 and a 0.9.x plugin and had none of the
Stop gate, the Validation task block or a readiness command. This rehearses their upgrade on
a fixture in tmp_path, never on a real repo: a current scaffold is aged back to what such a
repo holds (the pieces removed, the record and the merge base saying 1.2.2 / 0.9.37), and
``upgrade --apply --accept-new all`` must bring every piece back.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest

from project_init.__main__ import main
from project_init.scaffold import _RECORD_MARKER, hash_bytes, payload_digest
from project_init.upgrade import _CONFIG_REL, read_base, read_scaffold_record, write_base

_MANIFEST = re.compile(r"^(  manifest: )(.*)$", re.MULTILINE)
_VARIABLES = re.compile(r"^(  variables: )(.*)$", re.MULTILINE)
_STOP = re.compile(r',\n    "Stop": \[.*?\n    \],\n    "TaskCompleted": \[.*?\n    \]', re.DOTALL)
_READINESS = re.compile(r"\n# the agent-readiness level.*?\nreadiness:\n    [^\n]*\n", re.DOTALL)
_VALIDATION = re.compile(r"## Validation\n.*?(?=\n## |\Z)", re.DOTALL)


def _scaffold(target: Path, *extra: str) -> None:
    args = [str(target), "--preset", "obsidian-only", "--non-interactive", "--name", "fixture"]
    assert main([*args, "--description", "an old repo", "--language", "python", *extra]) == 0


def _age(target: Path, rel: str, pattern: re.Pattern[str], repl: str = "") -> None:
    """Make *rel* the pristine render of an older Yard: on disk, in the manifest and as merge base."""
    path = target / rel
    old, n = pattern.subn(repl, path.read_text(), count=1)
    assert n == 1, f"{rel}: the piece to age away is not where the fixture expects it"
    path.write_text(old)
    base = read_base(target)
    base[rel] = old
    write_base(target, base)
    _edit_record(target, lambda v, m: m.__setitem__(rel, hash_bytes(old.encode())))


def _edit_record(target: Path, mutate) -> None:
    config = target / _CONFIG_REL
    text = config.read_text()
    variables = json.loads(_VARIABLES.search(text).group(2))
    manifest = json.loads(_MANIFEST.search(text).group(2))
    mutate(variables, manifest)
    text = _VARIABLES.sub(lambda m: m.group(1) + json.dumps(variables, sort_keys=True), text, 1)
    text = _MANIFEST.sub(lambda m: m.group(1) + json.dumps(manifest, sort_keys=True), text, 1)
    config.write_text(text)


def _as_released_at_1_2_2(target: Path, *, fallback: bool) -> None:
    if fallback:
        for rel in (".agents/settings.json", ".claude/settings.json"):
            _age(target, rel, _STOP)
        (target / ".agents/hooks/stop-gate.sh").unlink()

        def drop_gate(v: dict, m: dict) -> None:
            m.pop(".agents/hooks/stop-gate.sh")

        _edit_record(target, drop_gate)
        base = read_base(target)
        base.pop(".agents/hooks/stop-gate.sh", None)
        write_base(target, base)
    _age(target, ".agents/templates/task.md", _VALIDATION)
    _age(target, "justfile", _READINESS, "\n")

    def old_versions(v: dict, m: dict) -> None:
        v.update(project_init_version="1.2.2", project_init_plugin_version="0.9.37")
        v.pop("project_init_digest", None)

    _edit_record(target, old_versions)
    config = target / _CONFIG_REL
    head, _, tail = config.read_text().partition(_RECORD_MARKER)
    head = re.sub(r"(?m)^  project_init_digest:.*\n", "", head)
    head = re.sub(r"(?m)^(  project_init_plugin_version: )\S+", r"\g<1>0.9.37", head)
    config.write_text(head + _RECORD_MARKER + tail)


@pytest.mark.parametrize("fallback", [True, False], ids=["no-plugin", "plugin"])
def test_an_old_repo_upgrade_ends_with_the_quality_pieces(tmp_path: Path, fallback: bool) -> None:
    target = tmp_path / "old-repo"
    _scaffold(target, *(["--no-plugin"] if fallback else []))
    _as_released_at_1_2_2(target, fallback=fallback)
    before = read_scaffold_record(target)[1]
    assert (before["project_init_version"], before["project_init_plugin_version"]) == (
        "1.2.2",
        "0.9.37",
    )
    assert "## Validation" not in (target / ".agents/templates/task.md").read_text()
    assert "\nreadiness:" not in (target / "justfile").read_text()

    # The dry run names what an apply would deliver and writes nothing.
    assert main(["upgrade", str(target)]) in (0, 2)
    assert "\nreadiness:" not in (target / "justfile").read_text()

    assert main(["upgrade", str(target), "--apply", "--accept-new", "all"]) == 0

    after = read_scaffold_record(target)[1]
    assert after["project_init_plugin_version"] != "0.9.37"
    assert after["project_init_digest"] == payload_digest()
    assert "## Validation" in (target / ".agents/templates/task.md").read_text()
    assert "\nreadiness:\n" in (target / "justfile").read_text()
    if fallback:
        gate = target / ".agents/hooks/stop-gate.sh"
        assert gate.is_file() and os.access(gate, os.X_OK)
        for rel in (".agents/settings.json", ".claude/settings.json"):
            hooks = json.loads((target / rel).read_text())["hooks"]
            for event in ("Stop", "TaskCompleted"):
                commands = [h["command"] for entry in hooks[event] for h in entry["hooks"]]
                assert any(c.endswith("/.agents/hooks/stop-gate.sh") for c in commands), (
                    rel,
                    event,
                )
    else:
        # Plugin mode: the gate ships in the plugin the record now pins (0.10.7 and later).
        settings = json.loads((target / ".claude/settings.json").read_text())
        assert settings["enabledPlugins"].get("project-init-workflow@project-init") is True
        major, minor, patch = (int(x) for x in after["project_init_plugin_version"].split("."))
        assert (major, minor, patch) >= (0, 10, 7)


def test_the_render_an_upgrade_stages_carries_the_three_pieces() -> None:
    """The same pieces at render level, runnable where a scaffold cannot write `.env.example`."""
    from project_init.scaffold import _TEMPLATES_DIR, _render
    from tests.helpers import make_variables

    variables = make_variables(no_plugin="true", plugin_mode="")
    settings = json.loads(
        _render((_TEMPLATES_DIR / "base/dot_agents/settings.json.tmpl").read_text(), variables)
    )
    for event in ("Stop", "TaskCompleted"):
        commands = [h["command"] for entry in settings["hooks"][event] for h in entry["hooks"]]
        assert any(c.endswith("/.agents/hooks/stop-gate.sh") for c in commands)
    assert (_TEMPLATES_DIR / "fallback/dot_agents/hooks/stop-gate.sh").is_file()
    assert "## Validation" in (_TEMPLATES_DIR / "base/dot_agents/templates/task.md").read_text()
    justfile = _render((_TEMPLATES_DIR / "base/justfile.tmpl").read_text(), variables)
    assert "\nreadiness:\n    sh -c 'if command -v project-init" in justfile
