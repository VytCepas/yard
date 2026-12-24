"""PI-1023: the rules that change how code is written load with the session.

``CLAUDE.md`` imports ``AGENTS.md`` and nothing else, so a rule behind a link is never
loaded. Each template is rendered alone through ``scaffold()``, so no other file is written.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from project_init import scaffold as scaffold_mod
from tests.helpers import make_variables

_BASE = Path(scaffold_mod._TEMPLATES_DIR) / "base"
_NOLANG = {"language": "none", "python": "", "justfile": ""}
_COPIED = {"plugin_mode": "", "no_plugin": "true"}
_PLUGIN = {"plugin_mode": "true", "no_plugin": ""}


@pytest.fixture
def render(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    layers = tmp_path / "layers"
    monkeypatch.setattr(scaffold_mod, "_TEMPLATES_DIR", layers)
    monkeypatch.setattr(scaffold_mod, "_emit_generated_files", lambda *a, **k: [])

    def _render(rel: str, **overrides: str) -> str:
        src = layers / "only" / f"{rel}.tmpl"
        src.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(_BASE / f"{rel.replace('.agents/', 'dot_agents/')}.tmpl", src)
        target = tmp_path / "target"
        scaffold_mod.scaffold(target, {"layers": ["only"]}, make_variables(**overrides))
        return (target / rel).read_text(encoding="utf-8")

    return _render


@pytest.mark.parametrize(
    "rule",
    [
        "comment only a non-obvious why",
        "no abstraction before three similar lines",
        "no handling for impossible cases",
        "acceptance tests red",
        "one assertion per test",
    ],
)
def test_agents_md_carries_the_code_rule(render, rule: str) -> None:
    assert rule in render("AGENTS.md").lower()


def test_python_test_conventions_stay_out_of_other_languages(render) -> None:
    assert "one assertion per test" not in render("AGENTS.md", **_NOLANG).lower()


def test_project_init_md_does_not_repeat_the_code_rules(render) -> None:
    text = render(".agents/project-init.md").lower()
    assert "premature abstraction" not in text and "one assertion per test" not in text


def test_never_weaken_a_gate_is_said_once(render) -> None:
    text = render("AGENTS.md").lower()
    assert text.count("weaken a gate") + text.count("loosen the gate") == 1


@pytest.mark.parametrize("mode", [_PLUGIN, _COPIED], ids=["plugin", "no-plugin"])
def test_agents_md_points_at_the_hook_list_instead_of_copying_it(render, mode) -> None:
    section = render("AGENTS.md", **mode).partition("## Claude Code specifics")[2]
    assert "pre_commit_gate" not in section
    assert ".agents/CAPABILITIES.md" in section


def test_hooks_rule_points_at_the_hook_list_instead_of_copying_it(render) -> None:
    text = render(".agents/rules/hooks.md")
    assert "| Hook |" not in text
    assert ".agents/CAPABILITIES.md" in text


@pytest.mark.parametrize("rule", ["no skills directory", "`tail`", "line ranges"])
def test_agents_md_carries_the_rule_for_agents_without_skills(render, rule: str) -> None:
    assert rule in render("AGENTS.md").lower()
