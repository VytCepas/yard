"""Memory backend à-la-carte (#466): the memory-free path + the variable contract.

Byte-identity of the `auto` backend is covered by test_memory_byte_identity.py.
This module covers layer derivation, the memory variable contract across all
three emit paths, the memory-free `core` scaffold, and the default preset.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from project_init.__main__ import ScaffoldInputs, _build_variables, _default_preset_index
from project_init.scaffold import list_presets, load_preset, memory_layers, overlay_layers, scaffold
from project_init.upgrade import _backfill_variables, _migrate_semantic_config
from tests.helpers import make_variables


def _inputs(memory: str) -> ScaffoldInputs:
    return ScaffoldInputs(
        project_name="p",
        project_description="d",
        language="python",
        owner="",
        license_choice="none",
        devcontainer=False,
        mise=False,
        vscode=False,
        agents=["claude"],
        no_plugin=False,
        profile="individual",
        memory=memory,
    )


# (recorded stack, rendered stack, memory, tier). The retired names stay readable:
# the descriptor contract makes them permanent aliases (#466, ADR-035).
CONTRACT = [
    ("none", "none", "", ""),
    ("auto", "auto", "true", "0"),
    ("obsidian", "auto", "true", "0"),
    ("obsidian-only", "auto", "true", "0"),
    ("obsidian-graphify", "auto", "true", "0"),
    ("obsidian-graphify-rag", "auto", "true", "0"),
]


class TestMemoryLayerDerivation:
    def test_memory_layers_mapping(self):
        assert memory_layers("none") == []
        assert memory_layers("auto") == ["auto"]

    def test_default_is_none_for_memory_agnostic_callers(self):
        # agent_layers() and many existing tests rely on the default NOT pulling
        # in memory (regression guard for the overlay_layers default).
        assert overlay_layers("claude", no_plugin=False) == []
        assert overlay_layers("claude,codex", no_plugin=False) == ["codex"]

    def test_memory_layers_precede_fallback_and_agents(self):
        assert overlay_layers("claude,codex", no_plugin=True, memory_stack="auto") == [
            "auto",
            "fallback",
            "codex",
        ]


class TestVariableContract:
    """memory_stack, memory and memory_tier must agree across all three paths."""

    @pytest.mark.parametrize("stack,mem,tier", [("none", "", ""), ("auto", "true", "0")])
    def test_build_variables(self, stack, mem, tier):
        v = _build_variables(load_preset("core"), _inputs(stack))
        assert (v["memory_stack"], v["memory"], v["memory_tier"]) == (stack, mem, tier)

    @pytest.mark.parametrize("recorded,stack,mem,tier", CONTRACT)
    def test_backfill_variables(self, recorded, stack, mem, tier):
        v = _backfill_variables({"memory_stack": recorded})
        assert (v["memory_stack"], v["memory"], v["memory_tier"]) == (stack, mem, tier)

    @pytest.mark.parametrize("recorded,stack,mem,tier", CONTRACT)
    def test_migrate_semantic_config(self, recorded, stack, mem, tier):
        lines = ["language: python", "memory:", f"  stack: {recorded}"]
        preset_name, v, _manifest = _migrate_semantic_config(lines)
        assert (v["memory_stack"], v["memory"], v["memory_tier"]) == (stack, mem, tier)
        # The memory-free stack maps to the `core` preset, NOT load_preset("none").
        assert preset_name == ("core" if stack == "none" else "auto")

    def test_migrate_no_memory_section_is_core(self):
        # A core project renders config.yaml with NO `memory:` block. With the
        # JSON record stripped, the semantic fallback must default to `none`/core
        # — anything else would re-enable memory (Copilot, PR #473).
        preset_name, variables, _manifest = _migrate_semantic_config(["language: python"])
        assert preset_name == "core"
        assert (variables["memory_stack"], variables["memory"]) == ("none", "")


class TestDefaultPresetIndex:
    def test_core_does_not_become_the_enter_default(self):
        presets = list_presets()
        names = [p["name"] for p in presets]
        assert "core" in names
        default = presets[_default_preset_index(presets) - 1]
        assert default["name"] == "auto"


class TestCoreScaffold:
    """A memory-free scaffold: no memory files, no memory config, no dangling links."""

    @pytest.fixture(autouse=True)
    def _scaffold(self, tmp_path: Path):
        self.target = tmp_path / "p"
        preset = load_preset("core")
        # --no-plugin so the fallback skill set is exercised too.
        extra = overlay_layers([], no_plugin=True, memory_stack="none")
        preset = {**preset, "layers": [*preset["layers"], *extra]}
        scaffold(
            self.target,
            preset,
            make_variables(memory_stack="none", plugin_mode="", no_plugin="true"),
            strict=True,
        )

    def test_no_memory_dir(self):
        assert not (self.target / ".agents" / "memory").exists()

    def test_no_memory_specific_docs(self):
        assert not (self.target / ".agents" / "docs" / "guides" / "using-memory.md").exists()
        assert not (self.target / "docs" / "decisions" / "memory-stack.md").exists()
        # the rest of docs/decisions is still there
        assert (self.target / "docs" / "decisions" / "mcp-choices.md").is_file()

    def test_config_has_no_memory_block(self):
        cfg = (self.target / ".agents" / "config.yaml").read_text()
        assert "memory:" not in cfg
        assert "mcps:" in cfg  # the block that followed the memory block survives

    def test_gitignore_has_no_memory_lines(self):
        gi = (self.target / ".gitignore").read_text()
        assert ".agents/memory" not in gi

    def test_no_dangling_memory_links(self):
        """No markdown link points at a missing .agents/memory path."""
        link_re = re.compile(r"\]\((?:\./)?\.agents/memory\b")
        offenders = []
        for p in self.target.rglob("*"):
            if not p.is_file():
                continue
            try:
                text = p.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            if link_re.search(text):
                offenders.append(p.relative_to(self.target).as_posix())
        assert not offenders, f"dangling memory links in: {offenders}"

    def test_base_layer_intact(self):
        assert (self.target / "AGENTS.md").is_file()
        assert (self.target / ".agents" / "settings.json").is_file()
        assert (self.target / ".agents" / "skills" / "plan" / "SKILL.md").is_file()
