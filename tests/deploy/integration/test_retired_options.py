"""ADR-035: what a removed option does to a new scaffold, and to a project that recorded it."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from project_init.__main__ import main
from project_init.upgrade import _CONFIG_REL, read_scaffold_record

_VARIABLES = re.compile(r"^(  variables: )(.*)$", re.MULTILINE)
_PRESET = re.compile(r"^(  preset: ).*$", re.MULTILINE)
# What an older Yard recorded for a project that had everything on.
_OLD = {
    "agents": "claude,gemini,codex,cursor,antigravity,amp,junie",
    "amp": "true",
    "antigravity": "true",
    "cursor": "true",
    "junie": "true",
    "multi_agent": "true",
    "other_agents": "true",
    "cloud_oidc": "true",
    "deploy_container": "true",
    "deploy_enabled": "true",
    "deploy_fly": "true",
    "deploy_k8s": "",
    "deploy_registry": "",
    "deploy_target": "fly",
    "governance": "true",
    "graphify": "true",
    "iac": "opentofu",
    "iac_enabled": "true",
    "memory_stack": "obsidian-graphify-rag",
    "memory_tier": "3",
    "multi_model": "true",
    "observability": "true",
    "obsidian": "true",
    "rag": "true",
}


def _scaffold(target: Path, *extra: str) -> Path:
    argv = [str(target), "--non-interactive", "--name", "old", "--description", "d"]
    assert main([*argv, "--language", "python", "--preset", "auto", *extra]) == 0
    return target


def _record(target: Path, preset: str, values: dict[str, str]) -> None:
    """Make *target*'s scaffold record the one an older version would have written."""
    config = target / _CONFIG_REL
    text = config.read_text()
    found = _VARIABLES.search(text)
    assert found
    recorded = json.loads(found.group(2)) | values
    line = found.group(1) + json.dumps(recorded, sort_keys=True)
    text = text[: found.start()] + line + text[found.end() :]
    config.write_text(_PRESET.sub(rf"\g<1>{preset}", text, count=1))


@pytest.mark.parametrize("preset", ["governed", "obsidian-only", "obsidian-graphify"])
def test_a_record_with_every_retired_option_upgrades_clean(tmp_path: Path, preset: str, capsys):
    target = _scaffold(tmp_path / "p", "--agents", "codex")
    _record(target, preset, _OLD)
    capsys.readouterr()

    assert main(["upgrade", str(target), "--apply"]) == 0
    said = capsys.readouterr().err
    for name in ("AI governance", "observability", "multi-model", "OpenTofu", "fly", "cursor"):
        assert name in said, name
    assert "no longer blocks in cursor, antigravity" in said

    recorded_preset, variables, _manifest, _migrated = read_scaffold_record(target)
    assert recorded_preset == "auto"
    assert variables["agents"] == "claude,codex"
    assert variables["multi_agent"] == variables["other_agents"] == "true"
    assert (variables["memory_stack"], variables["memory_tier"]) == ("auto", "0")
    assert variables["deploy_target"] == "none"
    for gone in ("governance", "graphify", "iac", "obsidian", "cursor", "deploy_fly"):
        assert gone not in variables, gone

    # The record is clean now, so the next run has nothing to say and nothing to do.
    capsys.readouterr()
    assert main(["upgrade", str(target)]) == 0
    again = capsys.readouterr()
    assert "No drift" in again.out
    assert "no longer" not in again.err


def test_a_lone_retired_surface_leaves_a_claude_only_project(tmp_path: Path, capsys):
    target = _scaffold(tmp_path / "p")
    _record(target, "auto", {"agents": "claude,cursor", "cursor": "true", "other_agents": "true"})
    _preset, variables, _manifest, _migrated = read_scaffold_record(target)
    assert variables["agents"] == "claude"
    assert variables["multi_agent"] == variables["other_agents"] == ""
    # Without Codex the old adapter is not replaced, so its guard still blocks: no note.
    assert "no longer blocks" not in capsys.readouterr().err


@pytest.mark.parametrize(
    ("agent", "hooks"), [("cursor", ".cursor/hooks.json"), ("antigravity", ".agents/hooks.json")]
)
def test_the_guard_note_names_the_one_hooks_file(tmp_path: Path, agent: str, hooks: str, capsys):
    target = _scaffold(tmp_path / "p", "--agents", "codex")
    _record(target, "auto", {"agents": f"claude,codex,{agent}"})
    capsys.readouterr()
    read_scaffold_record(target)
    said = capsys.readouterr().err
    assert f"no longer blocks in {agent}; delete {hooks}," in said


@pytest.mark.parametrize("recorded", ["cursor", "gemini", "amp,junie"])
def test_a_record_of_retired_agents_only_falls_back_to_claude(tmp_path: Path, recorded: str):
    target = _scaffold(tmp_path / "p")
    _record(target, "auto", {"agents": recorded})
    _preset, variables, _manifest, _migrated = read_scaffold_record(target)
    assert variables["agents"] == "claude"


def test_upgrade_keeps_the_files_retired_options_wrote(tmp_path: Path, capsys):
    target = _scaffold(tmp_path / "p")
    _record(target, "governed", _OLD | {"agents": "claude,cursor"})
    kept = {
        ".agents/vault/decisions/mine.md": "a note\n",
        ".agents/governance/SYSTEM_CARD.md": "a card\n",
        ".agents/multi-model/config.json": "{}\n",
        "infrastructure/main.tf": "# mine\n",
        # From before the rename to the naming standard: not moved either.
        "infra/main.tf": "# older\n",
        ".agents/governance/AI_USAGE_POLICY.md": "a policy\n",
        ".agents/scripts/setup_graphify.sh": "#!/bin/sh\n",
    }
    for rel, text in kept.items():
        (target / rel).parent.mkdir(parents=True, exist_ok=True)
        (target / rel).write_text(text)

    assert main(["upgrade", str(target), "--apply"]) == 0
    assert {rel: (target / rel).read_text() for rel in kept} == kept
    # The projection Claude reads gets neither the notes nor the cards.
    assert not (target / ".claude" / "vault").exists()
    assert not (target / ".claude" / "governance").exists()


def test_upgrade_reports_a_retired_file_it_once_wrote(tmp_path: Path, capsys):
    target = _scaffold(tmp_path / "p")
    rel = ".agents/scripts/governance-gate.sh"
    (target / rel).write_text("#!/bin/sh\n")
    config = target / _CONFIG_REL
    config.write_text(config.read_text().replace("  manifest: {", f'  manifest: {{"{rel}": "x", '))
    capsys.readouterr()
    assert main(["upgrade", str(target), "--apply"]) == 0
    assert rel in capsys.readouterr().out
    assert (target / rel).is_file()


@pytest.mark.parametrize(
    "flag",
    [
        ["--governance"],
        ["--observability"],
        ["--multi-model"],
        ["--iac", "opentofu"],
        ["--unevaluated-memory-tiers"],
    ],
    ids=lambda f: f[0],
)
def test_a_retired_flag_fails_names_the_decision_and_writes_nothing(
    tmp_path: Path, capsys, flag: list[str]
):
    target = tmp_path / "p"
    with pytest.raises(SystemExit) as stopped:
        main([str(target), "--non-interactive", "--name", "x", "--description", "d", *flag])
    assert stopped.value.code == 2
    said = capsys.readouterr().err
    assert flag[0] in said and "ADR-035" in said
    assert not target.exists()


@pytest.mark.parametrize("target_name", ["fly", "k8s", "registry", "custom"])
def test_a_retired_deploy_target_is_refused(tmp_path: Path, target_name: str):
    argv = [str(tmp_path / "p"), "--non-interactive", "--name", "x", "--description", "d"]
    argv += ["--language", "python", "--delivery", "service", "--deploy", target_name]
    with pytest.raises(SystemExit) as stopped:
        main(argv)
    assert stopped.value.code == 2
    assert not (tmp_path / "p").exists()


def test_retired_flags_are_hidden_from_help(capsys):
    with pytest.raises(SystemExit):
        main(["--help"])
    said = capsys.readouterr().out
    for flag in ("--governance", "--observability", "--multi-model", "--iac", "--unevaluated"):
        assert flag not in said, flag
