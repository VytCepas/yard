---
kind: decision-record
owner: @VytCepas
status: accepted
alias: D-33
date: 2026-12-21
supersedes: -
superseded_by: -
---

# ADR-033: Prose is budgeted in words, memory ships tier 0, a feature map and risk tiers, and Harbor owns the contract schema

- Status: Accepted
- Date: 2026-12-21
- Implements: [#1163](https://github.com/VytCepas/yard/issues/1163)
- Relates to: ADR-024 (memory ladder), ADR-032 (agent-readiness gates)

## Context

The budget lint counted lines, so a 1,226-word `AGENTS.md` of long bullets passed a
200-line cap. Much of that prose restated what a check already enforces, and a
rule a check holds costs context on every turn for no added effect. The memory
ladder shipped tiers 1 to 3 as ordinary choices although nothing measures that they
help an agent. Nothing shipped for proving a user-visible feature works, and review
depth was the same for a docs fix and a migration. Three registers exist in both Harbor
and Yard with different rows and no written owner.

## Decision

1. **Words, not lines (I8).** `lint-context-budget.sh` caps `CLAUDE.md` + `AGENTS.md`
   together (they load together through the import) at 950 words and
   `.agents/project-init.md` at 600, each overridable by env. The line caps stay. Yard's own
   `CLAUDE.md` is held to 600 words by `test_context_budget.py`.
2. **Tier 0 by default (I10).** `--memory` and presets default to `auto`, and the
   implicit paths (no flag, the wizard, Enter-through on a tier-1 preset) stay at tier 0:
   the wizard offers only `none`/`auto`. An explicit choice is an opt-in and is kept: a
   preset that names a tier (`--preset obsidian-only`) or `--memory <tier>` scaffolds it
   with one stderr line, "unevaluated memory tier". `--unevaluated-memory-tiers`
   (or `PROJECT_INIT_UNEVALUATED_MEMORY_TIERS=1`) silences that line and unlocks the
   tiers in the wizard. Every template stays. A tier leaves this treatment when a
   recorded evaluation shows it raises answer accuracy at no more tokens; none is
   recorded today.
3. **Feature map and risk tiers (N9).** A scaffold ships `.agents/docs/feature-map.md`
   (feature, proof command or browser step, expected result, reset) and the
   `verify-feature` skill that runs it. The PR template and the bug/feature forms carry
   `Risk: low|med|high`; `watch-pr.sh` reads a `risk:<tier>` label or that body line and
   uses `review_cycles_<tier>` from `config.yaml`, else `review_cycles`.
4. **The seam (N10).** Harbor owns the schema of `fresh-checks.tsv`,
   `decision-reach.tsv` and `doc-folders.tsv` (its `schemas.tsv` row and `doc-shape.sh`,
   both vendored into `templates/base/vendor/naming/`). Each repo owns its rows. Each
   file here carries a `schema:` header line saying so, and
   `tools/check_contract_schema.py` (`just contract-schema`, part of `just lint`) fails
   when a copy's header, column count or ownership line drifts from the vendored row.

## What each cut line's check is

| Cut from | Line | Held by |
|---|---|---|
| emitted `AGENTS.md` | lint must pass; docstrings and complexity caps | `just lint`, pre-commit gate, CI |
| | no secrets in code | gitleaks pre-commit and the `secret-scan` job |
| | ownership boundaries: pip/venv/npm | `gates/toolchain-check.sh` (one pointer line kept) |
| | token-efficiency caps (200 lines, 500) | `lint-context-budget.sh` |
| | production credentials, package installs | `prod_guard`, `package_guard` hooks |
| | baselines only shrink | `gates/baseline-growth.sh` |
| | hook-by-hook list | `.agents/CAPABILITIES.md`, generated |
| | skills and scripts tables | `.agents/CAPABILITIES.md` |
| emitted `project-init.md` | merge setup, CI-failure and code-review walkthroughs | the `github-workflow` skill and the lifecycle scripts' own output |
| | quick-reference script block | `--help` of each script |
| memory `schema.md`, `README.md` | frontmatter, types, size cap, index | `lint-memory.sh` |
| Yard `CLAUDE.md` | layout tree | `.agents/docs/CODE_MAP.md`, generated |
| | hook table | `.agents/settings.json` |
| | `.claude/` mirror | `test_claude_dir_sync.py` |
| | shared-file sync | `test_agents_template_sync.py` |
| | generated justfile | `test_justfile_generated.py` |
| | plugin version bump | `payload-locks.json`, `sync_plugin.py --check` |
| | uv, ruff, mypy | `just toolchain`, `just lint`, `just typecheck` |
| | wizard explainers | `test_wizard_explanations.py` |

Kept because no check holds them: precedence, verify-the-premise, a test that cannot fail,
reuse-before-write, the GitHub quick-ref, the CI facts (`#1107`), and for Yard that
`templates/` is the product.

## Words, before and after

Measured with `wc -w` on a fresh `--preset auto --language python` scaffold and on this repo.

| File | Before | After |
|---|---|---|
| Yard `CLAUDE.md` | 2,060 | 506 |
| emitted `AGENTS.md` | 1,226 | 684 |
| emitted `CLAUDE.md` | 294 | 179 |
| session-start pair | 1,520 | 863 |
| emitted `project-init.md` | 1,458 | 486 |
| memory `schema.md` + `README.md` | 609 | 129 |

## Consequences

- Other agents (Codex, Cursor) have no hooks and lean on the prose. The cut keeps the
  rules no check holds and points at the checks for the rest; the git/CI checks bind them
  regardless.
- Falsifier: if sync and version-bump mistakes in Yard rise after the cut, that prose was
  load-bearing; restore the line and name its check as missing.
- Choosing a memory tier above 0 on the command line still works and prints one warning;
  existing scaffolds are unaffected (`upgrade` keeps their recorded stack).
