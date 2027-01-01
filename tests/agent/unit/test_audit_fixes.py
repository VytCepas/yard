"""Regression tests for the 2026-07 audit fixes.

Covers the source-level fixes that don't fit an existing focused module:
the pre-#466 memory_stack upgrade backfill, preset [vars] reaching the render
context.
"""

from __future__ import annotations

import pytest

from project_init import scaffold as sc
from project_init.upgrade import (
    _backfill_variables,
    _memory_stack_from_flags,
)


class TestMemoryStackBackfill:
    """A record written before memory_stack existed (#466) must reconstruct the
    stack from its gate flags AND backfill the stack name itself — else
    config.yaml's `stack: {{memory_stack}}` survives the strict re-render."""

    @pytest.mark.parametrize(
        ("flags", "expected"),
        [
            ({"graphify": "true", "obsidian": "true"}, "auto"),
            ({"obsidian": "true"}, "auto"),
            ({"memory": "true"}, "auto"),
            # `memory` recorded-but-empty = explicit core (memory declined) —
            # must stay "none", never resurrect a memory folder.
            ({"memory": ""}, "none"),
            ({}, "auto"),  # no memory signal at all → pre-#466 floor
        ],
    )
    def test_stack_from_flags(self, flags, expected):
        assert _memory_stack_from_flags(flags) == expected

    def test_backfill_sets_memory_stack_for_graphify_record(self):
        # Pre-#466 obsidian-graphify record: graphify gate but no memory_stack.
        out = _backfill_variables({"language": "python", "graphify": "true", "obsidian": "true"})
        assert out["memory_stack"] == "auto"
        assert out["memory_tier"] == "0"
        assert "graphify" not in out
        assert "obsidian" not in out

    def test_backfill_preserves_recorded_stack(self):
        out = _backfill_variables({"language": "go", "memory_stack": "auto", "memory": "true"})
        assert out["memory_stack"] == "auto"
        assert out["memory_tier"] == "0"

    def test_backfill_strips_owner_at_prefix_from_license_holder(self):
        # PI-181 parity: the CODEOWNERS "@" must not leak into LICENSE copyright.
        out = _backfill_variables({"project_owner": "@acme/team"})
        assert out["license_holder"] == "acme/team"


class TestPresetVarsReachRender:
    """Preset [vars] (#252) must actually reach the render context (previously a
    no-op): fill empty resolved values, add preset-only keys, coerce to str, and
    never override an explicit (non-empty) value."""

    def test_fills_empty_and_adds_keys(self):
        preset = {"layers": ["base"], "vars": {"project_owner": "@acme", "custom": 7}}
        merged = sc._apply_preset_vars({"project_owner": "", "project_name": "p"}, preset)
        assert merged["project_owner"] == "@acme"  # filled empty
        assert merged["custom"] == "7"  # added + coerced to str

    def test_explicit_value_wins(self):
        preset = {"layers": ["base"], "vars": {"project_owner": "@acme"}}
        merged = sc._apply_preset_vars({"project_owner": "@explicit"}, preset)
        assert merged["project_owner"] == "@explicit"

    def test_no_vars_returns_input_unchanged(self):
        variables = {"project_name": "p"}
        assert sc._apply_preset_vars(variables, {"layers": ["base"]}) is variables

    def test_bool_false_does_not_enable_a_gate(self):
        # str(False) == "False" is truthy and would ENABLE the gate — a TOML
        # false must coerce to "" (off), true to "true".
        preset = {"layers": ["base"], "vars": {"house_docs": False, "house_lint": True}}
        merged = sc._apply_preset_vars({"house_docs": "", "house_lint": ""}, preset)
        assert merged["house_docs"] == ""
        assert merged["house_lint"] == "true"

    def test_control_keys_never_refill_the_render_context(self):
        # memory_stack/lifecycle configure the CLI/upgrade resolution and are folded
        # into the variables upstream. Merging them here breaks convergence: a preset's
        # `lifecycle = "none"` (a tier name) is a TRUTHY string that would turn
        # every {{#if lifecycle}} block ON (2026-07 review).
        preset = {
            "layers": ["base"],
            "vars": {"lifecycle": "none", "memory_stack": "auto"},
        }
        merged = sc._apply_preset_vars({"lifecycle": "", "memory_stack": "none"}, preset)
        assert merged["lifecycle"] == ""  # tier name never leaks into the gate
        assert merged["memory_stack"] == "none"

    def test_owner_preset_keeps_license_holder_in_step(self):
        # Preset supplies project_owner, no --owner: LICENSE copyright must track
        # CODEOWNERS, not stay the project-name fallback.
        preset = {"layers": ["base"], "vars": {"project_owner": "@acme/team"}}
        merged = sc._apply_preset_vars(
            {"project_owner": "", "license_holder": "myproj", "project_name": "myproj"},
            preset,
        )
        assert merged["project_owner"] == "@acme/team"
        assert merged["license_holder"] == "acme/team"

    def test_explicit_owner_leaves_license_holder_untouched(self):
        # With an explicit --owner, license_holder was already derived from it;
        # a preset project_owner must not override the user's owner or holder.
        preset = {"layers": ["base"], "vars": {"project_owner": "@acme/team"}}
        merged = sc._apply_preset_vars(
            {"project_owner": "@mine", "license_holder": "mine", "project_name": "p"},
            preset,
        )
        assert merged["project_owner"] == "@mine"
        assert merged["license_holder"] == "mine"


class TestRunCommandModuleName:
    """`{project_slug}` in the Python run_command must render an underscore module
    name — `uv run python -m my-app` is an invalid module. The scaffold path and
    both upgrade backfill paths share render_run_command so the kebab form can't
    reappear on `project-init upgrade` (#634 review)."""

    def test_render_underscores_python_module(self):
        from project_init.__main__ import render_run_command

        assert (
            render_run_command("uv run python -m {project_slug}", "my-app")
            == "uv run python -m my_app"
        )

    def test_render_is_noop_for_other_languages(self):
        from project_init.__main__ import render_run_command

        # No {project_slug} placeholder → unchanged (hyphen replacement can't leak).
        assert render_run_command("go run .", "my-app") == "go run ."

    def test_render_empty_slug_falls_back(self):
        from project_init.__main__ import render_run_command

        assert (
            render_run_command("uv run python -m {project_slug}", "") == "uv run python -m my_app"
        )

    def test_upgrade_paths_call_the_shared_renderer(self):
        # Both upgrade backfill sites assign run_command via the shared renderer,
        # so a hyphenated slug can't reintroduce `python -m my-app` on upgrade —
        # and the raw kebab substitution is gone. Asserting the specific
        # assignments (not a total occurrence count) stays robust to unrelated
        # refactors that mention the function elsewhere.
        import inspect

        from project_init import upgrade

        src = inspect.getsource(upgrade)
        assert 'variables["run_command"] = render_run_command(' in src
        assert 'v.setdefault("run_command", render_run_command(' in src
        assert 'run_cmd.replace("{project_slug}"' not in src
