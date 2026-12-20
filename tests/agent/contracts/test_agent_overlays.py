"""PI-137: opt-in multi-agent overlays (Codex, Gemini, Ollama tier)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

import project_init.wizard_prompts as _wiz
from project_init.__main__ import agent_layers, resolve_agents
from project_init.scaffold import load_preset, overlay_layers, scaffold
from tests.helpers import make_variables

_REPO_ROOT = Path(__file__).resolve().parents[3]
_TEMPLATE_SKILLS = _REPO_ROOT / "templates" / "fallback" / "dot_agents" / "skills"
# Lifecycle skills moved to the lifecycle-fallback overlay (#476); agent surfaces
# carry the FULL set (core + lifecycle), synced together.
_LIFECYCLE_FALLBACK_SKILLS = (
    _REPO_ROOT / "templates" / "lifecycle-fallback" / "dot_agents" / "skills"
)
_CODEX_SKILLS = _REPO_ROOT / "templates" / "codex" / "dot_agents" / "skills"
_ANTIGRAVITY_SKILLS = _REPO_ROOT / "templates" / "antigravity" / "dot_agents" / "skills"
_AMP_SKILLS = _REPO_ROOT / "templates" / "amp" / "dot_agents" / "skills"
_JUNIE_SKILLS = _REPO_ROOT / "templates" / "junie" / "dot_junie" / "skills"


_BASE_PLAN = _REPO_ROOT / "templates" / "base" / "dot_agents" / "skills" / "plan" / "SKILL.md.tmpl"
_BASE_VERIFY = (
    _REPO_ROOT / "templates" / "base" / "dot_agents" / "skills" / "verify-feature" / "SKILL.md.tmpl"
)

# Lifecycle skills are shipped into the agent layers gated on {{#if lifecycle}}
# as SKILL.md.tmpl (PI-537 #5) so `--lifecycle none` drops them; core skills
# stay plain SKILL.md. These helpers read either form.
_GATE_PREFIX = "{{#if lifecycle}}"
_GATE_SUFFIX = "{{/if lifecycle}}"


def _agent_skill_names(skills_dir: Path) -> set[str]:
    return {p.parent.name for p in skills_dir.glob("*/SKILL.md")} | {
        p.parent.name for p in skills_dir.glob("*/SKILL.md.tmpl")
    }


def _agent_skill_body(skills_dir: Path, name: str) -> bytes:
    """Canonical SKILL.md bytes for an agent-layer skill, unwrapping any gate."""
    plain = skills_dir / name / "SKILL.md"
    if plain.is_file():
        return plain.read_bytes()
    text = (skills_dir / name / "SKILL.md.tmpl").read_text(encoding="utf-8")
    assert text.startswith(_GATE_PREFIX) and text.endswith(_GATE_SUFFIX), (
        f"{name}: gated agent skill must wrap its body in {{#if lifecycle}}"
    )
    return text[len(_GATE_PREFIX) : -len(_GATE_SUFFIX)].encode("utf-8")


def _canonical_skill_map() -> dict[str, Path]:
    """The full skill set the agent surfaces carry: core (fallback) + lifecycle
    (lifecycle-fallback), synced together by `just sync-plugin` (#476), plus the
    base `plan` skill (PI-491). `plan` is a no-variable SKILL.md.tmpl, so its
    template bytes equal the rendered SKILL.md the surfaces ship."""
    out: dict[str, Path] = {}
    for root in (_TEMPLATE_SKILLS, _LIFECYCLE_FALLBACK_SKILLS):
        for p in root.glob("*/SKILL.md"):
            out[p.parent.name] = p
    out["plan"] = _BASE_PLAN
    out["verify-feature"] = _BASE_VERIFY
    return out


def _scaffold_agents(target: Path, *agent_names: str) -> Path:
    agents = ["claude", *agent_names]
    preset = load_preset("obsidian-only")
    # lifecycle=True so the DAG guard library (dag_workflow.py) is scaffolded —
    # the agent_guard_adapter execs it for the main/master push block (#476).
    extra = overlay_layers(agents, no_plugin=False, lifecycle=True)
    preset = {**preset, "layers": list(preset["layers"]) + extra}
    overrides = {
        "agents": ",".join(agents),
        "codex": "true" if "codex" in agents else "",
        "antigravity": "true" if "antigravity" in agents else "",
        "cursor": "true" if "cursor" in agents else "",
        "amp": "true" if "amp" in agents else "",
        "junie": "true" if "junie" in agents else "",
        "ollama": "true" if "ollama" in agents else "",
        "multi_agent": "true"
        if any(a in agents for a in ("codex", "antigravity", "cursor"))
        else "",
        "other_agents": "true" if len(agents) > 1 else "",
    }
    scaffold(target, preset, make_variables(**overrides), strict=True)
    return target


class TestAgentSelection:
    def test_claude_always_included_and_ordered(self):
        assert resolve_agents("antigravity,codex") == ["claude", "codex", "antigravity"]
        assert resolve_agents("claude") == ["claude"]

    def test_unknown_agent_rejected(self):
        with pytest.raises(ValueError, match="windsurf"):
            resolve_agents("codex,windsurf")

    def test_wizard_reprompts_on_invalid_agents(self, monkeypatch, capsys):
        """An invalid interactive selection must re-prompt, not silently
        fall back to claude-only (PR #167 review)."""
        import project_init.__main__ as cli

        # "3.11" answers the target-Python prompt a python scaffold now asks (#628).
        prompt_answers = iter(["proj", "desc", "python", "3.11", "@owner", "none"])
        ask_answers = iter(["4,10", "4"])
        monkeypatch.setattr(_wiz, "_prompt", lambda *a, **k: next(prompt_answers))
        # ADR-029: open the integrations group so the surface chooser runs and
        # the Prompt.ask iterator feeds it (not the gateway).
        monkeypatch.setattr(_wiz, "_choose_gateway_interactive", lambda pinned: {"integrations"})
        monkeypatch.setattr("rich.prompt.Prompt.ask", lambda *a, **k: next(ask_answers))
        monkeypatch.setattr(_wiz, "_choose_delivery_interactive", lambda language: "prototype")
        monkeypatch.setattr(_wiz, "_choose_iac_interactive", lambda: "none")
        monkeypatch.setattr(_wiz, "_choose_memory_interactive", lambda *a, **k: "obsidian-only")
        monkeypatch.setattr(_wiz, "_choose_lifecycle_interactive", lambda *a, **k: "github")
        # PI-714: a lifecycle-on wizard now asks for review cycles.
        monkeypatch.setattr(_wiz, "_choose_review_cycles_interactive", lambda *a, **k: 2)
        monkeypatch.setattr("rich.prompt.Confirm.ask", lambda *a, **k: False)

        result = cli._gather_inputs_interactive(
            default_name="proj", no_plugin=False, profile="individual"
        )
        assert result.agents == ["claude", "codex"], "valid retry must be honored"
        assert "Invalid selection(s): 10." in capsys.readouterr().out

    def test_only_codex_and_antigravity_contribute_layers(self):
        assert agent_layers(["claude", "codex", "antigravity", "ollama"]) == [
            "codex",
            "antigravity",
        ]
        assert agent_layers(["claude", "ollama"]) == []

    def test_overlay_layers_is_the_single_source(self):
        """PI-189: scaffold and upgrade derive overlay layers from one helper,
        which accepts a list or a comma-string and prepends fallback."""
        from project_init.scaffold import overlay_layers

        assert overlay_layers(["claude", "codex"], no_plugin=False) == ["codex"]
        assert overlay_layers("claude,codex,antigravity", no_plugin=False) == [
            "codex",
            "antigravity",
        ]
        assert overlay_layers(["claude"], no_plugin=True) == ["fallback"]
        assert overlay_layers("claude,antigravity", no_plugin=True) == [
            "fallback",
            "antigravity",
        ]
        assert overlay_layers(["claude", "ollama"], no_plugin=False) == []
        # agent_layers is now a thin delegator to the shared helper.
        assert agent_layers(["claude", "codex"]) == overlay_layers(
            ["claude", "codex"], no_plugin=False
        )


class TestClaudeOnlyDefault:
    def test_no_agent_overlay_files(self, tmp_path: Path):
        target = _scaffold_agents(tmp_path / "p")
        # .agents is now the canonical tree, so it will always exist
        assert (target / ".agents").exists()
        assert not (target / ".codex").exists()
        assert not (target / ".gemini-extension").exists()
        assert not (target / ".agents" / "hooks" / "admission_agent_adapter.py").exists()
        assert not (target / ".agents" / "scripts" / "setup_gemini.sh").exists()


class TestCodexOverlay:
    def test_skills_byte_identical_to_shared_source(self, tmp_path: Path):
        """Plugin-mode scaffolds have no .agents/skills copies — the .agents
        copies are compared against the shared source of truth."""
        target = _scaffold_agents(tmp_path / "p", "codex")
        rendered = sorted((target / ".agents" / "skills").glob("*/SKILL.md"))
        assert rendered, "codex overlay must ship skills"
        canonical = _canonical_skill_map()
        for skill in rendered:
            assert skill.read_bytes() == canonical[skill.parent.name].read_bytes()

    def test_hooks_json_wires_adapter(self, tmp_path: Path):
        target = _scaffold_agents(tmp_path / "p", "codex")
        config = json.loads((target / ".codex" / "hooks.json").read_text())
        (entry,) = config["hooks"]["PreToolUse"]
        command = entry["hooks"][0]["command"]
        assert "admission_agent_adapter.py codex" in command
        assert (target / ".agents" / "hooks" / "admission_agent_adapter.py").is_file()

    def test_adapter_satisfies_scaffolded_ruff_gates(self, tmp_path: Path):
        """Multi-agent Python scaffolds lint .agents/** with S/BLE still active;
        the generated adapter must not fail the first commit/CI run."""
        target = _scaffold_agents(tmp_path / "p", "codex")
        text = (target / ".agents" / "hooks" / "admission_agent_adapter.py").read_text()
        assert "# noqa: S603" in text
        assert "except (OSError, subprocess.SubprocessError, json.JSONDecodeError)" in text


class TestAntigravityOverlay:
    """PI-386: Antigravity is the Google surface — ships .agents/skills (layer) +
    .agents/hooks.json (+ MCP) via surfaces; the dead Gemini-CLI overlay is gone."""

    def test_ships_agents_skills(self, tmp_path: Path):
        target = _scaffold_agents(tmp_path / "p", "antigravity")
        skills = sorted((target / ".agents" / "skills").glob("*/SKILL.md"))
        assert skills, "antigravity overlay must ship .agents/skills"
        canonical = _canonical_skill_map()
        for skill in skills:
            assert skill.read_bytes() == canonical[skill.parent.name].read_bytes()

    def test_emits_hooks(self, tmp_path: Path):
        target = _scaffold_agents(tmp_path / "p", "antigravity")
        config = json.loads((target / ".agents" / "hooks.json").read_text())
        entry = config["safety-gate"]["PreToolUse"][0]
        assert "admission_agent_adapter.py antigravity" in entry["hooks"][0]["command"]

    def test_no_dead_gemini_cli_artifacts(self, tmp_path: Path):
        target = _scaffold_agents(tmp_path / "p", "antigravity")
        assert not (target / ".gemini-extension").exists()
        assert not (target / ".agents" / "scripts" / "setup_gemini.sh").exists()

    def test_scaffolds_agents_md(self, tmp_path: Path):
        target = _scaffold_agents(tmp_path / "p", "antigravity")
        agents_md = target / ".agents" / "AGENTS.md"
        assert agents_md.exists(), ".agents/AGENTS.md must be scaffolded for Antigravity"
        assert "[AGENTS.md](../AGENTS.md)" in agents_md.read_text()


class TestOllamaTier:
    def test_instructions_level_only(self, tmp_path: Path):
        """Ollama adds documentation, never agent-specific wiring."""
        target = _scaffold_agents(tmp_path / "p", "ollama")
        assert (target / ".agents").exists()
        assert not (target / ".codex").exists()
        agents_md = (target / "AGENTS.md").read_text()
        assert "Ollama-based agents" in agents_md


class TestSupportTierDocs:
    def test_caveat_stated_for_any_overlay(self, tmp_path: Path):
        target = _scaffold_agents(tmp_path / "p", "codex", "antigravity")
        agents_md = (target / "AGENTS.md").read_text()
        assert "only the Claude Code path is functionally CI-tested" in agents_md
        onboarding = (
            target / ".agents" / "docs" / "guides" / "developer-onboarding.md"
        ).read_text()
        assert "Multi-agent support tiers" in onboarding
        # PI-384: phone/remote guidance is scaffolded and ties enforcement to
        # local-vs-cloud execution.
        assert "Working from a phone or tablet" in onboarding
        assert "Remote Control" in onboarding
        assert "repo-committed config" in onboarding

    def test_every_selected_surface_named_in_tiers_note(self, tmp_path: Path):
        """2026-07 QA: a user who picked amp/junie/cursor read a tiers paragraph
        that never mentioned them — every selected surface gets its own note."""
        target = _scaffold_agents(tmp_path / "p", "cursor", "amp", "junie")
        agents_md = (target / "AGENTS.md").read_text()
        assert "Cursor:" in agents_md
        assert "Amp:" in agents_md
        assert "Junie:" in agents_md
        # Each note names where its artifacts land.
        assert ".cursor/hooks.json" in agents_md
        assert ".junie/skills/" in agents_md
        # No MCP config is generated (2026-11-26), so none is named.
        assert ".amp/settings.json" not in agents_md
        assert "mcp.json" not in agents_md

    def test_codex_hook_described_as_advisory(self, tmp_path: Path):
        """#430: codex 0.138.0 does not fire project-scoped hooks without an
        enable step, so the rendered instructions must present the Codex hook as
        advisory rather than as enforcing — git + CI are the real boundary."""
        target = _scaffold_agents(tmp_path / "p", "codex")
        agents_md = (target / "AGENTS.md").read_text()
        onboarding = (
            target / ".agents" / "docs" / "guides" / "developer-onboarding.md"
        ).read_text()
        # The Codex hook line must be qualified, not stated as plain enforcement.
        assert "advisory" in agents_md.lower()
        assert "advisory" in onboarding.lower()
        # And it must not claim the guards unconditionally "run via" .codex/hooks.json.
        assert "guards run via `.codex/hooks.json`" not in agents_md
        # #447 review (P2): the prod_guard line must not also assert the guard
        # "always blocks" on the non-Claude surfaces — that contradicts the
        # advisory note for Codex in the same rendered file.
        assert "always blocks" not in agents_md


class TestAmpJunieOverlay:
    """PI-397: Amp and Junie ship a skills layer (no MCP files; see
    tests/agent/unit/test_surfaces.py)."""

    def test_amp_ships_agents_skills(self, tmp_path: Path):
        target = _scaffold_agents(tmp_path / "p", "amp")
        assert sorted((target / ".agents" / "skills").glob("*/SKILL.md")), (
            "amp overlay must ship .agents/skills"
        )

    def test_junie_ships_junie_skills(self, tmp_path: Path):
        target = _scaffold_agents(tmp_path / "p", "junie")
        assert sorted((target / ".junie" / "skills").glob("*/SKILL.md")), (
            "junie overlay must ship .junie/skills"
        )


class TestSyncedCopiesInRepo:
    """The overlay sources are derived files — `just sync-plugin` keeps them
    aligned with templates/base/dot_agents/skills."""

    def test_codex_skill_sources_in_sync(self):
        template = _canonical_skill_map()
        assert set(template) == _agent_skill_names(_CODEX_SKILLS)
        for name, path in template.items():
            assert _agent_skill_body(_CODEX_SKILLS, name) == path.read_bytes(), (
                f"codex skill {name} drifted — run `just sync-plugin`"
            )

    def test_antigravity_skill_sources_in_sync(self):
        template = _canonical_skill_map()
        assert set(template) == _agent_skill_names(_ANTIGRAVITY_SKILLS)
        for name, path in template.items():
            assert _agent_skill_body(_ANTIGRAVITY_SKILLS, name) == path.read_bytes(), (
                f"antigravity skill {name} drifted — run `just sync-plugin`"
            )

    def test_base_plan_shipped_to_every_surface(self):
        """PI-491: the base `plan` skill (the one project-local skill on the
        Claude path) is bundled to every non-Claude surface so the per-surface
        set matches the CAPABILITIES inventory. It is shipped verbatim as a
        rendered SKILL.md, which is only sound while plan carries no variables —
        guard that invariant here so a future `{{var}}` fails loudly."""
        assert "{{" not in _BASE_PLAN.read_text(encoding="utf-8"), (
            "plan gained a variable — it can no longer ship verbatim to surfaces; "
            "render it per-project or drop it from _ship_base_skill"
        )
        for label, skills_dir in (
            ("codex", _CODEX_SKILLS),
            ("antigravity", _ANTIGRAVITY_SKILLS),
            ("amp", _AMP_SKILLS),
            ("junie", _JUNIE_SKILLS),
        ):
            plan = skills_dir / "plan" / "SKILL.md"
            assert plan.is_file(), f"{label} missing the plan skill — run `just sync-plugin`"
            assert plan.read_bytes() == _BASE_PLAN.read_bytes(), (
                f"{label} plan skill drifted — run `just sync-plugin`"
            )

    def test_amp_and_junie_skill_sources_in_sync(self):
        """PI-397: Amp (.agents/skills) and Junie (.junie/skills) carry the same
        canonical SKILL.md set, synced via `just sync-plugin`."""
        template = _canonical_skill_map()
        for label, skills_dir in (("amp", _AMP_SKILLS), ("junie", _JUNIE_SKILLS)):
            assert set(template) == _agent_skill_names(skills_dir), f"{label} skill set drifted"
            for name, path in template.items():
                assert _agent_skill_body(skills_dir, name) == path.read_bytes(), (
                    f"{label} skill {name} drifted — run `just sync-plugin`"
                )


class TestAgentGuardAdapter:
    """PI-385/388: the shared adapter parses each surface's REAL stdin shape and
    translates a dag_workflow deny into that surface's dialect. `git push origin
    main` blocks unconditionally (no redirect script)."""

    def _run_adapter(self, target: Path, dialect: str, command: str) -> dict | None:
        adapter = target / ".agents" / "hooks" / "admission_agent_adapter.py"
        # Each surface sends its own stdin shape (PI-385, confirmed from docs).
        surface_payloads = {
            "cursor": {"command": command},  # beforeShellExecution: top-level
            "antigravity": {"toolCall": {"args": {"CommandLine": command}}},
        }
        payload = json.dumps(surface_payloads.get(dialect, {"tool_input": {"command": command}}))
        proc = subprocess.run(
            [sys.executable, str(adapter), dialect],
            input=payload,
            capture_output=True,
            text=True,
            cwd=target,
        )
        assert proc.returncode == 0, proc.stderr
        return json.loads(proc.stdout) if proc.stdout.strip() else None

    def test_codex_emits_documented_pretooluse_schema(self, tmp_path: Path):
        target = _scaffold_agents(tmp_path / "p", "codex")
        out = self._run_adapter(target, "codex", "git push origin main")
        hso = out["hookSpecificOutput"]
        assert hso["hookEventName"] == "PreToolUse"
        assert hso["permissionDecision"] == "deny"
        assert "main/master" in hso["permissionDecisionReason"]

    def test_cursor_emits_permission_deny(self, tmp_path: Path):
        """PI-385: top-level `command` stdin → `{permission: deny, user_message}`."""
        target = _scaffold_agents(tmp_path / "p", "cursor")
        out = self._run_adapter(target, "cursor", "git push origin main")
        assert out["permission"] == "deny"
        assert "main/master" in out["user_message"]
        assert "main/master" in out["agent_message"]

    def test_antigravity_emits_decision_deny(self, tmp_path: Path):
        """PI-385: `toolCall.args.CommandLine` stdin → `{decision: deny, reason}`."""
        target = _scaffold_agents(tmp_path / "p", "antigravity")
        out = self._run_adapter(target, "antigravity", "git push origin main")
        assert out["decision"] == "deny"
        assert "main/master" in out["reason"]

    def test_innocuous_command_not_blocked(self, tmp_path: Path):
        target = _scaffold_agents(tmp_path / "p", "codex")
        assert self._run_adapter(target, "codex", "ls -la") is None

    def test_malformed_payload_is_fail_open(self, tmp_path: Path):
        """PI-385: non-dict JSON stdin must not crash the hook (stays fail-open)."""
        target = _scaffold_agents(tmp_path / "p", "codex")
        adapter = target / ".agents" / "hooks" / "admission_agent_adapter.py"
        proc = subprocess.run(
            [sys.executable, str(adapter), "codex"],
            input="[]",
            capture_output=True,
            text=True,
            cwd=target,
        )
        assert proc.returncode == 0
        assert proc.stdout.strip() == ""

    def test_rendered_adapter_is_format_clean(self, tmp_path: Path):
        """PI-832: the RENDERED `.py.tmpl` must pass the `just lint` gate it ships.

        `test_shipped_python_templates_are_format_clean` runs `ruff format
        --check` over raw `templates/`, but ruff skips `.tmpl` files (wrong
        extension) — so a `.py.tmpl` that renders to malformed Python slips
        through. `admission_agent_adapter.py.tmpl` did exactly that: its standalone
        closing `{{/if multi_agent}}` carried a trailing newline the working
        sibling `generate-code-map.py.tmpl` omits, so the rendered hook ended in a
        blank line and failed `ruff format --check` on a fresh multi-agent
        scaffold. This checks the rendered output, not the template source.
        """
        target = _scaffold_agents(tmp_path / "p", "codex")
        # Run from the scaffold root, exactly as `just lint` does, so ruff's
        # config discovery finds the *scaffolded* ruff.toml — not this repo's
        # config or ruff's built-in defaults (Copilot review on PR #834).
        result = subprocess.run(
            [sys.executable, "-m", "ruff", "format", "--check", "."],
            cwd=target,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, (
            f"ruff format --check exited {result.returncode}\n{result.stdout}{result.stderr}"
        )

    @pytest.mark.parametrize(
        ("dialect", "decision_key", "reason_key"),
        [
            ("codex", "hookSpecificOutput", "hookSpecificOutput"),
            ("cursor", "permission", "user_message"),
            ("antigravity", "decision", "reason"),
        ],
    )
    def test_prod_guard_blocks_destructive_cross_surface(
        self, tmp_path: Path, dialect: str, decision_key: str, reason_key: str
    ):
        """PI-394: prod_guard fires on EACH non-Claude surface via the adapter
        (autonomous/block). `terraform destroy` is a prod_guard rule, NOT a
        lifecycle rule — so a deny proves prod_guard ran. (Codex review: cover all
        three dialects, not just codex.)"""
        target = _scaffold_agents(tmp_path / "p", dialect)
        assert (target / ".agents" / "hooks" / "prod_guard.py").is_file(), (
            "prod_guard.py must ship to plugin-mode targets so the adapter can run it"
        )
        out = self._run_adapter(target, dialect, "terraform destroy -auto-approve")
        if decision_key == "hookSpecificOutput":  # codex documented shape
            assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
            assert "prod_guard" in out["hookSpecificOutput"]["permissionDecisionReason"]
        else:  # cursor permission:deny / antigravity decision:deny
            assert out[decision_key] == "deny"
            assert "prod_guard" in out[reason_key]
