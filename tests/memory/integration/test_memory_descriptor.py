"""Cross-project memory descriptor (#498, ADR-024).

Every scaffold records a stable `tier` + resolved paths (config.yaml authoritative,
CAPABILITIES.md human surface) so a root orchestrator (#479) can introspect any
child identically.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from project_init.__main__ import main
from project_init.scaffold import load_preset, memory_tier
from project_init.upgrade import _migrate_semantic_config


def _scaffold(target: Path, preset: str) -> None:
    rc = main(
        [
            str(target),
            "--non-interactive",
            "--name",
            "fx",
            "--description",
            "d",
            "--language",
            "python",
            "--preset",
            preset,
        ]
    )
    assert rc == 0


def _memory_block(target: Path) -> str:
    text = (target / ".agents" / "config.yaml").read_text()
    # the memory: block ends at the next top-level key (mcps:)
    return text.partition("\nmemory:")[2].partition("\nmcps:")[0]


class TestMemoryTierDerivation:
    def test_tier_numbers(self):
        assert memory_tier("auto") == "0"
        assert memory_tier("none") == ""  # no descriptor

    @pytest.mark.parametrize(
        "stack", ["obsidian", "obsidian-only", "obsidian-graphify", "obsidian-graphify-rag"]
    )
    def test_a_retired_stack_resolves_to_the_tier_that_ships(self, stack):
        """#958: the descriptor contract guarantees these names forever. A name that
        resolved to nothing rendered a blank `tier:`, which both schemas reject and a
        reader then took for tier 0 with no signal."""
        assert memory_tier(stack) == "0"

    def test_an_unknown_stack_still_has_no_tier(self):
        """Control — this resolves documented aliases, it does not invent tiers.

        Without it, "normalise everything to auto" would pass the test above while
        giving a garbage stack a real-looking tier.
        """
        assert memory_tier("not-a-stack") == ""
        assert memory_tier("") == ""


class TestConfigDescriptor:
    def test_tier_and_path_recorded(self, tmp_path):
        target = tmp_path / "p"
        _scaffold(target, "auto")
        block = _memory_block(target)
        assert "tier: 0" in block
        assert "stack: auto" in block
        assert "memory_path: .agents/memory" in block

    def test_none_has_no_descriptor(self, tmp_path):
        target = tmp_path / "p"
        _scaffold(target, "core")
        assert "\nmemory:" not in (target / ".agents" / "config.yaml").read_text()


class TestCapabilitiesSurface:
    def test_capabilities_memory_section(self, tmp_path):
        target = tmp_path / "p"
        _scaffold(target, "auto")
        caps = (target / ".agents" / "CAPABILITIES.md").read_text()
        section = caps.partition("## Memory")[2].partition("## Skills")[0]
        assert "| Tier | 0 |" in section
        assert "| memory_path | .agents/memory |" in section

    def test_capabilities_none_reports_no_backend(self, tmp_path):
        target = tmp_path / "p"
        _scaffold(target, "core")
        caps = (target / ".agents" / "CAPABILITIES.md").read_text()
        assert "no memory backend" in caps.partition("## Memory")[2].partition("## Skills")[0]


class TestLegacyAliasOnTheUpgradePath:
    """#958 / #964 — the alias is only reachable on the UPGRADE path.

    `concerns.py` and `variables.py` normalise on the scaffold path, so a fresh
    project never carries it. `_migrate_semantic_config` reads the RECORDED
    stack, which is exactly where a legacy spelling lives.
    """

    def test_recorded_alias_yields_a_tier_and_a_loadable_preset(self):
        preset, variables, _ = _migrate_semantic_config(
            ["language: python", "memory:", "  stack: obsidian"]
        )
        assert variables["memory_tier"] == "0", "blank tier"
        assert variables["memory_stack"] == "auto", "alias re-recorded uncanonicalised"
        # #964 rung 1: the stack->preset map passes unknown names through, so an
        # un-normalised alias picked a preset that does not exist and
        # load_preset raised ValueError mid-upgrade.
        assert preset == "auto"
        load_preset(preset)

    def test_absent_memory_block_still_means_core(self):
        """Control — the #466 rule that an absent stack uniquely identifies core."""
        preset, variables, _ = _migrate_semantic_config(["language: python"])
        assert (preset, variables["memory_stack"], variables["memory_tier"]) == (
            "core",
            "none",
            "",
        )


class TestUpgradeRoundTrip:
    def test_descriptor_survives_upgrade(self, tmp_path, capsys):
        target = tmp_path / "p"
        _scaffold(target, "auto")
        capsys.readouterr()
        assert main(["upgrade", str(target)]) == 0
        assert "No drift" in capsys.readouterr().out
        assert "tier: 0" in _memory_block(target)

    def test_record_carries_memory_tier(self, tmp_path):
        from project_init.upgrade import read_scaffold_record

        target = tmp_path / "p"
        _scaffold(target, "auto")
        _preset, variables, _manifest, _migrated = read_scaffold_record(target)
        assert variables["memory_tier"] == "0"


class TestContractVersion:
    """Descriptor contract version (#498, ADR-025): a stable schema version a root
    orchestrator reads, at key path `project.project_init_contract_version` — in
    the always-present `project:` block, deliberately NOT nested in `memory:`, so
    it survives the memory-free `none` case; absent ⇒ v0 (reader)."""

    def test_present_even_for_none_project(self, tmp_path):
        # `core` has no memory backend, but the contract version is top-level —
        # the exact opt-out case a nested version would have missed (Codex review).
        target = tmp_path / "p"
        _scaffold(target, "core")
        text = (target / ".agents" / "config.yaml").read_text()
        assert "project_init_contract_version: 2" in text
        assert "\nmemory:" not in text  # still no memory block

    def test_present_for_memory_project(self, tmp_path):
        target = tmp_path / "p"
        _scaffold(target, "auto")
        assert (
            "project_init_contract_version: 2" in (target / ".agents" / "config.yaml").read_text()
        )

    def test_backfill_fills_absent_and_preserves_present(self):
        """Backward-compat: a pre-field record backfills to current (so strict
        re-render works); an explicit recorded value is preserved (setdefault)."""
        from project_init.upgrade import _backfill_variables

        absent = _backfill_variables({"memory_stack": "auto", "language": "python"})
        assert absent["project_init_contract_version"] == "2"
        present = _backfill_variables(
            {
                "memory_stack": "auto",
                "language": "python",
                "project_init_contract_version": "0",
            }
        )
        assert present["project_init_contract_version"] == "0"

    def test_semantic_migration_preserves_explicit_version(self):
        """A record-less config.yaml that still carries an explicit contract
        version must keep it through migration, not be forced to current (Copilot
        #508 review)."""
        from project_init.upgrade import _migrate_semantic_config

        lines = [
            "project:\n",
            '  name: "x"\n',
            "  project_init_contract_version: 3\n",
            "language: python\n",
            "memory:\n",
            "  stack: obsidian-only\n",
        ]
        _preset, variables, _manifest = _migrate_semantic_config(lines)
        assert variables["project_init_contract_version"] == "3"

    def test_upgrade_injects_visible_line_for_pre_field_project(self, tmp_path, capsys):
        """A project whose visible config predates the field must GAIN the line on
        `upgrade --apply` — config.yaml is not re-rendered, so without targeted
        injection an orchestrator would read the upgraded child as v0 (Codex #508
        P1)."""
        target = tmp_path / "p"
        _scaffold(target, "auto")
        config = target / ".agents" / "config.yaml"
        # Simulate a pre-field project: drop the visible line from the project:
        # block ONLY (above the record marker) — leave the hidden record's
        # variables JSON intact, exactly the state of a pre-field scaffold.
        head, sep, tail = config.read_text().partition("# --- scaffold record")
        head = "\n".join(
            ln for ln in head.splitlines() if "project_init_contract_version" not in ln
        )
        config.write_text(head + "\n" + sep + tail)
        assert (
            "project_init_contract_version"
            not in config.read_text().partition("# --- scaffold record")[0]
        )
        capsys.readouterr()
        assert main(["upgrade", str(target), "--apply"]) == 0
        # The visible project: block (above the record marker) now carries it.
        head = config.read_text().partition("# --- scaffold record")[0]
        assert "project_init_contract_version: 2" in head


class TestUpgradeRefreshesVisiblePluginVersion:
    """projects-orchestrator#212: the visible `project_init_plugin_version` was
    written once and frozen, because upgrade only ADDS visible fields, while the
    scaffold record's copy advanced on every upgrade."""

    @staticmethod
    def _head(config: Path) -> str:
        return config.read_text().partition("# --- scaffold record")[0]

    def test_upgrade_rewrites_a_stale_visible_plugin_version(self, tmp_path, capsys):
        from project_init import __plugin_version__

        target = tmp_path / "p"
        _scaffold(target, "core")
        config = target / ".agents" / "config.yaml"
        head, sep, tail = config.read_text().partition("# --- scaffold record")
        stale = head.replace(
            f"project_init_plugin_version: {__plugin_version__}",
            "project_init_plugin_version: 0.1.0",
        )
        assert stale != head, "fixture did not find the visible line"
        config.write_text(stale + sep + tail)
        capsys.readouterr()
        assert main(["upgrade", str(target), "--apply"]) == 0
        head = self._head(config)
        line = next(ln for ln in head.splitlines() if "project_init_plugin_version:" in ln)
        assert line.split("#")[0].split(":", 1)[1].strip() == __plugin_version__
        # The value only: the explanatory comment survives.
        assert "# plugin payload version (ADR-010)" in line
        # One value in two places: the record's copy agrees.
        assert f'"project_init_plugin_version": "{__plugin_version__}"' in config.read_text()

    def test_a_same_named_key_outside_the_project_block_is_untouched(self, tmp_path, capsys):
        # PR #1019 review: an unscoped first match would hit this key, leave the
        # real field stale, and overwrite user-owned data.
        from project_init import __plugin_version__

        target = tmp_path / "p"
        _scaffold(target, "core")
        config = target / ".agents" / "config.yaml"
        head, sep, tail = config.read_text().partition("# --- scaffold record")
        head = head.replace(
            f"project_init_plugin_version: {__plugin_version__}",
            "project_init_plugin_version: 0.1.0",
        )
        head = "notes:\n  project_init_plugin_version: mine\n" + head
        config.write_text(head + sep + tail)
        capsys.readouterr()
        assert main(["upgrade", str(target), "--apply"]) == 0
        head = self._head(config)
        assert "  project_init_plugin_version: mine\n" in head
        block = head.split("\nproject:\n", 1)[1]
        assert f"project_init_plugin_version: {__plugin_version__}" in block

    def test_the_refresh_finds_a_project_block_that_is_the_last_key(self):
        # PR #1019 review: with no top-level key after `project:`, the block
        # search found nothing and the refresh silently did nothing.
        from project_init.upgrade import _refresh_plugin_version_line

        text = (
            "language: python\n"
            "project:\n"
            "  name: a\n"
            "  project_init_plugin_version: 0.1.0  # plugin payload version (ADR-010)\n"
        )
        out = _refresh_plugin_version_line(text, {"project_init_plugin_version": "9.9.9"})
        assert "  project_init_plugin_version: 9.9.9  # plugin payload version (ADR-010)\n" in out

    def test_upgrade_leaves_other_visible_fields_alone(self, tmp_path, capsys):
        # The control: the rewrite is keyed on this one field. A hand-edited
        # neighbouring value must survive, as it always has.
        target = tmp_path / "p"
        _scaffold(target, "core")
        config = target / ".agents" / "config.yaml"
        head, sep, tail = config.read_text().partition("# --- scaffold record")
        edited = head.replace('description: "d"', 'description: "hand edited"')
        assert edited != head, "fixture did not find the description line"
        config.write_text(edited + sep + tail)
        capsys.readouterr()
        assert main(["upgrade", str(target), "--apply"]) == 0
        assert 'description: "hand edited"' in self._head(config)
