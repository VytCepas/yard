---
kind: report
owner: @VytCepas
status: unreviewed
---

# Test audit — December 2026

Scope: 234 test files under `tests/`, audited at commit `b90b918` (issue #1118).
Four benchmark test files are left out because they are being removed (#1175).

## Result

- History: 228 clean, 6 weakened.
- Mutation: 68 files mutated. **166 of 234 files were not mutated because they cannot run
  in the author's sandbox**: 164 had tests that failed or errored there (the most common error was a
  refused write of `.env.example` into a scaffolded project; causes were not attributed file by file),
  and 2 skipped every test. The issue's "every suite mutated" criterion is therefore not met.
- The rows below record the state at `b90b918`, before the repairs listed here.

## Repaired with this document

| File | What it missed |
|---|---|
| `check/contracts/test_env_tooling.py` | A rename had changed the Claude Code extension id in two templates and in the assert. All three are restored. |
| `ci/contracts/test_third_party_update_pr.py` | Accepted a script name that no longer exists. |
| `ci/contracts/test_template_pins_match_register.py` | Skipped when the version register was missing. |
| `ci/contracts/test_third_party_pin_contract.py` | Skipped when the version register was missing. |
| `admission/contracts/test_prod_admission_hook_prose_fuzz.py` | Skipped its self-test when `_flows_onward` was missing. |
| `deploy/integration/test_host_install.py` | Skipped on any failed `uv tool install`. |
| `ci/integration/test_rust_lint_scope.py` | Ran its own copy of the lint commands, not the template's. |
| `ci/contracts/test_repo_validate_pr.py` | Ran a hand-copied check, not the workflow. The copy also disagreed with it: a title without a scope on an issue branch passed the copy and fails the workflow. |

## Still open

- `admission/contracts/test_enforcement.py` checks strings only: it stays green when `watch-pr.sh` and
  `setup-github.sh` exit 0 at the top.
- `test_agents_template_sync.py` has no positive control for the shared-set check.
- The 166 files that were not mutated here need a run where they can execute.

## Method

- **CI job**: the `ci.yml` test shard; `nightly.yml` also runs every file in its full run.
- **Seconds**: measured in the author's sandbox, shown only for mutated files.
- **What it guards**: derived by pattern from each file's imports and path literals, not read by a person.
- **History**: `git log --follow` per file, looking for added skips and removed or changed assertions.
  Most clean verdicts were judged by category from condensed diffs. History from before a file split,
  deleted test files and CI-level deselection are not covered.
- **Mutation**: the guarded code is broken and the file is run alone. `green` means the test did not notice
  that change; a second, narrower change was then tried.

## Files

| File | CI job | Seconds | What it guards | History | Mutation result |
|---|---|---|---|---|---|
| `admission/contracts/test_emission_hardening.py` | shard 1/4 | - | imports scaffold, src/project_init, upgrade | clean (cee7583) | mutation: not run here (1 of 17 tests failed or errored) |
| `admission/contracts/test_enforcement.py` | shard 1/4 | 0.00 | paths templates/base/dot_agents/scripts, templates/lifecycle/dot_agents/scripts, docs/development/enforcement-classification.md | clean (b90b918) | mutation: `templates/lifecycle/dot_agents/scripts/watch-pr.sh: exits 0 before doing anything; templates/lifecycle/dot_agents/scripts/setup-github.sh: exits 0 before doing anything` → green; then `templates/lifecycle/dot_agents/scripts/watch-pr.sh: 'admin-merge is refused under hard enforcement' -> 'admin-merging'` → red |
| `admission/contracts/test_enforcement_guide.py` | shard 1/4 | - | imports scaffold | clean (3c621aa) | mutation: not run here (4 of 4 tests failed or errored) |
| `admission/contracts/test_fuzzing.py` | shard 1/4 | - | imports scaffold | clean (c573c23) | mutation: not run here (47 of 47 tests failed or errored) |
| `admission/contracts/test_git_hook_env_scrub.py` | shard 1/4 | 0.04 | no src import or path literal found | clean (c573c23) | mutation: `.githooks/pre-push: exits 0 before doing anything` → green; then `.githooks/pre-push: '-u GIT_DIR' -> ''` → red |
| `admission/contracts/test_hook_portability.py` | shard 1/4 | - | imports scaffold | clean (3c621aa) | mutation: not run here (1 of 12 tests failed or errored) |
| `admission/contracts/test_lifecycle_script_hardening.py` | shard 1/4 | - | imports scaffold; paths templates/lifecycle/dot_agents/scripts, .agents/scripts, templates/fallback/dot_agents/hooks/pre-commit-gate.sh, plugins/project-init-workflow/hooks/pre-commit-gate.sh | clean (bed6c89) | mutation: not run here (2 of 30 tests failed or errored) |
| `admission/contracts/test_no_egress.py` | shard 1/4 | - | imports __main__, scaffold, upgrade | clean (c573c23) | mutation: not run here (7 of 9 tests failed or errored) |
| `admission/contracts/test_package_admission_hook.py` | shard 1/4 | - | imports scaffold; paths plugins/project-init-workflow/hooks/hooks.json, plugins/project-init-workflow/hooks/admission_package.py | clean (3c621aa) | mutation: not run here (16 of 20 tests failed or errored) |
| `admission/contracts/test_portability_hardening.py` | shard 1/4 | - | imports scaffold | clean (3c621aa) | mutation: not run here (4 of 39 tests failed or errored) |
| `admission/contracts/test_pre_edit_issue_admission_hook.py` | shard 1/4 | - | imports scaffold; paths plugins/project-init-lifecycle/hooks/hooks.json | clean (3c621aa) | mutation: not run here (1 of 12 tests failed or errored) |
| `admission/contracts/test_prod_admission_hook.py` | shard 1/4 | - | imports scaffold; paths plugins/project-init-workflow/hooks/hooks.json, .agents/config.yaml, src/main.py, docs/managing-secrets/guide.md | clean (c0993a5) | mutation: not run here (3 of 896 tests failed or errored) |
| `admission/contracts/test_prod_admission_hook_prose_fuzz.py` | shard 1/4 | 15.40 | no src import or path literal found | weakened (0eef909) | mutation: `templates/base/dot_agents/hooks/prod_guard.py: evaluate return None before doing anything` → red |
| `admission/contracts/test_release_age_defaults.py` | shard 1/4 | - | imports scaffold | clean (45170bc) | mutation: not run here (4 of 4 tests failed or errored) |
| `admission/contracts/test_staleness_admission_hooks.py` | shard 1/4 | 0.06 | paths docs/diagrams/**/*.mmd | clean (3c621aa) | mutation: `.agents/hooks/workflow_state_reminder.sh: exits 0 before doing anything` → green; then `.agents/hooks/dag_workflow.py: '"issue.created": [],' -> '"issue.created": [],\n    "probe.added": [],'` → red |
| `admission/integration/test_commit_hook_gates.py` | shard 1/4 | - | imports scaffold | clean (ac38b10) | mutation: not run here (10 of 10 tests failed or errored) |
| `admission/integration/test_hook_output_caps.py` | shard 1/4 | 3.36 | no src import or path literal found | clean (3c621aa) | mutation: `templates/fallback/dot_agents/hooks/post-edit-lint.sh: exits 0 before doing anything; templates/fallback/dot_agents/hooks/pre-commit-gate.sh: exits 0 before doing anything` → red |
| `admission/integration/test_hooks_and_safety.py` | shard 2/4 | - | imports scaffold | clean (f10a5a6) | mutation: not run here (33 of 34 tests failed or errored) |
| `admission/integration/test_no_review_merge.py` | shard 2/4 | - | imports scaffold | clean (3c621aa) | mutation: not run here (4 of 4 tests failed or errored) |
| `admission/integration/test_posture_hardening.py` | shard 2/4 | - | imports __main__ | clean (e359cfb) | mutation: not run here (24 of 24 tests failed or errored) |
| `admission/integration/test_repo_pre_commit_hook.py` | shard 2/4 | 0.05 | no src import or path literal found | clean (c573c23) | mutation: `.githooks/pre-commit: exits 0 before doing anything` → red |
| `admission/integration/test_repo_pre_push_hook.py` | shard 2/4 | 4.62 | no src import or path literal found | clean (86eb7bf) | mutation: `.githooks/pre-push: exits 0 before doing anything` → red |
| `admission/integration/test_review_decision_nudge.py` | shard 2/4 | - | imports scaffold | clean (3c621aa) | mutation: not run here (2 of 2 tests failed or errored) |
| `admission/integration/test_strict_posture.py` | shard 2/4 | - | imports __main__, scaffold, subcommands, upgrade; paths .agents/config.yaml | clean (e359cfb) | mutation: not run here (11 of 24 tests failed or errored) |
| `agent/contracts/test_agent_deduplication.py` | shard 2/4 | - | imports scaffold | clean (3c621aa) | mutation: not run here (2 of 2 tests failed or errored) |
| `agent/contracts/test_agent_overlays.py` | shard 2/4 | - | imports __main__, scaffold, wizard_prompts | clean (73b570f) | mutation: not run here (23 of 32 tests failed or errored) |
| `agent/contracts/test_agents_canonical.py` | shard 2/4 | - | imports scaffold; paths .agents/project-init.md, .agents/docs/README.md, .agents/docs/guides/using-memory.md, .agents/docs/decisions/memory-stack.md | clean (e359cfb) | mutation: not run here (14 of 18 tests failed or errored) |
| `agent/contracts/test_agents_template_sync.py` | shard 2/4 | 0.88 | no src import or path literal found | clean (3c621aa) | mutation: `tools/sync_agents_from_templates.py: check return [] before doing anything` → green; then `.agents/docs/CODE_MAP.md: '#' -> '##'` → red |
| `agent/contracts/test_claude_dir_sync.py` | shard 2/4 | 0.29 | paths .agents/*, .agents/hooks, .claude/hooks | clean (3c621aa) | mutation: `tools/sync_claude_dir.py: sync return [] before doing anything` → red |
| `agent/contracts/test_claude_projection.py` | shard 2/4 | 2.37 | imports scaffold | clean (f69b921) | mutation: `src/project_init/scaffold.py: _generate_claude_projection return None before doing anything` → red |
| `agent/contracts/test_integration_seam.py` | shard 2/4 | - | imports scaffold | clean (c573c23) | mutation: not run here (3 of 3 tests failed or errored) |
| `agent/contracts/test_interpreter_portability.py` | shard 2/4 | - | imports scaffold; paths .agents/scripts/watch-pr.sh | clean (bed6c89) | mutation: not run here (2 of 37 tests failed or errored) |
| `agent/contracts/test_multi_model_overlay.py` | shard 2/4 | - | imports scaffold | clean (bed6c89) | mutation: not run here (14 of 17 tests failed or errored) |
| `agent/contracts/test_no_bytecode_leak.py` | shard 2/4 | - | imports scaffold, src/project_init | clean (c573c23) | mutation: not run here (1 of 2 tests failed or errored) |
| `agent/contracts/test_no_private_tracker_references.py` | shard 2/4 | 0.76 | paths src/project_init/upgrade.py, src/project_init, templates/base/vendor/naming, templates/base/dot_agents/hooks/prod_guard.py | clean (c573c23) | mutation: `src/project_init/upgrade.py: emptied` → red |
| `agent/contracts/test_observability_overlay.py` | shard 2/4 | - | imports __main__, scaffold, upgrade | clean (3c621aa) | mutation: not run here (8 of 11 tests failed or errored) |
| `agent/contracts/test_observability_report.py` | shard 2/4 | - | imports scaffold | clean (3c621aa) | mutation: not run here (11 of 11 tests failed or errored) |
| `agent/contracts/test_observability_self_log.py` | shard 2/4 | - | no src import or path literal found | clean (bed6c89) | mutation: not run here (1 of 27 tests failed or errored) |
| `agent/contracts/test_optional_include_portability.py` | shard 2/4 | 1.36 | no src import or path literal found | clean (3c621aa) | mutation: `templates/fallback/dot_agents/hooks/post-edit-lint.sh: exits 0 before doing anything; templates/fallback/dot_agents/hooks/pre-commit-gate.sh: exits 0 before doing anything` → green; then `templates/fallback/dot_agents/hooks/post-edit-lint.sh: '[ -r "$(dirname "$0")/usage-log.sh" ] &&' -> ''` → red |
| `agent/contracts/test_parity_bundle.py` | shard 2/4 | - | imports scaffold | clean (c573c23) | mutation: not run here (11 of 11 tests failed or errored) |
| `agent/contracts/test_scaffolder_md_deduplication.py` | shard 2/4 | - | imports scaffold | clean (3c621aa) | mutation: not run here (3 of 3 tests failed or errored) |
| `agent/contracts/test_stop_gate.py` | shard 2/4 | - | imports scaffold | clean (216692b) | mutation: not run here (2 of 11 tests failed or errored) |
| `agent/contracts/test_subagent_specs.py` | shard 2/4 | - | imports scaffold; paths .agents/docs/code-map.md, .agents/memory/MEMORY.md, .agents/CAPABILITIES.md | clean (3c621aa) | mutation: not run here (2 of 2 tests failed or errored) |
| `agent/contracts/test_surface_emission.py` | shard 2/4 | - | imports scaffold, src/project_init; paths .agents/hooks.json, .agents/hooks/admission_agent_adapter.py | clean (cee7583) | mutation: not run here (7 of 7 tests failed or errored) |
| `agent/contracts/test_templates.py` | shard 2/4 | - | imports scaffold | clean (f10a5a6) | mutation: not run here (51 of 52 tests failed or errored) |
| `agent/contracts/test_upstream_home_paths.py` | shard 2/4 | 1.27 | paths docs/decisions/0025-agentic-os-root-layer.md, docs/development/agentic-os-root-layer.md, tools/benchmark/harness.py, src/project_init/migration_notes.py | clean (3c621aa) | mutation: `install.sh: exits 0 before doing anything` → green; then `templates/base/AGENTS.md.tmpl: '' -> 'See (a home path the test forbids) → red |
| `agent/contracts/test_vscode_settings.py` | shard 2/4 | - | imports scaffold; paths .agents/settings.local.json, .agents/scheduled_tasks.lock, .agents/vault, .agents/observability/dashboard.html | clean (c573c23) | mutation: not run here (6 of 6 tests failed or errored) |
| `agent/integration/test_audit_recipe.py` | shard 2/4 | - | imports scaffold | clean (d0a63dd) | mutation: not run here (5 of 5 tests failed or errored) |
| `agent/integration/test_cli.py` | shard 2/4 | - | imports __main__, src/project_init | clean (3c621aa) | mutation: not run here (17 of 40 tests failed or errored) |
| `agent/integration/test_code_map.py` | shard 2/4 | - | imports scaffold; paths .agents/scripts/generate-code-map.py | clean (3c621aa) | mutation: not run here (8 of 8 tests failed or errored) |
| `agent/integration/test_gitignore_scaffold.py` | shard 2/4 | - | imports __main__ | clean (cee7583) | mutation: not run here (3 of 3 tests failed or errored) |
| `agent/integration/test_help_has_no_side_effects.py` | shard 2/4 | - | imports __main__ | clean (3c621aa) | mutation: not run here (1 of 1 tests failed or errored) |
| `agent/integration/test_json_output.py` | shard 2/4 | - | imports __main__; paths .agents/vault | clean (c573c23) | mutation: not run here (3 of 7 tests failed or errored) |
| `agent/integration/test_observability.py` | shard 2/4 | - | imports scaffold, upgrade | clean (c573c23) | mutation: not run here (4 of 5 tests failed or errored) |
| `agent/integration/test_overwrite_protection.py` | shard 2/4 | - | imports __main__, scaffold, upgrade; paths docs/*.md | clean (c573c23) | mutation: not run here (22 of 22 tests failed or errored) |
| `agent/integration/test_rag_seam.py` | shard 2/4 | - | imports __main__, scaffold | clean (3c621aa) | mutation: not run here (12 of 14 tests failed or errored) |
| `agent/unit/test_audit_fixes.py` | shard 2/4 | 0.37 | imports __main__, src/project_init, upgrade | clean (cee7583) | mutation: `src/project_init/upgrade.py: _backfill_variables return variables before doing anything` → red |
| `agent/unit/test_presets.py` | shard 2/4 | 0.14 | imports scaffold | clean (c573c23) | mutation: `src/project_init/scaffold.py: list_presets return [] before doing anything` → red |
| `agent/unit/test_presets_inheritance.py` | shard 2/4 | 0.28 | imports __main__, scaffold | clean (c573c23) | mutation: `src/project_init/scaffold.py: _merge_presets return child before doing anything` → red |
| `agent/unit/test_render_nesting.py` | shard 2/4 | 0.19 | imports scaffold | clean (c573c23) | mutation: `src/project_init/scaffold.py: _render return text before doing anything` → red |
| `agent/unit/test_scaffold_inputs.py` | shard 2/4 | - | imports __main__, scaffold, upgrade | clean (cee7583) | mutation: not run here (2 of 11 tests failed or errored) |
| `agent/unit/test_surfaces.py` | shard 2/4 | 0.07 | imports src/project_init; paths .agents/hooks.json | clean (cee7583) | mutation: `src/project_init/surfaces.py: planned_files return {} before doing anything` → red |
| `check/contracts/test_coauthor.py` | shard 2/4 | - | imports __main__, scaffold, upgrade, wizard_prompts | clean (cee7583) | mutation: not run here (10 of 25 tests failed or errored) |
| `check/contracts/test_codeowners.py` | shard 2/4 | 1.01 | paths templates/**/hooks/**, templates/base/dot_agents/hooks/prod_guard.py, tools/host_install.py, plugins/project-init-workflow/hooks/prod_guard.py | clean (7096504) | mutation: `tools/generate_codeowners.py: main return 0 before doing anything` → red |
| `check/contracts/test_env_tooling.py` | shard 2/4 | - | imports scaffold | weakened (f375ca2) | mutation: not run here (16 of 16 tests failed or errored) |
| `check/contracts/test_gate_rows_slug.py` | shard 2/4 | 0.07 | no src import or path literal found | clean (7096504) | mutation: `.agents/ship.conf: 'repo VytCepas/yard' -> 'repo VytCepas/other'` → red |
| `check/contracts/test_native_windows_refusal.py` | shard 2/4 | - | imports scaffold, src/project_init | clean (f69b921) | mutation: not run here (4 of 16 tests failed or errored) |
| `check/integration/test_alerting_head_sync.py` | shard 2/4 | - | imports scaffold | clean (3c621aa) | mutation: not run here (5 of 5 tests failed or errored) |
| `check/integration/test_alerting_ignore_checks.py` | shard 2/4 | - | imports scaffold | clean (3c621aa) | mutation: not run here (8 of 8 tests failed or errored) |
| `check/integration/test_alerting_pr_quiet_frames.py` | shard 2/4 | - | imports scaffold | clean (3c621aa) | mutation: not run here (1 of 1 tests failed or errored) |
| `check/integration/test_concern_add_remove.py` | shard 2/4 | - | imports __main__, concerns, scaffold, upgrade; paths .agents/config.yaml, .agents/governance, .agents/governance/README.md, .agents/memory | clean (3c621aa) | mutation: not run here (35 of 37 tests failed or errored) |
| `check/unit/test_shell_portability.py` | shard 2/4 | - | imports scaffold | clean (3c621aa) | mutation: not run here (1 of 165 tests failed or errored) |
| `ci/contracts/test_agents_tests_and_ci_section.py` | shard 2/4 | - | imports scaffold | clean (c573c23) | mutation: not run here (5 of 5 tests failed or errored) |
| `ci/contracts/test_ci_matrix_per_event.py` | shard 2/4 | - | imports scaffold | clean (c573c23) | mutation: not run here (2 of 2 tests failed or errored) |
| `ci/contracts/test_ci_runs_on.py` | shard 2/4 | - | imports scaffold; paths .agents/scripts/setup-github.sh | clean (3c621aa) | mutation: not run here (16 of 16 tests failed or errored) |
| `ci/contracts/test_contract_schema.py` | shard 2/4 | 0.33 | paths contracts/doc-folders.tsv, contracts/decision-reach.tsv, docs/guides, contracts/fresh-checks.tsv | clean (73b570f) | mutation: `tools/check_contract_schema.py: check return [] before doing anything` → red |
| `ci/contracts/test_coverage_config.py` | shard 2/4 | 0.15 | paths src/project_init | clean (c573c23) | mutation: `.github/workflows/nightly.yml: emptied` → red |
| `ci/contracts/test_docs_renovate.py` | shard 2/4 | - | imports __main__, scaffold, upgrade, wizard_prompts | clean (cee7583) | mutation: not run here (9 of 23 tests failed or errored) |
| `ci/contracts/test_justfile.py` | shard 2/4 | - | imports scaffold | clean (7b0c1ec) | mutation: not run here (44 of 47 tests failed or errored) |
| `ci/contracts/test_justfile_combinations.py` | shard 2/4 | 0.22 | imports scaffold | clean (c573c23) | mutation: `src/project_init/scaffold.py: _render return '' before doing anything` → red |
| `ci/contracts/test_justfile_generated.py` | shard 2/4 | 0.51 | imports scaffold; paths templates/base/vendor/naming/registry/verbs.tsv, tools/generate_justfile.py | clean (d703fbd) | mutation: `tools/generate_justfile.py: main return 0 before doing anything` → green; then `templates/base/justfile.tmpl: 'cargo clippy --all-targets --all-features' -> 'cargo clippy --all-features'` → red |
| `ci/contracts/test_license_scan.py` | shard 2/4 | - | imports scaffold | clean (f10a5a6) | mutation: not run here (25 of 25 tests failed or errored) |
| `ci/contracts/test_plan_done_gate.py` | shard 2/4 | - | imports __main__, scaffold | clean (3c621aa) | mutation: not run here (6 of 6 tests failed or errored) |
| `ci/contracts/test_quality_gate_policy.py` | shard 2/4 | 0.07 | paths docs/development/quality-gates.md | clean (c573c23) | mutation: `docs/development/quality-gates.md: 'required-gates: checks,' -> 'required-gates:'` → red |
| `ci/contracts/test_quality_toolchain.py` | shard 2/4 | - | imports scaffold; paths .agents/**, src/**, .github/workflows/docs.yml | clean (216692b) | mutation: not run here (131 of 132 tests failed or errored) |
| `ci/contracts/test_renovate.py` | shard 2/4 | - | imports scaffold | clean (c573c23) | mutation: not run here (5 of 8 tests failed or errored) |
| `ci/contracts/test_repo_ci_python_matrix.py` | shard 2/4 | 0.14 | no src import or path literal found | clean (c573c23) | mutation: `.github/workflows/nightly.yml: emptied` → red |
| `ci/contracts/test_repo_validate_pr.py` | shard 2/4 | 0.57 | no src import or path literal found | clean (c573c23) | mutation: `.github/workflows/validate-pr.yml: every 'exit 1' -> 'exit 0'` → green |
| `ci/contracts/test_review_gate_current_head.py` | shard 3/4 | - | imports scaffold | clean (c573c23) | mutation: not run here (20 of 20 tests failed or errored) |
| `ci/contracts/test_review_gate_pagination.py` | shard 3/4 | - | imports scaffold | clean (c573c23) | mutation: not run here (3 of 3 tests failed or errored) |
| `ci/contracts/test_scaffold_ruff_gate.py` | shard 3/4 | - | imports scaffold | clean (c573c23) | mutation: not run here (1 of 1 tests failed or errored) |
| `ci/contracts/test_template_pins_match_register.py` | shard 3/4 | 0.24 | imports variables | weakened (6e60a05) | mutation: `templates/base/dot_github/workflows/ci.yml.tmpl: 'df4cb1c069e1874edd31b4311f1884172cec0e10' -> '0000000000000000000000000000000000000000'` → red |
| `ci/contracts/test_third_party_pin_contract.py` | shard 3/4 | 0.60 | no src import or path literal found | weakened (14785de) | mutation: `templates/multi-model/dot_agents/scripts/setup-models.sh: exits 0 before doing anything` → green; then `templates/multi-model/dot_agents/scripts/setup-models.sh: 'CCR_VERSION="2.0.0"' -> 'CCR_VERSION="9.9.9"'` → red |
| `ci/contracts/test_third_party_update_pr.py` | shard 3/4 | 0.05 | paths tools/approve-pending-bump-runs.sh, tools/approve_pending_bump_runs.sh | weakened (c573c23) | mutation: `tools/approve-pending-bump-runs.sh: exits 0 before doing anything` → green; then `.github/workflows/third-party-updates.yml: emptied` → red |
| `ci/contracts/test_workflow_helpers.py` | shard 3/4 | 0.06 | no src import or path literal found | clean (c573c23) | mutation: `tests/workflow.py: job_runs_command return True before doing anything` → red |
| `ci/integration/test_alerting_ci_timeout.py` | shard 3/4 | - | imports scaffold | clean (3c621aa) | mutation: not run here (2 of 2 tests failed or errored) |
| `ci/integration/test_approve_pending_bump_runs.py` | shard 3/4 | 9.55 | no src import or path literal found | clean (c573c23) | mutation: `tools/approve-pending-bump-runs.sh: exits 0 before doing anything` → red |
| `ci/integration/test_baseline_growth_gate.py` | shard 3/4 | 20.66 | paths gates/baseline-growth.sh, .agents/scripts/install-hooks.sh | clean (7b0c1ec) | mutation: `templates/base/gates/baseline-growth.sh: exits 0 before doing anything; templates/base/gates/config-check.sh: exits 0 before doing anything` → red |
| `ci/integration/test_board_type_options.py` | shard 3/4 | - | imports scaffold | clean (e359cfb) | mutation: not run here (12 of 12 tests failed or errored) |
| `ci/integration/test_branch_protection_diagnostic.py` | shard 3/4 | - | imports scaffold | clean (3c621aa) | mutation: not run here (7 of 7 tests failed or errored) |
| `ci/integration/test_checkpoint_skill.py` | shard 3/4 | - | imports scaffold; paths .agents/tmp/checkpoint.md, .agents/skills/index.md, .agents/skills/README.md, .agents/project-init.md | clean (3c621aa) | mutation: not run here (3 of 3 tests failed or errored) |
| `ci/integration/test_dag_workflow.py` | shard 3/4 | - | imports scaffold | clean (bed6c89) | mutation: not run here (4 of 107 tests failed or errored) |
| `ci/integration/test_day_one_gates.py` | shard 3/4 | - | imports scaffold, src/project_init | clean (1443d50) | mutation: not run here (25 of 25 tests failed or errored) |
| `ci/integration/test_doc_shape_gate.py` | shard 3/4 | - | imports __main__; paths gates/doc-check.sh, contracts/fresh-checks.tsv, docs/how-to/index.md, docs/how-to/bare.md | clean (1443d50) | mutation: not run here (16 of 16 tests failed or errored) |
| `ci/integration/test_issue_metadata_workflow.py` | shard 3/4 | - | imports scaffold; paths .agents/scripts/setup-github.sh, .agents/scripts/create-issue.sh | clean (bed6c89) | mutation: not run here (64 of 64 tests failed or errored) |
| `ci/integration/test_local_ci_skill.py` | shard 3/4 | - | imports scaffold; paths .agents/skills/index.md, .agents/skills/README.md, .agents/project-init.md | clean (3c621aa) | mutation: not run here (6 of 6 tests failed or errored) |
| `ci/integration/test_naming_gate.py` | shard 3/4 | - | imports __main__, scaffold, src/project_init, upgrade; paths gates/naming-check.sh, gates/naming.baseline, templates/base/vendor/naming/lint-name.sh, gates/toolchain.baseline | clean (7b0c1ec) | mutation: not run here (22 of 23 tests failed or errored) |
| `ci/integration/test_one_git_path.py` | shard 3/4 | 35.25 | paths templates/base/dot_agents, templates/base/dot_agents/scripts/setup-environment-protection.sh.tmpl, templates/base/dot_github/hooks/pre-commit, templates/base/justfile.tmpl | clean (b90b918) | mutation: `templates/lifecycle/dot_agents/scripts/push-branch.sh: exits 0 before doing anything; templates/lifecycle/dot_agents/scripts/start-issue.sh: exits 0 before doing anything; templates/lifecycle/dot_agents/scripts/watch-pr.sh: exits 0 before doing anything; templates/lifecycle/dot_agents/scripts/finish-pr.sh: exits 0 before doing anything; templates/lifecycle/dot_agents/scripts/promote-review.sh: exits 0 before doing anything` → red |
| `ci/integration/test_quality_gate_lint.py` | shard 3/4 | - | imports scaffold; paths src/** | clean (c573c23) | mutation: not run here (3 of 3 tests failed or errored) |
| `ci/integration/test_register_declared_gate.py` | shard 3/4 | - | imports __main__; paths gates/naming-check.sh | clean (40af81e) | mutation: not run here (4 of 4 tests failed or errored) |
| `ci/integration/test_review_cycles.py` | shard 3/4 | - | imports __main__, scaffold, wizard_prompts | clean (cee7583) | mutation: not run here (13 of 24 tests failed or errored) |
| `ci/integration/test_review_gate.py` | shard 3/4 | - | imports scaffold | clean (e359cfb) | mutation: not run here (15 of 15 tests failed or errored) |
| `ci/integration/test_reviewer_absent.py` | shard 3/4 | - | imports scaffold | clean (3c621aa) | mutation: not run here (4 of 4 tests failed or errored) |
| `ci/integration/test_risk_tier_and_feature_map.py` | shard 3/4 | - | imports scaffold | clean (73b570f) | mutation: not run here (5 of 5 tests failed or errored) |
| `ci/integration/test_rust_lint_scope.py` | shard 3/4 | 4.91 | no src import or path literal found | clean (c573c23) | mutation: `templates/base/justfile.tmpl: 'cargo clippy --all-targets --all-features' -> 'cargo clippy --all-features'` → green; then `templates/base/justfile.tmpl: emptied` → green |
| `ci/integration/test_setup_github_ruleset_idempotent.py` | shard 3/4 | - | imports scaffold | clean (e359cfb) | mutation: not run here (1 of 1 tests failed or errored) |
| `ci/integration/test_shell_lint_gate.py` | shard 3/4 | - | imports scaffold | clean (3c621aa) | mutation: not run here (2 of 2 tests failed or errored) |
| `ci/integration/test_toolchain_gate.py` | shard 3/4 | 8.71 | paths gates/toolchain-check.sh, gates/toolchain.baseline, .agents/config.yaml | clean (1443d50) | mutation: `templates/base/gates/toolchain-check.sh: exits 0 before doing anything; templates/base/gates/toolchain-match.sh: exits 0 before doing anything` → red |
| `ci/integration/test_ts_security_gate.py` | shard 3/4 | - | imports scaffold | clean (c573c23) | mutation: not run here (5 of 5 tests failed or errored) |
| `ci/integration/test_validate_pr_reuse_docs.py` | shard 3/4 | - | imports scaffold | clean (9b4b0d1) | mutation: not run here (11 of 11 tests failed or errored) |
| `ci/integration/test_workflow_lint_gate.py` | shard 3/4 | - | imports scaffold | clean (c573c23) | mutation: not run here (1 of 2 tests failed or errored) |
| `ci/integration/test_workflow_state_reminder.py` | shard 3/4 | - | imports scaffold | clean (3c621aa) | mutation: not run here (8 of 8 tests failed or errored) |
| `ci/unit/test_ci_block_backfill.py` | shard 3/4 | 0.09 | imports scaffold, upgrade | clean (c573c23) | mutation: `src/project_init/upgrade.py: _ensure_ci_block return text before doing anything` → red |
| `ci/unit/test_third_party_updates.py` | shard 3/4 | 0.68 | paths tools/check-third-party-updates.py, tools/sync_plugin.py | clean (c573c23) | mutation: `tools/check-third-party-updates.py: main return 0 before doing anything` → red |
| `context/contracts/test_context_budget.py` | shard 3/4 | - | imports scaffold | clean (73b570f) | mutation: not run here (12 of 16 tests failed or errored) |
| `context/contracts/test_tool_output_compressor.py` | shard 3/4 | - | imports scaffold; paths src/foo.py | clean (c573c23) | mutation: not run here (11 of 12 tests failed or errored) |
| `context/integration/test_token_efficiency_skill.py` | shard 3/4 | - | imports scaffold | clean (3c621aa) | mutation: not run here (4 of 4 tests failed or errored) |
| `context/unit/test_command_variables.py` | shard 3/4 | - | imports scaffold | clean (c573c23) | mutation: not run here (4 of 7 tests failed or errored) |
| `deploy/contracts/test_console_scripts.py` | shard 3/4 | 0.05 | imports cli_parser | clean (871a93d) | mutation: `src/project_init/cli_parser.py: _prog return 'project-init' before doing anything` → red |
| `deploy/contracts/test_deploy_identity.py` | shard 3/4 | - | imports __main__, scaffold, schema, upgrade | clean (cee7583) | mutation: not run here (4 of 16 tests failed or errored) |
| `deploy/contracts/test_deploy_overlay.py` | shard 3/4 | - | imports __main__, scaffold | clean (3c621aa) | mutation: not run here (13 of 16 tests failed or errored) |
| `deploy/contracts/test_dockerfile_lint.py` | shard 3/4 | - | imports scaffold | clean (c573c23) | mutation: not run here (18 of 18 tests failed or errored) |
| `deploy/contracts/test_dockerfile_runtime_image.py` | shard 3/4 | - | imports scaffold | clean (c573c23) | mutation: not run here (18 of 19 tests failed or errored) |
| `deploy/contracts/test_iac_overlay.py` | shard 3/4 | - | imports __main__, scaffold | clean (3c621aa) | mutation: not run here (7 of 10 tests failed or errored) |
| `deploy/contracts/test_image_scan.py` | shard 3/4 | - | imports scaffold | clean (c573c23) | mutation: not run here (11 of 11 tests failed or errored) |
| `deploy/contracts/test_library_release.py` | shard 3/4 | - | imports scaffold | clean (c573c23) | mutation: not run here (6 of 6 tests failed or errored) |
| `deploy/contracts/test_marketplace_source.py` | shard 3/4 | - | imports scaffold, src/project_init, upgrade; paths plugins/project-init-workflow/.claude-plugin/plugin.json | clean (c573c23) | mutation: not run here (3 of 8 tests failed or errored) |
| `deploy/contracts/test_plugin_marketplace.py` | shard 3/4 | - | imports scaffold; paths plugins/*/.agents-plugin | clean (216692b) | mutation: not run here (2 of 24 tests failed or errored) |
| `deploy/contracts/test_python_version_set.py` | shard 3/4 | 0.03 | imports __main__; paths templates/base/dot_github/workflows/ci.yml.tmpl | clean (c573c23) | mutation: `templates/base/dot_github/workflows/ci.yml.tmpl: 'KNOWN = ["3.11",' -> 'KNOWN = ['` → red |
| `deploy/contracts/test_release_engineering.py` | shard 3/4 | 0.49 | no src import or path literal found | clean (c573c23) | mutation: `install.sh: exits 0 before doing anything` → green; then `.github/workflows/release.yml: emptied` → red |
| `deploy/contracts/test_sbom.py` | shard 3/4 | - | imports scaffold | clean (c573c23) | mutation: not run here (22 of 22 tests failed or errored) |
| `deploy/contracts/test_skill_double_install.py` | shard 3/4 | - | imports scaffold | clean (3c621aa) | mutation: not run here (2 of 3 tests failed or errored) |
| `deploy/contracts/test_upgrade_pr_workflow.py` | shard 3/4 | - | imports scaffold; paths .github/workflows/project-init-upgrade.yml | clean (c573c23) | mutation: not run here (7 of 7 tests failed or errored) |
| `deploy/integration/test_compose_interoperability.py` | shard 3/4 | - | imports scaffold; paths docs/prd.md, docs/architecture.md, .agents/config.yaml | clean (3c621aa) | mutation: not run here (10 of 10 tests failed or errored) |
| `deploy/integration/test_host_install.py` | shard 3/4 | 258.08 | paths src/project_init, tools/host_install.py, src/project_init/__init__.py, src/project_init/cli.py | weakened (d18f1cd) | mutation: `tools/host_install.py: main return 0 before doing anything` → red |
| `deploy/integration/test_install_script.py` | shard 3/4 | - | paths templates/base/dot_agents/hooks/prod_guard.py, src/project_init, src/project_init/scaffold.py, templates/secret.local | clean (c0993a5) | mutation: not run here (11 of 50 tests failed or errored) |
| `deploy/integration/test_new_kit.py` | shard 3/4 | - | imports __main__, src/project_init; paths .agents/extra-checks.md | clean (339ce14) | mutation: not run here (8 of 16 tests failed or errored) |
| `deploy/integration/test_python_baseline.py` | shard 3/4 | - | imports upgrade, variables | clean (c573c23) | mutation: not run here (1 of 7 tests failed or errored) |
| `deploy/integration/test_python_version_pins.py` | shard 3/4 | - | imports __main__, scaffold, upgrade, variables; paths .github/workflows/ci.yml | clean (cee7583) | mutation: not run here (16 of 26 tests failed or errored) |
| `deploy/integration/test_setup_models_installer.py` | shard 3/4 | - | imports scaffold | clean (bed6c89) | mutation: not run here (11 of 11 tests failed or errored) |
| `deploy/integration/test_upgrade.py` | shard 3/4 | - | imports __main__, scaffold, src/project_init, upgrade; paths .agents/memory, .agents/vault, .agents/vault/README.md, .agents/scripts/push-branch.sh | clean (cee7583) | mutation: not run here (81 of 93 tests failed or errored) |
| `deploy/integration/test_upgrade_delivers_quality_pieces.py` | shard 3/4 | - | imports __main__, scaffold, upgrade; paths .agents/settings.json, .claude/settings.json, .agents/hooks/stop-gate.sh, .agents/templates/task.md | clean (59e6b3a) | mutation: not run here (2 of 3 tests failed or errored) |
| `deploy/integration/test_upgrade_diff_color.py` | shard 3/4 | - | imports __main__, upgrade | clean (c573c23) | mutation: not run here (1 of 5 tests failed or errored) |
| `deploy/integration/test_upgrade_edges.py` | shard 3/4 | - | imports __main__, upgrade; paths .agents/config.yaml | clean (3c621aa) | mutation: not run here (12 of 14 tests failed or errored) |
| `deploy/integration/test_upgrade_merge_validity.py` | shard 3/4 | 1.82 | imports scaffold, upgrade; paths .agents/hooks/_py.sh, .agents/hooks/python-resolve.sh, .github/workflows/ci.yml | clean (59e6b3a) | mutation: `src/project_init/upgrade.py: _repair_merge return merged before doing anything; src/project_init/upgrade.py: _merge_problem return None before doing anything` → red |
| `deploy/integration/test_upgrade_renamed_paths.py` | shard 3/4 | - | imports doctor, renames, upgrade; paths .agents/scripts/monitor_pr.sh, .agents/docs/adr/our-decision.md, .agents/hooks/_py.sh, .agents/scripts/watch-pr.sh | clean (3c621aa) | mutation: not run here (every test skipped) |
| `deploy/integration/test_upgrade_rerecorded_edit.py` | shard 3/4 | - | imports __main__, upgrade | clean (c573c23) | mutation: not run here (4 of 4 tests failed or errored) |
| `deploy/smoke/test_packaging.py` | shard 3/4 | - | no src import or path literal found | clean (871a93d) | mutation: not run here (1 of 1 tests failed or errored) |
| `deploy/unit/test_delivered_version.py` | shard 3/4 | 9.69 | imports __main__, scaffold, upgrade; paths templates/lifecycle/dot_github/workflows/project-init-upgrade.yml.tmpl | clean (59e6b3a) | mutation: `src/project_init/scaffold.py: payload_digest return 'x' before doing anything` → red |
| `deploy/unit/test_host_profile.py` | shard 3/4 | 0.37 | imports __main__, host_profile, wizard_prompts | clean (cee7583) | mutation: `src/project_init/host_profile.py: load_box_profile return None before doing anything` → red |
| `deploy/unit/test_stale_install.py` | shard 3/4 | 13.14 | imports scaffold, src/project_init | clean (c573c23) | mutation: `src/project_init/scaffold.py: stale_install return None before doing anything` → red |
| `deploy/unit/test_upgrade_own_commands.py` | shard 3/4 | 0.48 | imports scaffold, upgrade; paths templates/base/dot_github/workflows/ci.yml.tmpl | clean (59e6b3a) | mutation: `src/project_init/upgrade.py: _visible_tooling return {} before doing anything` → red |
| `deploy/unit/test_upgrade_template_files.py` | shard 3/4 | - | imports scaffold, upgrade; paths templates/base, docs/decisions/0001-record-decisions.md.tmpl, docs/decisions, docs/decisions/0001-our-database.md | clean (c0993a5) | mutation: not run here (1 of 14 tests failed or errored) |
| `deploy/unit/test_version_span.py` | shard 3/4 | 0.18 | imports upgrade | clean (c573c23) | mutation: `src/project_init/upgrade.py: _describe_version_span return '' before doing anything` → red |
| `doc/contracts/test_cross_stack_examples.py` | shard 3/4 | - | imports scaffold | clean (3c621aa) | mutation: not run here (10 of 10 tests failed or errored) |
| `doc/integration/test_doctor.py` | shard 4/4 | - | imports __main__, scaffold, src/project_init, upgrade | clean (bed6c89) | mutation: not run here (28 of 28 tests failed or errored) |
| `doc/integration/test_readiness.py` | shard 4/4 | 6.68 | imports __main__, src/project_init | clean (e673f0e) | mutation: `src/project_init/readiness.py: assess return Readiness(root, 4, []) before doing anything` → red |
| `doc/integration/test_readme_examples.py` | shard 4/4 | - | no src import or path literal found | clean (cee7583) | mutation: not run here (1 of 4 tests failed or errored) |
| `doc/unit/test_agents_md_names_only_what_exists.py` | shard 4/4 | 0.32 | imports src/project_init | clean (3c621aa) | mutation: `src/project_init/scaffold.py: _presence_flags return {} before doing anything` → red |
| `doc/unit/test_migration_notes.py` | shard 4/4 | 0.14 | imports migration_notes, scaffold, src/project_init | clean (3c621aa) | mutation: `src/project_init/migration_notes.py: notes_for_span return [] before doing anything` → red |
| `doc/unit/test_readme_skeleton.py` | shard 4/4 | 0.13 | imports src/project_init | clean (3c621aa) | mutation: `templates/base/README.md.tmpl: emptied` → red |
| `eval/contracts/test_scorecard.py` | shard 4/4 | - | imports scaffold | clean (c573c23) | mutation: not run here (11 of 11 tests failed or errored) |
| `eval/integration/test_combination_matrix.py` | shard 4/4 | - | imports __main__ | clean (3c621aa) | mutation: not run here (50 of 50 tests failed or errored) |
| `eval/integration/test_verify_test_strength_skill.py` | shard 4/4 | - | imports scaffold; paths .agents/skills/index.md, .agents/skills/README.md, .agents/project-init.md | clean (3c621aa) | mutation: not run here (3 of 3 tests failed or errored) |
| `lint/contracts/test_claude_rule_scoping.py` | shard 4/4 | - | imports __main__, scaffold, variables | clean (c573c23) | mutation: not run here (5 of 5 tests failed or errored) |
| `lint/contracts/test_language_rules.py` | shard 4/4 | - | imports scaffold | clean (c573c23) | mutation: not run here (7 of 7 tests failed or errored) |
| `lint/contracts/test_post_edit_lint_autofix.py` | shard 4/4 | - | no src import or path literal found | clean (3c621aa) | mutation: not run here (every test skipped) |
| `lint/contracts/test_post_edit_lint_typecheck.py` | shard 4/4 | 9.84 | paths src/foo.py, src/bad.py | clean (3c621aa) | mutation: `templates/fallback/dot_agents/hooks/post-edit-lint.sh: exits 0 before doing anything` → red |
| `lint/contracts/test_rag_rule_gate.py` | shard 4/4 | - | imports scaffold, variables | clean (3c621aa) | mutation: not run here (2 of 3 tests failed or errored) |
| `lint/unit/test_claude_rule_frontmatter.py` | shard 4/4 | 0.24 | imports scaffold; paths docs/**/*.md, src/**/*.ts, src/** | clean (c573c23) | mutation: `src/project_init/scaffold.py: _claude_rule_text return text before doing anything` → red |
| `lint/unit/test_mcps.py` | shard 4/4 | - | imports __main__, wizard_prompts; paths .agents/mcp_config.json | clean (cee7583) | mutation: not run here (8 of 18 tests failed or errored) |
| `lint/unit/test_name_check.py` | shard 4/4 | 0.45 | imports __main__, src/project_init, variables, wizard_prompts | clean (c573c23) | mutation: `src/project_init/naming.py: name_error return None before doing anything` → red |
| `memory/contracts/test_memory_byte_identity.py` | shard 4/4 | - | imports renames, scaffold; paths .agents/CAPABILITIES.md, .agents/memory/README.md, .agents/memory/schema.md, .github/ISSUE_TEMPLATE/bug.yml | clean (b90b918) | mutation: not run here (4 of 4 tests failed or errored) |
| `memory/contracts/test_memory_none.py` | shard 4/4 | - | imports __main__, scaffold, upgrade; paths .agents/vault, .agents/memory | clean (cee7583) | mutation: not run here (7 of 29 tests failed or errored) |
| `memory/contracts/test_memory_tier_default.py` | shard 4/4 | - | imports variables | clean (73b570f) | mutation: not run here (7 of 8 tests failed or errored) |
| `memory/contracts/test_scaffold_graphify.py` | shard 4/4 | - | imports scaffold | clean (3c621aa) | mutation: not run here (6 of 6 tests failed or errored) |
| `memory/contracts/test_scaffold_obsidian.py` | shard 4/4 | - | imports scaffold; paths .agents/scheduled_tasks.lock, .agents/settings.local.json | clean (3c621aa) | mutation: not run here (48 of 48 tests failed or errored) |
| `memory/integration/test_graphify_tightening.py` | shard 4/4 | 5.52 | paths .agents/rules/graphify.md, src/app.py, src/other.py, .agents/config.yaml | clean (3c621aa) | mutation: `templates/graphify/dot_agents/hooks/admission-graphify.sh: exits 0 before doing anything; templates/graphify/dot_agents/hooks/graphify_post_install.py: main return 0 before doing anything` → red |
| `memory/integration/test_memory_backends.py` | shard 4/4 | - | imports __main__, upgrade; paths .agents/memory, .agents/vault, .agents/vault/README.md | clean (3c621aa) | mutation: not run here (12 of 12 tests failed or errored) |
| `memory/integration/test_memory_descriptor.py` | shard 4/4 | - | imports __main__, scaffold, src/project_init, upgrade | clean (c573c23) | mutation: not run here (15 of 24 tests failed or errored) |
| `memory/integration/test_memory_starters.py` | shard 4/4 | - | imports scaffold; paths src/gone.py | clean (bed6c89) | mutation: not run here (37 of 37 tests failed or errored) |
| `policy/contracts/test_agent_rules_table.py` | shard 4/4 | 0.06 | paths templates/base/gates/no-such-gate.sh | clean (9e38a81) | mutation: `templates/base/AGENTS.md.tmpl: emptied` → red |
| `policy/contracts/test_architecture_and_comments.py` | shard 4/4 | - | imports scaffold; paths src/app/domain, src/app/api, src/app/domain/a.py, .agents/layers.toml | clean (9e38a81) | mutation: not run here (1 of 40 tests failed or errored) |
| `policy/contracts/test_capabilities.py` | shard 4/4 | - | imports scaffold, src/project_init; paths .agents/CAPABILITIES.md | clean (73b570f) | mutation: not run here (11 of 12 tests failed or errored) |
| `policy/contracts/test_contract_line_languages.py` | shard 4/4 | - | imports scaffold | clean (c573c23) | mutation: not run here (13 of 13 tests failed or errored) |
| `policy/contracts/test_descriptor_schema.py` | shard 4/4 | - | imports __main__, scaffold, schema, variables; paths .agents/memory | clean (cee7583) | mutation: not run here (24 of 54 tests failed or errored) |
| `policy/contracts/test_enterprise_host.py` | shard 4/4 | - | imports scaffold; paths templates/base/dot_agents/scripts, templates/lifecycle/dot_agents/scripts | clean (3c621aa) | mutation: not run here (1 of 11 tests failed or errored) |
| `policy/contracts/test_governance.py` | shard 4/4 | - | imports __main__, scaffold, upgrade; paths templates/lifecycle/dot_agents/scripts/setup-github.sh, templates/base/dot_github/CODEOWNERS.tmpl, templates/base/dot_agents, templates/base/dot_agents/settings.json.tmpl | clean (59e6b3a) | mutation: not run here (12 of 27 tests failed or errored) |
| `policy/contracts/test_governance_overlay.py` | shard 4/4 | - | imports __main__, scaffold, upgrade, wizard_prompts | clean (cee7583) | mutation: not run here (12 of 20 tests failed or errored) |
| `policy/contracts/test_governance_product.py` | shard 4/4 | - | imports __main__, concerns, migration_notes, scaffold; paths docs/decisions/0018-ai-governance-overlay.md, .agents/governance/ai-declarations.md, .agents/governance/SYSTEM_CARD.md, .agents/governance/NO_AI_SYSTEM.md | clean (cee7583) | mutation: not run here (73 of 84 tests failed or errored) |
| `policy/contracts/test_integrity.py` | shard 4/4 | - | imports __main__, scaffold; paths docs/development/template-system.md, docs/development/testing.md | clean (3c621aa) | mutation: not run here (6 of 12 tests failed or errored) |
| `policy/contracts/test_posture_register.py` | shard 4/4 | - | imports __main__, upgrade | clean (e359cfb) | mutation: not run here (8 of 9 tests failed or errored) |
| `policy/contracts/test_provenance.py` | shard 4/4 | - | imports scaffold | clean (c573c23) | mutation: not run here (7 of 7 tests failed or errored) |
| `policy/contracts/test_stack_quality_checks.py` | shard 4/4 | - | imports scaffold; paths .agents/hooks/from_upgrade.sh, tools/vendor/modules.txt, .agents/tasks/t.md | clean (9e38a81) | mutation: not run here (38 of 38 tests failed or errored) |
| `policy/contracts/test_test_contract.py` | shard 4/4 | - | imports scaffold, upgrade | clean (c573c23) | mutation: not run here (32 of 34 tests failed or errored) |
| `policy/contracts/test_test_contract_checks.py` | shard 4/4 | - | imports scaffold, src/project_init | clean (9e38a81) | mutation: not run here (5 of 38 tests failed or errored) |
| `policy/contracts/test_validation_contract.py` | shard 4/4 | 1.96 | no src import or path literal found | clean (9e38a81) | mutation: `templates/base/dot_agents/scripts/check-test-contract.py.tmpl: main return 0 before doing anything` → red |
| `policy/contracts/test_variable_contract.py` | shard 4/4 | 1.21 | imports __main__, scaffold, upgrade | clean (cee7583) | mutation: `src/project_init/upgrade.py: _backfill_variables return variables before doing anything` → red |
| `policy/integration/test_consent.py` | shard 4/4 | - | imports scaffold, upgrade; paths .agents/config.yaml, .github/workflows/ci.yml, .agents/skills/x/SKILL.md, docs/guides/x.md | clean (c573c23) | mutation: not run here (9 of 12 tests failed or errored) |
| `policy/unit/test_context_marker_backfill.py` | shard 4/4 | 0.34 | imports scaffold, upgrade | clean (f69b921) | mutation: `src/project_init/upgrade.py: _ensure_context_key return text before doing anything` → red |
| `policy/unit/test_marker_written_form.py` | shard 4/4 | 0.22 | imports schema, src/project_init | clean (f69b921) | mutation: `templates/base/dot_agents/config.yaml.tmpl: 'scope:' -> 'context:'` → red |
| `policy/unit/test_profile.py` | shard 4/4 | - | imports __main__, scaffold, upgrade | clean (e359cfb) | mutation: not run here (3 of 11 tests failed or errored) |
| `session/contracts/test_lifecycle_byte_identity.py` | shard 4/4 | - | imports renames, scaffold; paths .agents/CAPABILITIES.md, .agents/memory/README.md, .agents/memory/schema.md, .github/ISSUE_TEMPLATE/bug.yml | clean (b90b918) | mutation: not run here (4 of 4 tests failed or errored) |
| `session/contracts/test_lifecycle_none.py` | shard 4/4 | - | imports __main__, scaffold, upgrade; paths .agents/hooks/usage-log.sh, .agents/scripts/gh-host.sh, .claude/hooks/usage-log.sh, .claude/scripts/gh-host.sh | clean (bed6c89) | mutation: not run here (13 of 27 tests failed or errored) |
| `session/contracts/test_session_bootstrap.py` | shard 4/4 | - | imports scaffold; paths .agents/.session_setup_stamp | clean (3c621aa) | mutation: not run here (9 of 9 tests failed or errored) |
| `session/contracts/test_statusline.py` | shard 4/4 | - | imports scaffold | clean (c573c23) | mutation: not run here (3 of 3 tests failed or errored) |
| `session/contracts/test_suites_leave_the_checkout_alone.py` | shard 4/4 | - | no src import or path literal found | clean (c0993a5) | mutation: not run here (1 of 2 tests failed or errored) |
| `session/contracts/test_wizard_explanations.py` | shard 4/4 | 0.49 | imports __main__, scaffold | clean (cee7583) | mutation: `src/project_init/wizard_prompts.py: _print_wizard_guidance return None before doing anything` → red |
| `session/contracts/test_wizard_question_budget.py` | shard 4/4 | - | imports __main__, concerns, scaffold, schema; paths templates/governance/dot_agents/scripts/governance_gate.py, .agents/governance/examples/system-card-template.md | clean (cee7583) | mutation: not run here (2 of 16 tests failed or errored) |
| `session/integration/test_lifecycle.py` | shard 4/4 | - | imports __main__, upgrade | clean (3c621aa) | mutation: not run here (8 of 8 tests failed or errored) |
| `session/integration/test_org_lifecycle.py` | shard 4/4 | - | imports __main__ | clean (758601a) | mutation: not run here (3 of 3 tests failed or errored) |
| `session/integration/test_session_cold_start.py` | shard 4/4 | - | imports scaffold; paths .agents/.session_setup_stamp | clean (3c621aa) | mutation: not run here (6 of 6 tests failed or errored) |
| `session/integration/test_start_line.py` | shard 4/4 | - | imports __main__, cli_output, console, scaffold | clean (c573c23) | mutation: not run here (16 of 17 tests failed or errored) |
| `session/unit/test_bootstrap.py` | shard 4/4 | - | imports __main__, bootstrap, src/project_init | clean (c573c23) | mutation: not run here (2 of 23 tests failed or errored) |
| `session/unit/test_console.py` | shard 4/4 | 0.13 | imports console | clean (c573c23) | mutation: `src/project_init/console.py: option_line return '' before doing anything` → red |
| `session/unit/test_interactive_prompts.py` | shard 4/4 | 0.35 | imports src/project_init, wizard_prompts | clean (cee7583) | mutation: `src/project_init/wizard_prompts.py: _prompt_menu_index return default before doing anything` → red |
| `session/unit/test_wizard_gateway.py` | shard 4/4 | 0.29 | imports __main__, wizard_prompts | clean (73b570f) | mutation: `src/project_init/wizard_prompts.py: _choose_gateway_interactive return set() before doing anything` → red |
| `skill/contracts/test_invoked_only_skills.py` | shard 4/4 | 4.42 | imports scaffold | clean (73b570f) | mutation: `tools/sync_plugin.py: invoked_only return False before doing anything` → red |
| `skill/contracts/test_skill_drift.py` | shard 4/4 | 0.11 | no src import or path literal found | clean (c573c23) | mutation: `tools/skill_drift.py: main return 0 before doing anything` → red |
| `skill/contracts/test_skill_index.py` | shard 4/4 | - | imports scaffold | clean (3c621aa) | mutation: not run here (9 of 16 tests failed or errored) |
| `skill/contracts/test_wiki_skill.py` | shard 4/4 | 0.38 | paths .agents/skills/wiki/SKILL.md, .agents/skills/wiki/templates, .agents/skills/INDEX.md | clean (3c621aa) | mutation: `.agents/skills/wiki/SKILL.md: emptied` → red |
| `skill/integration/test_concern_skill_gating.py` | shard 4/4 | - | imports scaffold; paths .agents/skills/index.md, .agents/skills/README.md, .agents/project-init.md, .agents/vault | clean (3c621aa) | mutation: not run here (9 of 9 tests failed or errored) |
| `skill/integration/test_diagram_skill.py` | shard 4/4 | - | imports scaffold; paths docs/diagrams, .agents/vault/design, .agents/skills/index.md, .agents/skills/README.md | clean (3c621aa) | mutation: not run here (3 of 3 tests failed or errored) |
| `skill/integration/test_report_upstream_issue_skill.py` | shard 4/4 | - | imports scaffold | clean (3c621aa) | mutation: not run here (4 of 4 tests failed or errored) |
