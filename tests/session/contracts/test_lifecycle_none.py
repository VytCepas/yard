"""GitHub lifecycle à-la-carte (#476, ADR-021): the lifecycle-free path + the
variable contract + the plugin split.

Byte-identity of the lifecycle-ON scaffold is covered by
test_lifecycle_byte_identity.py. This module covers the NEW behavior: overlay
derivation, the lifecycle/lifecycle_tier/lifecycle_off variable contract across
all three emit paths, the `--lifecycle none` scaffold (no DAG/scripts/workflows/
templates/guard-hooks/lifecycle-skills, valid settings.json, no dangling links),
and the two-plugin split.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from project_init.__main__ import ScaffoldInputs, _build_variables
from project_init.scaffold import load_preset, overlay_layers, scaffold
from project_init.upgrade import _backfill_variables, _migrate_semantic_config
from tests.helpers import make_variables

_REPO_ROOT = Path(__file__).resolve().parents[3]


def _inputs(lifecycle: str, *, no_plugin: bool = False) -> ScaffoldInputs:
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
        no_plugin=no_plugin,
        profile="individual",
        memory="none",
        lifecycle=lifecycle,
    )


# (lifecycle_tier, lifecycle, lifecycle_off) — the rendered-variable contract.
CONTRACT = [
    ("github", "true", ""),
    ("none", "", "true"),
]


class TestLifecycleLayerDerivation:
    def test_overlay_appends_lifecycle_when_on(self):
        # plugin mode: just the lifecycle layer (both modes).
        assert overlay_layers("claude", no_plugin=False, lifecycle=True) == ["lifecycle"]
        # no-plugin: fallback + lifecycle + lifecycle-fallback.
        assert overlay_layers("claude", no_plugin=True, lifecycle=True) == [
            "fallback",
            "lifecycle",
            "lifecycle-fallback",
        ]

    def test_overlay_omits_lifecycle_when_off(self):
        assert overlay_layers("claude", no_plugin=False, lifecycle=False) == []
        assert overlay_layers("claude", no_plugin=True, lifecycle=False) == ["fallback"]

    def test_default_is_off_for_overlay_agnostic_callers(self):
        # Regression guard for the overlay_layers default (mirrors memory).
        assert overlay_layers("claude", no_plugin=False) == []

    def test_lifecycle_precedes_agents(self):
        # base → fallback → lifecycle → lifecycle-fallback → agents.
        assert overlay_layers("claude,codex", no_plugin=True, lifecycle=True) == [
            "fallback",
            "lifecycle",
            "lifecycle-fallback",
            "codex",
        ]


class TestVariableContract:
    """lifecycle/lifecycle_tier/lifecycle_off must be emitted identically by all
    three emit paths so scaffold + upgrade never diverge (PI-189)."""

    @pytest.mark.parametrize("tier,life,off", CONTRACT)
    def test_build_variables(self, tier, life, off):
        v = _build_variables(load_preset("core"), _inputs(tier))
        assert (v["lifecycle_tier"], v["lifecycle"], v["lifecycle_off"]) == (tier, life, off)

    @pytest.mark.parametrize("tier,life,off", CONTRACT)
    def test_backfill_variables(self, tier, life, off):
        v = _backfill_variables({"memory_stack": "none", "lifecycle_tier": tier})
        assert (v["lifecycle_tier"], v["lifecycle"], v["lifecycle_off"]) == (tier, life, off)

    def test_backfill_legacy_record_gains_lifecycle_on(self):
        # A pre-#476 record has no lifecycle field; backfill derives it ON
        # (lifecycle is opt-OUT) so the gated templates re-render unchanged.
        v = _backfill_variables({"memory_stack": "obsidian-only"})
        assert (v["lifecycle_tier"], v["lifecycle"], v["lifecycle_off"]) == ("github", "true", "")

    @pytest.mark.parametrize("tier,life,off", CONTRACT)
    def test_migrate_semantic_config(self, tier, life, off):
        # Pre-record configs predate the lifecycle decomposition (it was always
        # bundled), so the semantic fallback always reconstructs lifecycle ON,
        # regardless of the (lifecycle-agnostic) tier under test here.
        _preset, variables, _manifest = _migrate_semantic_config(["language: python"])
        assert (variables["lifecycle_tier"], variables["lifecycle"]) == ("github", "true")
        assert variables["lifecycle_off"] == ""


class TestLifecycleNoneScaffold:
    """A lifecycle-free scaffold: no DAG/scripts/workflows/templates/guard hooks/
    lifecycle skills, valid settings, no dangling links — quality core intact."""

    @pytest.fixture(autouse=True)
    def _scaffold(self, tmp_path: Path):
        self.target = tmp_path / "p"
        preset = load_preset("core")
        # --no-plugin so the copied hook/skill set is exercised too.
        extra = overlay_layers([], no_plugin=True, memory_stack="none", lifecycle=False)
        preset = {**preset, "layers": [*preset["layers"], *extra]}
        scaffold(
            self.target,
            preset,
            make_variables(
                memory_stack="none", lifecycle_tier="none", plugin_mode="", no_plugin="true"
            ),
            strict=True,
        )

    def test_no_lifecycle_scripts(self):
        scripts = self.target / ".agents" / "scripts"
        for s in (
            "create-issue.sh",
            "start-issue.sh",
            "finish-pr.sh",
            "watch-pr.sh",
            "push-branch.sh",
            "setup-github.sh",
            "promote-review.sh",
            "create-pr-without-issue.sh",
            "push-wiki.sh",
        ):
            assert not (scripts / s).exists(), f"lifecycle script leaked: {s}"
        # Quality + shared-utility scripts stay.
        assert (scripts / "install-hooks.sh").is_file()
        assert (scripts / "gh-host.sh").is_file()

    def test_no_dag_or_guard_hooks(self):
        hooks = self.target / ".agents" / "hooks"
        assert not (hooks / "dag_workflow.py").exists()
        assert not (hooks / "admission-github-command.sh").exists()
        assert not (hooks / "workflow-state-reminder.sh").exists()
        # Quality/safety hooks stay.
        assert (hooks / "prod_guard.py").is_file()
        assert (hooks / "pre-commit-gate.sh").is_file()

    def test_no_lifecycle_workflows_or_templates(self):
        gh = self.target / ".github"
        for w in (
            "board-automation.yml",
            "issue-validation.yml",
            "review-status.yml",
            "validate-pr.yml",
            "project-init-upgrade.yml",
        ):
            assert not (gh / "workflows" / w).exists(), f"lifecycle workflow leaked: {w}"
        assert not (gh / "ISSUE_TEMPLATE").exists()
        assert not (gh / "pull_request_template.md").exists()
        assert not (gh / "copilot-instructions.md").exists()
        # The quality CI workflow stays.
        assert (gh / "workflows" / "ci.yml").is_file()

    def test_no_lifecycle_skills(self):
        skills = self.target / ".agents" / "skills"
        for sk in ("create-issue", "start-task", "github-workflow", "request-review", "audit"):
            assert not (skills / sk).exists(), f"lifecycle skill leaked: {sk}"
        # A general skill stays (plan is the always-rendered base skill).
        assert (skills / "plan" / "SKILL.md").is_file()

    def test_settings_valid_and_no_lifecycle_hooks(self):
        settings = json.loads(
            (self.target / ".agents" / "settings.json").read_text(encoding="utf-8")
        )
        commands = [
            h["command"]
            for entries in settings["hooks"].values()
            for entry in entries
            for h in entry["hooks"]
        ]
        joined = " ".join(commands)
        assert "github_command_guard" not in joined
        assert "admission-github-command" not in joined
        assert "workflow_state_reminder" not in joined
        assert "UserPromptSubmit" not in settings["hooks"]
        # Quality/safety hooks still wired.
        assert any("pre-commit-gate.sh" in c for c in commands)
        assert any("prod_guard.py" in c for c in commands)

    def test_pre_push_keeps_main_block_drops_branch_rule(self):
        pp = (self.target / ".github" / "hooks" / "pre-push").read_text()
        assert "Direct push to main/master is not allowed" in pp  # quality, stays
        assert "lifecycle naming convention" not in pp  # lifecycle rule, gated out
        assert "start-issue.sh" not in pp  # no dangling lifecycle-script reference

    def test_no_dangling_lifecycle_links(self):
        """No markdown link points at a missing lifecycle file."""
        link_re = re.compile(
            r"\]\((?:\./)?(?:\.agents/(?:scripts|hooks)/(?:create-issue|start_issue|finish_pr|"
            r"monitor_pr|push_branch|setup_github|promote_review|create_nojira_pr|push_wiki|"
            r"dag_workflow|github_command_guard|admission-github-command|workflow_state_reminder)"
            r"|\.github/(?:workflows/(?:board-automation|issue-validation|review-status|validate-pr|"
            r"project-init-upgrade)|ISSUE_TEMPLATE|pull_request_template|copilot-instructions))"
        )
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
        assert not offenders, f"dangling lifecycle links in: {offenders}"

    def test_no_dangling_lifecycle_references_in_prose(self):
        """Generated docs/indexes must not point at lifecycle files that the
        lifecycle-free scaffold didn't ship (Codex review, #482). Catches inline
        `code` references, not just markdown links."""
        names = [
            "create-issue.sh",
            "start-issue.sh",
            "create-pr-without-issue.sh",
            "promote-review.sh",
            "watch-pr.sh",
            "finish-pr.sh",
            "push-branch.sh",
            "setup-github.sh",
            "push-wiki.sh",
            "dag_workflow.py",
            "board-automation",
            "issue-validation",
            "review-status",
            "validate-pr",
            "project-init-upgrade",
            "skills/create-issue",
            "skills/start-task",
            "skills/github-workflow",
            "skills/request-review",
        ]
        # `skills/audit` as a whole name: the vendored standard cites `skills/audit-review-fanout`, which is not ours.
        pat = re.compile("|".join([*map(re.escape, names), r"skills/audit(?![\w-])"]))
        # The guard hooks and gh_host carry internal design comments that mention
        # dag_workflow.py / start-issue.sh as examples — not user-facing paths and
        # not present as wired hooks in a lifecycle-off scaffold. Allowed.
        allowed = {
            ".agents/hooks/usage-log.sh",
            ".agents/scripts/gh-host.sh",
            ".claude/hooks/usage-log.sh",
            ".claude/scripts/gh-host.sh",
        }
        offenders = {}
        for p in self.target.rglob("*"):
            if not p.is_file():
                continue
            rel = p.relative_to(self.target).as_posix()
            if rel in allowed:
                continue
            try:
                text = p.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            hits = sorted(set(pat.findall(text)))
            if hits:
                offenders[rel] = hits
        assert not offenders, (
            f"dangling lifecycle references in lifecycle-free scaffold: {offenders}"
        )

    def test_base_layer_intact(self):
        assert (self.target / "AGENTS.md").is_file()
        assert (self.target / ".agents" / "settings.json").is_file()
        assert (self.target / ".agents" / "project-init.md").is_file()


class TestPluginSplit:
    """Plugin mode: the lifecycle plugin is enabled only when the tier is on."""

    def _settings(self, tmp_path: Path, lifecycle: str) -> dict:
        target = tmp_path / lifecycle
        preset = load_preset("obsidian-only")
        extra = overlay_layers(
            [], no_plugin=False, memory_stack="obsidian-only", lifecycle=lifecycle == "github"
        )
        preset = {**preset, "layers": [*preset["layers"], *extra]}
        scaffold(target, preset, make_variables(lifecycle_tier=lifecycle), strict=True)
        return json.loads((target / ".agents" / "settings.json").read_text(encoding="utf-8"))

    def test_lifecycle_plugin_enabled_when_on(self, tmp_path: Path):
        plugins = self._settings(tmp_path, "github")["enabledPlugins"]
        assert plugins.get("project-init-workflow@project-init") is True
        assert plugins.get("project-init-lifecycle@project-init") is True

    def test_lifecycle_plugin_absent_when_off(self, tmp_path: Path):
        plugins = self._settings(tmp_path, "none")["enabledPlugins"]
        assert plugins.get("project-init-workflow@project-init") is True
        assert "project-init-lifecycle@project-init" not in plugins

    def test_both_plugins_registered_in_marketplace(self):
        mp = json.loads(
            (_REPO_ROOT / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8")
        )
        names = {p["name"] for p in mp["plugins"]}
        assert {"project-init-workflow", "project-init-lifecycle"} <= names
        for entry in mp["plugins"]:
            assert (_REPO_ROOT / entry["source"]).is_dir()

    def test_lifecycle_plugin_carries_lifecycle_hooks_and_skills(self):
        root = _REPO_ROOT / "plugins" / "project-init-lifecycle"
        events = set(
            json.loads((root / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]
        )
        assert events == {"PreToolUse", "UserPromptSubmit"}
        for sk in ("create-issue", "start-task", "github-workflow", "request-review", "audit"):
            assert (root / "skills" / sk / "SKILL.md").is_file()
        for hk in ("admission-github-command.sh", "workflow-state-reminder.sh", "dag_workflow.py"):
            assert (root / "hooks" / hk).is_file()

    def test_core_plugin_has_no_lifecycle_hooks(self):
        root = _REPO_ROOT / "plugins" / "project-init-workflow"
        events = set(
            json.loads((root / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]
        )
        assert "UserPromptSubmit" not in events
        assert not (root / "hooks" / "admission-github-command.sh").exists()
        assert not (root / "skills" / "create-issue").exists()


class TestAgentSurfaceLifecycleSkills:
    """PI-537 #5: the per-agent skill layers (codex/antigravity) gate lifecycle
    skills on {{#if lifecycle}}, so `--lifecycle none` drops them from
    `.agents/skills` just as it does from `.agents/skills` — previously they
    leaked, referencing scripts the declined concern never scaffolds."""

    _LIFECYCLE = ("create-issue", "start-task", "github-workflow", "request-review", "audit")

    def _scaffold(self, target: Path, lifecycle: str) -> int:
        from project_init.__main__ import main

        return main(
            [
                str(target),
                "--non-interactive",
                "--preset",
                "core",
                "--name",
                "x",
                "--description",
                "y",
                "--language",
                "python",
                "--lifecycle",
                lifecycle,
                "--agents",
                "claude,codex,antigravity",
            ]
        )

    def test_agents_skills_omit_lifecycle_when_none(self, tmp_path: Path):
        target = tmp_path / "p"
        assert self._scaffold(target, "none") == 0
        skills = target / ".agents" / "skills"
        for sk in self._LIFECYCLE:
            assert not (skills / sk).exists(), f"lifecycle agent skill leaked: {sk}"
        assert (skills / "add-hook" / "SKILL.md").is_file()  # core skill stays

    def test_agents_skills_include_lifecycle_when_github(self, tmp_path: Path):
        target = tmp_path / "p"
        assert self._scaffold(target, "github") == 0
        skills = target / ".agents" / "skills"
        for sk in self._LIFECYCLE:
            assert (skills / sk / "SKILL.md").is_file(), f"lifecycle agent skill missing: {sk}"
