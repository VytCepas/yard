"""PI-526: a skill that depends on a concern must be gated by it.

``save-memory`` depends on agent memory (``.agents/memory/``). The rendered skill
catalog advertises it only when memory is on, while its *body* always carries a
presence check, so the static plugin copy (which cannot be ``{{#if}}``-gated) is
still safe.
"""

from __future__ import annotations

from pathlib import Path

from project_init.scaffold import load_preset, overlay_layers, scaffold
from tests.helpers import make_variables


def _scaffold_no_plugin(tmp_path: Path, stack: str) -> Path:
    """Scaffold a --no-plugin project at memory tier *stack* (none/auto/...)."""
    base = load_preset("core")
    extra = overlay_layers([], no_plugin=True, memory_stack=stack, lifecycle=True)
    preset = {**base, "layers": [*base["layers"], *extra]}
    variables = make_variables(memory_stack=stack, plugin_mode="", no_plugin="true")
    target = tmp_path / "proj"
    scaffold(target, preset, variables)
    return target


def _read(target: Path, rel: str) -> str:
    return (target / rel).read_text()


class TestMemoryGating:
    def test_save_memory_not_advertised_without_memory(self, tmp_path: Path):
        target = _scaffold_no_plugin(tmp_path, "none")
        index = _read(target, ".agents/skills/index.md")
        assert "save-memory" not in index

    def test_save_memory_advertised_with_memory(self, tmp_path: Path):
        target = _scaffold_no_plugin(tmp_path, "auto")
        index = _read(target, ".agents/skills/index.md")
        assert "save-memory" in index


class TestDefensiveBodies:
    """The plugin copy ships unconditionally and cannot be {{#if}}-gated, so each
    body must self-guard regardless of tier."""

    def test_save_memory_body_guards_missing_dir(self, tmp_path: Path):
        target = _scaffold_no_plugin(tmp_path, "none")
        body = _read(target, ".agents/skills/save-memory/SKILL.md")
        assert ".agents/memory/` does not exist" in body
