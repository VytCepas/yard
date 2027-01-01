"""PI-137: opt-in multi-agent overlays (Codex, Ollama tier)."""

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
    preset = load_preset("auto")
    # lifecycle=True so the DAG guard library (dag_workflow.py) is scaffolded —
    # the agent_guard_adapter execs it for the main/master push block (#476).
    extra = overlay_layers(agents, no_plugin=False, lifecycle=True)
    preset = {**preset, "layers": list(preset["layers"]) + extra}
    overrides = {
        "agents": ",".join(agents),
        "codex": "true" if "codex" in agents else "",
        "ollama": "true" if "ollama" in agents else "",
        "multi_agent": "true" if "codex" in agents else "",
        "other_agents": "true" if len(agents) > 1 else "",
    }
    scaffold(target, preset, make_variables(**overrides), strict=True)
    return target


class TestAgentSelection:
    def test_claude_always_included_and_ordered(self):
        assert resolve_agents("vscode,codex") == ["claude", "codex", "vscode"]
        assert resolve_agents("claude") == ["claude"]

    @pytest.mark.parametrize("name", ["windsurf", "cursor", "antigravity", "amp", "junie"])
    def test_unknown_or_retired_agent_rejected(self, name: str):
        with pytest.raises(ValueError, match=name):
            resolve_agents(f"codex,{name}")

    def test_wizard_reprompts_on_invalid_agents(self, monkeypatch, capsys):
        """An invalid interactive selection must re-prompt, not silently
        fall back to claude-only (PR #167 review)."""
        import project_init.__main__ as cli

        # "3.11" answers the target-Python prompt a python scaffold now asks (#628).
        prompt_answers = iter(["proj", "desc", "python", "3.11", "@owner", "none"])
        ask_answers = iter(["2,10", "2"])
        monkeypatch.setattr(_wiz, "_prompt", lambda *a, **k: next(prompt_answers))
        # ADR-029: open the integrations group so the surface chooser runs and
        # the Prompt.ask iterator feeds it (not the gateway).
        monkeypatch.setattr(_wiz, "_choose_gateway_interactive", lambda pinned: {"integrations"})
        monkeypatch.setattr("rich.prompt.Prompt.ask", lambda *a, **k: next(ask_answers))
        monkeypatch.setattr(_wiz, "_choose_delivery_interactive", lambda language: "prototype")
        monkeypatch.setattr(_wiz, "_choose_memory_interactive", lambda *a, **k: "auto")
        monkeypatch.setattr(_wiz, "_choose_lifecycle_interactive", lambda *a, **k: "github")
        # PI-714: a lifecycle-on wizard now asks for review cycles.
        monkeypatch.setattr(_wiz, "_choose_review_cycles_interactive", lambda *a, **k: 2)
        monkeypatch.setattr("rich.prompt.Confirm.ask", lambda *a, **k: False)

        result = cli._gather_inputs_interactive(
            default_name="proj", no_plugin=False, profile="individual"
        )
        assert result.agents == ["claude", "codex"], "valid retry must be honored"
        assert "Invalid selection(s): 10." in capsys.readouterr().out

    def test_only_codex_contributes_a_layer(self):
        assert agent_layers(["claude", "codex", "ollama", "vscode"]) == ["codex"]
        assert agent_layers(["claude", "ollama"]) == []

    def test_overlay_layers_is_the_single_source(self):
        """PI-189: scaffold and upgrade derive overlay layers from one helper,
        which accepts a list or a comma-string and prepends fallback."""
        from project_init.scaffold import overlay_layers

        assert overlay_layers(["claude", "codex"], no_plugin=False) == ["codex"]
        assert overlay_layers("claude,codex,vscode", no_plugin=False) == ["codex"]
        assert overlay_layers(["claude"], no_plugin=True) == ["fallback"]
        assert overlay_layers("claude,codex", no_plugin=True) == ["fallback", "codex"]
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
        target = _scaffold_agents(tmp_path / "p", "codex", "ollama")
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

    def test_base_plan_shipped_to_codex(self):
        """PI-491: the base `plan` skill (the one project-local skill on the
        Claude path) is bundled to Codex so its
        set matches the CAPABILITIES inventory. It is shipped verbatim as a
        rendered SKILL.md, which is only sound while plan carries no variables —
        guard that invariant here so a future `{{var}}` fails loudly."""
        assert "{{" not in _BASE_PLAN.read_text(encoding="utf-8"), (
            "plan gained a variable — it can no longer ship verbatim to surfaces; "
            "render it per-project or drop it from _ship_base_skill"
        )
        plan = _CODEX_SKILLS / "plan" / "SKILL.md"
        assert plan.is_file(), "codex misses the plan skill — run `just sync-plugin`"
        assert plan.read_bytes() == _BASE_PLAN.read_bytes(), (
            "codex plan skill drifted — run `just sync-plugin`"
        )


class TestAgentGuardAdapter:
    """PI-385/388: the adapter parses Codex's REAL stdin shape and translates a
    dag_workflow deny into its dialect. `git push origin main` blocks
    unconditionally (no redirect script)."""

    def _run_adapter(self, target: Path, dialect: str, command: str) -> dict | None:
        adapter = target / ".agents" / "hooks" / "admission_agent_adapter.py"
        payload = json.dumps({"tool_input": {"command": command}})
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

    def test_prod_guard_blocks_a_destructive_command(self, tmp_path: Path):
        """PI-394: prod_guard fires through the adapter (autonomous/block).
        `terraform destroy` is a prod_guard rule, NOT a lifecycle rule — so a
        deny proves prod_guard ran."""
        target = _scaffold_agents(tmp_path / "p", "codex")
        assert (target / ".agents" / "hooks" / "prod_guard.py").is_file(), (
            "prod_guard.py must ship to plugin-mode targets so the adapter can run it"
        )
        out = self._run_adapter(target, "codex", "terraform destroy -auto-approve")
        assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
        assert "prod_guard" in out["hookSpecificOutput"]["permissionDecisionReason"]

    @pytest.mark.parametrize("dialect", ["cursor", "antigravity"])
    def test_an_old_surfaces_payload_is_let_through(self, tmp_path: Path, dialect: str):
        """A hooks file an older scaffold left behind still calls the adapter. Its payload
        is not Codex's, so the adapter gives no verdict and the surface runs the command;
        git hooks and CI bind it (ADR-007)."""
        target = _scaffold_agents(tmp_path / "p", "codex")
        command = "terraform destroy -auto-approve"
        payloads = {
            "cursor": {"command": command},
            "antigravity": {"toolCall": {"args": {"CommandLine": command}}},
        }
        adapter = target / ".agents" / "hooks" / "admission_agent_adapter.py"
        done = subprocess.run(
            [sys.executable, str(adapter), dialect],
            input=json.dumps(payloads[dialect]),
            capture_output=True,
            text=True,
            cwd=target,
            check=False,
        )
        assert (done.returncode, done.stdout) == (0, "")
