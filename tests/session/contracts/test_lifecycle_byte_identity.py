"""Byte-identity contract for the lifecycle decomposition (#476, PI-189).

Moving the GitHub lifecycle (DAG library, scripts, board/wiki/validation
workflows, issue/PR templates, guard hooks, lifecycle skills) out of base into
the ``lifecycle`` / ``lifecycle-fallback`` overlays and gating the mixed files
(settings hooks, pre-push, AGENTS/project-init prose) behind ``{{#if lifecycle}}``
must render the default lifecycle-ON scaffold BYTE-IDENTICALLY.

Unlike memory, the lifecycle files are NOT in ``_PRESERVE_DIRS``, so the upgrade
round-trip covers them — but only via the recorded layer set. This fresh-scaffold
snapshot against a committed pre-move baseline is the direct guard on the move.

The baseline fixtures in tests/session/fixtures/lifecycle-baseline/ were captured BEFORE
the move. If this test fails, the move/gating changed rendered bytes — fix the
template, do NOT regenerate the baseline.

Exception (#496): the code-map feature intentionally ADDS
`.agents/scripts/generate-code-map.py` and edits AGENTS.md + the justfile. Only those
three keys were re-pinned, after verifying every other file still matched the
baseline — the move invariant is intact for everything else.

Exception (#497/#498): later features re-pinned `lint-memory.sh` (staleness) and
`.agents/config.yaml` (memory descriptor `tier`/`graph_path`, then the top-level
`project_init_contract_version`, ADR-025) the same way — only the intentionally
changed key, after verifying no other drift.

Exception (PI-526): the concern-decoupled skills `save-memory`, `status`, and
`session-summary` gained deterministic presence-checks in their bodies — a
deliberate fix, not move-drift. Only those three SKILL.md hashes were re-pinned
(no_plugin combos), after verifying every other file still matched.

Exception (PI-550): `dag_workflow.py` gained `_strip_text_flag_values` so the
command-guard no longer false-positives on blocked-command phrases inside
free-text flag values (`--body`/`-m`/`--title`/`--notes`). A deliberate guard
fix, not move-drift. Only the `.agents/hooks/dag_workflow.py` hash was re-pinned
across all four combos, after verifying every other file still matched.

Exception (PI-570): `ruff.toml` gained the RUF/PERF/PTH/RET/ARG/A/S/BLE rule
groups (per-language quality-gate strictness pass) — a deliberate content
change, not move-drift. `.agents/hooks/admission_package.py` also picked up
`# noqa: S310` placement fixes for the new `S` rule group; it was already
excluded above. Only `ruff.toml` is newly excluded here, after verifying
every other file still matched.

Exception (2026-07 review): a batch of deliberate content fixes were re-pinned
after verifying no other file drifted — `dag_workflow.py` (git-global-option
normalization + GraphQL-merge rule + interpreter-heredoc scanning),
`.gitignore` (stopped ignoring the committed `.codex/` wiring), `prod_guard.py`
(rm split-flag detection), `commit-msg` (corrected install comment), and the
fallback hooks `pre-commit-gate.sh` / `post-edit-lint.sh` (cd to repo root so a
subdirectory session lints the right paths).

Exception (init-lint fix): `dag_workflow.py` gained three `# noqa: S603`
directives on its `subprocess.run` calls — the scaffolded `ruff.toml` selects
`S` and lints `.agents/**`, so a fresh lifecycle-on project's `just lint` failed
on those argv-list (never shell-string) calls, mirroring the `# noqa: S310`
admission_package.py already carries. Only the `.agents/hooks/dag_workflow.py` hash
was re-pinned across all four combos, after verifying every other file matched.

Exception (2026-07 review, second pass): `dag_workflow.py` closed the
quoted-global-option guard bypass (`git -c foo='a b' push …`), capped its
per-subprocess timeout below the hook budget, and made the nojira "PR already
exists" short-circuit check the PR is OPEN. Deliberate guard fixes, not
move-drift — only the `.agents/hooks/dag_workflow.py` hash was re-pinned across
all four combos, after verifying every other file still matched.

Exception (CI-status fix): `check_ci_green` now folds a StatusContext entry's
`state` field (classic commit statuses — Vercel/Codecov/legacy CI — carry
`state`, not `status`/`conclusion`) so a green commit status is no longer
miscounted as "still running" forever, blocking the merge gate. Deliberate bug
fix, not move-drift — only the `.agents/hooks/dag_workflow.py` hash was re-pinned
across all four combos, after verifying every other file still matched.

Exception (PI-643): the git-config / editor-hiding parity sweep enriched two base
files — `.gitignore` (python tool caches: `.mypy_cache/`, `.coverage`, etc.;
mkdocs `site/` + typedoc `_site/` docs build output; `*.swo` / `*.log`) and
`.gitattributes` (`* text=auto`, `linguist-generated` for the `.claude/` mirror
and lockfiles, `linguist-vendored` for the vault). Deliberate content additions,
not move-drift. Only those two hashes were re-pinned across all four combos,
after verifying every other file still matched.

Exception (#668): the scaffolded `.gitignore` gained the `.claude/` runtime
entries (`scheduled_tasks.lock`, `settings.local.json`) — Claude Code writes
session state into the generated `.claude/` mirror it reads, and only the
`.agents/` copies were ignored. Deliberate content addition, not move-drift —
only the `.gitignore` hash was re-pinned across all four combos, after
verifying every other file still matched.

Exception (#710): `push-wiki.sh` upstreamed the repo copy's improvements —
`--prune <page.md> ...` (remove stale pages in the same commit), the
bash-3.2-safe empty-array guard, and the bot-identity commit fallback for
runners with no git identity — while keeping the template's host-aware
`gh_web_base` clone URL. Deliberate feature reconciliation (semi-scaffold
DIVERGED → SYNCED), not move-drift — only the `.agents/scripts/push-wiki.sh`
hash was re-pinned across all four combos, after verifying every other file
still matched.

Exception (#678): `watch-pr.sh` gained `_cleanup_local_branch` — a squash
merge deletes the remote branch but the local one lingered after every merged
PR; after a confirmed merge the script now deletes the local head branch when
(and only when) its SHA equals the PR's headRefOid. Deliberate feature, not
move-drift — only the `.agents/scripts/watch-pr.sh` hash was re-pinned
across all four combos, after verifying every other file still matched.

Exception (#632): `watch-pr.sh` gained `_merge_with_retry`/`_pr_is_merged` —
the single-shot merge raced GitHub's mergeability computation (failing while
every check was green) and a failed attempt whose merge actually landed
server-side was reported as an error. Deliberate bug fix, not move-drift —
only the `.agents/scripts/watch-pr.sh` hash was re-pinned across all four
combos, after verifying every other file still matched.

Exception (#633): `start-issue.sh`'s seed-commit decision now compares HEAD
against the REMOTE base (`_seed_base`) — GitHub judges "No commits between"
against its own base ref, so a branch cut from origin/main with a lagging
local main skipped the seed and PR creation failed. PR creation also seeds +
retries once on that rejection. Deliberate bug fix, not move-drift — only the
`.agents/scripts/start-issue.sh` hash was re-pinned across all four combos,
after verifying every other file still matched.

Exception (#631): `start-issue.sh` gained `_repo_root_name` — project-key
derivation now anchors on the MAIN worktree's directory (via git-common-dir)
instead of `--show-toplevel`, so linked worktrees derive the same key as the
main checkout. Deliberate bug fix, not move-drift — only the
`.agents/scripts/start-issue.sh` hash was re-pinned across all four combos,
after verifying every other file still matched.
Exception (PI-715): `review-status.yml` no longer maps straight off
`reviewDecision`. It only ever went green on APPROVED, which a solo repo can
never produce (GitHub refuses self-approval; Copilot/Codex submit COMMENTED), so
the required check was permanently pending and every merge became an `--admin`
override. It now reports `success` once a review has landed with no unresolved
threads, `failure` on changes-requested or open comments, `pending` before any
review. Deliberate content change, not move-drift — only the
`.github/workflows/review-status.yml` hash was re-pinned across all four combos,
after verifying every other file still matched.
The same PI-715 change reworded the `github-workflow` SKILL.md (`--no-review` is no longer the routine merge path); its hash was re-pinned in the no_plugin combos only, where the skill ships as a file rather than through the plugin.
ADR-031 (#1144) reworded the same SKILL.md again (hard enforcement for every profile: one approval, no admin bypass); its hash was re-pinned in the no_plugin combos only, after verifying every other file still matched.
The same change reworded `.agents/scripts/README.md`'s `setup-github.sh` line (protection is applied by default, no `--protect`); its hash was re-pinned across all four combos, after verifying every other file still matched.

Exception (PI-687): `agents/explore.md` gained a four-step orientation contract —
read CODE_MAP/MEMORY/CAPABILITIES first to pick targets, verify every specific
against the source, treat a missing cited path as staleness, and report it. The
discovery subagent previously named no orientation artifact, so AGENTS.md's
"read CODE_MAP first, delegate sweeps to explore" threw the map away at the
delegation boundary. Deliberate content change, not move-drift — only the
`.agents/agents/explore.md` hash was re-pinned across all four combos, after
verifying every other file still matched.

Exception (PI-726): `dag_workflow.py` was reformatted by `ruff format`. `just
lint` now carries `ruff format --check .`, and the shipped hook was not
format-clean — so every fresh python scaffold would have failed its own lint gate
on day one (the #698 class of bug). Deliberate formatting change, not move-drift
— only the `.agents/hooks/dag_workflow.py` hash was re-pinned across all four
combos, after verifying every other file still matched.

Exception (PI-745): the TDD-guidance alignment reworded two always-rendered docs
— `.agents/docs/development/testing.md` and `.github/copilot-instructions.md`.
Deliberate content change, not move-drift — only those two keys were re-pinned
across all four combos, after asserting no OTHER key drifted.

Exception (PI-920): `review-status.yml` errored on every review event in a
PRIVATE scaffolded repo — `gh pr view --json reviews` pulls
reviews.nodes[].commit, which needs contents:read, and the workflow's explicit
permissions: block sets unlisted scopes to none. Public repos resolved it
anyway, so the defect was invisible in this repo's own CI. Only that one
hash was re-pinned, after confirming it was the sole key that drifted in all
eight fixtures.

Exception (mention-triggered Codex reviews): the same workflow gained a count of
Codex review COMMENTS alongside `reviews.totalCount`. A review Codex posts on
its own initiative is a pull request review object; one asked for with an
`@codex review` comment is a plain issue comment carrying the same verdict, so
the gate saw no review at all and sat at "Awaiting review" for ever — PI-715
reopened through a different door. A deliberate gate fix, not move-drift. Only
that one hash was re-pinned, and the failure named it as the sole drifted key in
all four fixtures before the re-pin.

Exception (#983): the same workflow stopped reading the Codex marker out of a
single `comments(last:100)` window and now paginates the whole comment history.
The window is wrong in exactly the case the count exists for: when a requested
review IS the only review and more than 100 comments follow its summary, the
summary falls off, CODEX_REVIEWS drops to 0, and the check resets to "Awaiting
review" on a PR that WAS reviewed — PI-715 through a third door. No page size is
always enough, so the fix is pagination rather than a bigger number. The
implementation is not new code: it has been running in projects-orchestrator
since its #231, and this lifts it upstream so the next re-render stops rendering
the defective version over a working gate. Only that one hash was re-pinned,
after asserting in all four fixtures that it was the sole drifted key and that no
path was added or removed.

Exception (PI-981): the same workflow now counts a review only for the commit it
reviewed — a formal review by its REST `commit_id`, a comment-form Codex review by
its "Reviewed commit:" line. A review used to count for ever, so every push after
one went green on commits nobody had reviewed. Deliberate content change, not
move-drift. Only that one hash was re-pinned, in all four fixtures, after this
suite passed with the new hash and failed with the old one restored.

Exception (PI-1003): the same workflow now drops the PR AUTHOR's own reviews from
that count, on both legs — formal reviews and the connector's comment-form ones.
GitHub records a reply to a review thread as a formal COMMENTED review by the
replier on the head it was written against, so an author following the review
protocol — push, answer every comment, resolve — turned the check green on a
commit no reviewer had seen. Deliberate content change, not move-drift. Only
that one hash was re-pinned, in all four fixtures, after the re-pin refused to run
until it had confirmed that key was the sole drifted one and no path was added or
removed.

Exception (#992): every scaffolded entry point gained a first-statement `--help`
branch that prints its header and exits before doing any work — `--help` used to
write code-map.md, install git hooks, run `uv sync`, and install packages. A
deliberate content change, not move-drift. Only the `generate-code-map.py`,
`install-hooks.sh` and `push-wiki.sh` hashes were re-pinned, in all four
fixtures, by a re-pin that refused to write if any key outside the files this
change edits had drifted.

Exception (#988): the scaffold intentionally ADDS a root `plan.md` that opens
with the project's done-gate (`Done when:` / `probed by:`). A new file, not
move-drift. Only the `plan.md` key was added, in all four fixtures, by a re-pin
that refused to rewrite a fixture that did not round-trip byte-identically; this
test then confirmed every other key still matched.

Exception (#1036): the same workflow now counts only ACTIVE submitted review
states (APPROVED, CHANGES_REQUESTED, COMMENTED). A dismissed review stays in the
REST list as DISMISSED and the workflow re-runs on dismissal, so excluding only
PENDING kept a revoked review as "the review of the head". Deliberate content
change, not move-drift. Only that one hash was re-pinned, in all four fixtures,
after this suite named it as the sole drifted key with no path added or removed.

Exception (naming standard, 1.2.3): template paths were renamed to the naming
standard (snake_case scripts, hooks and skills to kebab case, `docs/adr/` to
`docs/decisions/`, `PLAN.md` to `plan.md`, ...; src/project_init/renames.py
holds the table). The fixture keys were re-keyed to the new paths and the
hashes of every file whose bytes changed were re-pinned, after rendering all
four combos at the commit before the rename and at the rename and checking that
each changed file differs ONLY by the renamed names, except deliberate edits
that follow from them: the decision-record skill, its template and the memory
guide no longer name records `adr-NNN-*.md`; the memory SCHEMA.md and the
save-memory skill name notes `<type>-<slug>.md`; skills/README.md links the
renamed index.md and the audit skill names it; graphify_post_install.py
recognises the guard under both names. `install_hooks.sh` is a new shim (see
_ADDED_SINCE_BASELINE).

Exception (yard#1146, 2026-12-06): the shims at the old names retired on 2026-12-01 and the last
four names whose exemptions expired were renamed: memory `SCHEMA.md` to `schema.md` and the
lifecycle guard `github_command_guard.sh` to `admission-github-command.sh`. Those two keys were
re-keyed, and only the hashes of MEMORY.md, README.md, schema.md, rules/hooks.md and the guard
were re-pinned, after their template diff against main was shown to be the renamed names alone.

Exception (#1154): `install-hooks.sh` became idempotent and non-destructive. It skips a
hook already identical to its source, leaves a differing hook alone with one warning, and
replaces it only under `--force`, because session-setup now runs it on every start. A
deliberate content change, not move-drift. Only the `install-hooks.sh` hash was re-pinned,
in all four lifecycle and all four memory fixtures, after this suite named it as the sole
drifted key in each. (The same change edits `ci.yml`, which is already carved out below.)

Exception (no MCP servers, 2026-11-26): the scaffold stopped shipping any MCP
server, so the MCP decision record, the testing guide's browser wording, the
developer-onboarding agent table, the `.gitignore` (no `.vscode/mcp.json`
unignore) and, in the no-plugin combos, the `add-hook` skill (no Context7
mention) changed. Deliberate content change, not move-drift. Only those keys
were re-pinned, in all four fixtures, by a re-pin that refused to write if any
other key had drifted.

Exception (one decision series, yard#1168): the decision records a scaffold ships moved from
`.agents/docs/decisions/` to `docs/decisions/`, where its first record already was, with the
record front matter and without an `ADR-NNN` title. The three keys were re-keyed, and their
hashes and those of the files that name the directory (docs/README.md, using-memory.md,
copilot-instructions.md and the add-decision-record skill) were re-pinned, by a re-pin that
refused to write if any other key had drifted.

Exception (#1172): one git path per step. `push-wiki.sh` makes its temp directory
under `TMPDIR`; the scripts README and, in the no-plugin combos, the
`github-workflow` SKILL.md say where a push and a merge go on a machine that has its
own gates. Deliberate content change, not move-drift. Only those keys were re-pinned,
in all four fixtures, after CI named them as the sole drifted keys and the old hashes
were reproduced from main's templates.

Exception (PI-1023): `rules/hooks.md` points at the generated `CAPABILITIES.md` instead
of copying a partial hook list and, in the no-plugin combos, the `audit` SKILL.md stops
asking for that copy. `backfill-board-done.sh`, which nothing calls, is no longer shipped
and left `_ADDED_SINCE_BASELINE`. Deliberate content change, not move-drift. Only the
`rules/hooks.md` and audit `SKILL.md` hashes were re-pinned, in all four fixtures.

Exception (yard#1203): the `audit`, `review` and `github-workflow` skills changed on purpose;
only their three hashes were re-pinned in the no_plugin combos.

Exception (#1208): the `audit` skill names `just lint` and `just test` for Node. Only that one
hash was re-pinned, in the no_plugin combos.

Exception (#1185): the drift gate adds `.agents/scripts/drift-check.py` and one line about it
in that folder's README. Only those two keys were re-pinned, in all four fixtures, by a re-pin
that refused to write if any other key had drifted.

Exception (harbor#1972): the two blank note pages `user-role.md` and `feedback-conventions.md` gave
way to one table, `user-rules.md`; the notes' index, the memory guide and, in the no-plugin combos,
the save-memory skill name it. Those keys were dropped, added or re-pinned, in all four fixtures, by
a re-pin that refused to write if any other key had drifted.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from project_init.renames import SHIMMED_OLD_PATHS
from project_init.scaffold import load_preset, overlay_layers, scaffold
from tests.helpers import make_variables, naming_gate_paths

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "lifecycle-baseline"

COMBOS = [
    ("obsidian-only", False),
    ("obsidian-only", True),
    ("obsidian-graphify", False),
    ("obsidian-graphify", True),
]


# Generated inventories regenerated every scaffold/upgrade — NOT part of the
# static template move this contract guards, and they legitimately gain a
# "GitHub lifecycle: on/off" row + the lifecycle skills now sourced from the
# lifecycle-fallback overlay (#476). Their correctness is covered by
# test_lifecycle_none.py, not byte-identity.
_GENERATED = {".agents/CAPABILITIES.md"}

# Files added or intentionally edited AFTER the frozen baseline was captured —
# legitimate content changes, not the static template move this contract guards.
# Excluded from both sides (same mechanism as the settings.json / CAPABILITIES.md
# carve-outs); their correctness is covered by the focused template/governance
# contracts, not byte-identity.
#   • .gitleaks.toml — new base file shipping with the gitleaks CI job (#554)
#   • ci.yml — gained the all-green "CI gate" job (#555)
#   • setup-github.sh — bare required-check contexts + board SSOT (#555/#556)
#   • create-issue.sh / board-automation.yml / config.yaml — board-number SSOT (#556)
#   • session-setup.sh — `uv sync --group dev`, no silent-failure masking (#552/#553)
#   • mypy.ini / justfile / post-edit-lint.sh / python.md — mypy --strict gate:
#     new config file, `typecheck` recipe wired into the Python `ci` recipe,
#     mypy wired into the edit-time lint hook, rule file updated (#558)
#   • every shipped .sh script — reformatted with `shfmt -w -i 2` so the new
#     shellcheck+shfmt scaffold gate (#562) doesn't fail against its own
#     output on a fresh scaffold; a one-time whole-fleet reformat, not a
#   • admission_package.py / settings.json / AGENTS.md — new supply-chain install
#     guard hook (uv add/bun add/pip install/npm install/cargo add checked
#     against PyPI/npm/crates.io), wired into settings.json and documented (#564)
#     lifecycle-move content change
#   • board-automation.yml / issue-validation.yml — self-populating board
#     metadata: dual-format ("### Heading" + "- Field: value") body parsing so
#     issues created outside the web form still populate all board fields, plus
#     auto-ensuring the type label from the body "- Type:" for MCP/API issues,
#     and (PI-777 area labels) deriving area:<slug> label(s) from the body Area
#     field for click-to-filter; issue-metadata.md documents the derivation
#   • skills/report-upstream-issue/SKILL.md + skills/index.md — new default-on
#     skill that routes tooling/scaffolding bugs upstream to project-init; only
#     the --no-plugin combos copy the skill in (plugin mode ships it via the
#     workflow plugin), and the INDEX gains its row
#   • skills/token-efficiency/SKILL.md (PI-647) — new default-on skill with
#     token-frugal working habits; same --no-plugin/plugin split as
#     report-upstream-issue; INDEX/AGENTS.md/justfile edits already excluded
_ADDED_SINCE_BASELINE = {
    # I8/N9 (#1163): memory README/schema cut to what lint-memory.sh does not enforce;
    # risk dropdown in the bug/feature forms; verify-feature skill + feature map.
    ".agents/memory/README.md",
    ".agents/memory/schema.md",
    ".github/ISSUE_TEMPLATE/bug.yml",
    ".github/ISSUE_TEMPLATE/feature.yml",
    ".agents/docs/feature-map.md",
    ".agents/skills/verify-feature/SKILL.md",
    ".agents/skills/README.md",
    # harbor#967: the base layer gained a README skeleton, a new file, so the
    # baseline (captured before it) cannot hold it.
    "README.md",
    # PR #1027 (no issue): CLAUDE.md now IMPORTS AGENTS.md with a bare `@AGENTS.md` line
    # instead of linking to it in prose. Claude Code expands only `@path`, so
    # the link form left the canonical instructions unread while CLAUDE.md went
    # on shadowing the native AGENTS.md path — measured across six scaffolded
    # repositories, 45,720 bytes that never reached a session. A rendered-bytes
    # change in the entrypoint, not the memory/lifecycle move this contract
    # guards; the import itself is asserted by test_claude_md_imports_agents_md.
    "CLAUDE.md",
    # PI-893: the secrets guide documents the new read guard — both halves of
    # it, and why neither covers the other. (settings.json and prod_guard.py
    # also changed for PI-893 and are already listed further down.)
    ".agents/docs/guides/secrets.md",
    # PI-933: renovate.json gained a customManagers entry so a tool version
    # pinned inside a workflow run step is maintained rather than frozen.
    # (This set covers content drift as well as new paths — see
    # dag_workflow.py above, which is here for a content change.)
    "renovate.json",
    # PI-932: a fresh --language python scaffold shipped no pyproject.toml, so
    # `just lint` died with "Failed to spawn: ruff" before a line of project
    # code existed. The template is python-gated, so this path appears on a
    # Python scaffold only.
    "pyproject.toml",
    # PI-1044: the cross-repo test contract's root conftest.py (hermetic HOME
    # fixture + summary line) is a new always-copied file on a Python scaffold;
    # the justfile's `test` edit is already excluded above.
    "conftest.py",
    # PI-848: local agent specs removed — explore duplicates the built-in
    # Explore agent; code-reviewer ships only on --no-egress scaffolds.
    ".agents/agents/explore.md",
    ".agents/agents/code-reviewer.md",
    ".agents/agents/README.md",
    # PI-845: the command guard gained the upstream issue-create exception.
    ".agents/hooks/dag_workflow.py",
    # PI-846/PI-850: graphify installer tightening — new guard hook +
    # post-install fixer; the rule + setup script gained content.
    ".agents/hooks/admission-graphify.sh",
    ".agents/hooks/graphify_post_install.py",
    ".agents/rules/graphify.md",
    ".agents/scripts/setup-graphify.sh",
    # PI-819: diagnoses a REQUIRED status check that no job reports — the state
    # that leaves every PR permanently BLOCKED with all checks green.
    ".agents/scripts/check-branch-protection.sh",
    # PI-647: token-efficiency conventions propagated to scaffolds
    ".agents/skills/token-efficiency/SKILL.md",
    # PI-694: token-budget lint gate — new always-copied script (justfile
    # wiring already excluded above)
    ".agents/scripts/lint-context-budget.sh",
    # #1054: the test contract's summary line for Node/Go/Rust `just test` — new
    # always-copied script (justfile wiring already excluded above)
    ".agents/scripts/contract-line.py",
    # #1052: test-contract exit-code check — new always-copied script (justfile
    # wiring already excluded above)
    ".agents/scripts/check-test-contract.py",
    # #1163: agent-readiness gates (layers, comments, task template)
    ".agents/layers.toml",
    ".agents/scripts/check-comments.py",
    ".agents/scripts/check-layers.py",
    ".agents/templates/task.md",
    # PI-696: PostToolUse tool-output compressor (settings.json/AGENTS.md
    # wiring already excluded above)
    ".agents/hooks/tool_output_compressor.py",
    # PI-657: guard/per-surface mechanics moved out of always-loaded AGENTS.md
    ".agents/docs/guides/enforcement.md",
    # PI-666: self-hosted-runner escape-hatch guide (ci.yml + justfile edits
    # already excluded above)
    ".agents/docs/guides/self-hosted-ci-runner.md",
    # PI-661: zero-token statusline context meter (wired in settings.json,
    # which is already excluded above)
    ".agents/hooks/statusline.sh",
    # PI-663: checkpoint skill (checkpoint-and-clear session handoff);
    # INDEX/README/project-init.md rows already excluded above. The .gitignore
    # edit (.agents/tmp/) was re-pinned in the fixtures, not excluded.
    ".agents/skills/checkpoint/SKILL.md",
    # PI-665: diagram skill (collaborative Mermaid-first diagramming);
    # INDEX/README/project-init.md rows already excluded above
    ".agents/skills/diagram/SKILL.md",
    # #1011: add-command no longer claims other agents ignore the skills it writes
    ".agents/skills/add-command/SKILL.md",
    # PI-747: verify-test-strength skill (mutation-feedback loop)
    ".agents/skills/verify-test-strength/SKILL.md",
    # PI-671: local-ci skill (Actions billing-lockout escape hatch)
    ".agents/skills/local-ci/SKILL.md",
    # #605: Guards log the governance signal (decision + command)
    ".agents/hooks/usage-log.sh",
    # #1163: Stop / TaskCompleted gate (no-plugin copy)
    ".agents/hooks/stop-gate.sh",
    ".agents/hooks/prod_guard.py",
    # #606: the pre-edit issue guard — a new lifecycle hook, not lifecycle-move drift.
    ".agents/hooks/admission_issue_edit.py",
    ".agents/skills/report-upstream-issue/SKILL.md",
    ".agents/skills/index.md",
    # ... and its discoverability rows in the surface-independent skill tables.
    ".agents/project-init.md",
    ".gitleaks.toml",
    ".github/workflows/ci.yml",
    ".agents/scripts/setup-github.sh",
    ".agents/scripts/create-issue.sh",
    ".github/workflows/board-automation.yml",
    ".github/workflows/issue-validation.yml",
    ".agents/docs/guides/issue-metadata.md",
    ".agents/config.yaml",
    # PI-888: the commit-conventions doc gained a {{#if coauthor}} block naming
    # the Co-Authored-By: Claude trailer (default ON). A deliberate content edit,
    # not lifecycle-move drift — project-init.md (same trailer note) is already
    # excluded above.
    ".agents/docs/development/conventions.md",
    ".agents/hooks/session-setup.sh",
    "mypy.ini",
    "justfile",
    ".agents/hooks/post-edit-lint.sh",
    ".agents/rules/python.md",
    # node.md gained the `just sbom` (#574) / `just license` (#579) reference
    # lines — a deliberate content edit, like the other rules files here.
    ".agents/rules/node.md",
    ".agents/rules/go.md",
    ".agents/hooks/python-resolve.sh",
    ".agents/scripts/gh-host.sh",
    ".agents/scripts/lint-memory.sh",
    ".agents/scripts/watch-pr.sh",
    ".agents/scripts/start-issue.sh",
    ".agents/hooks/github_command_guard.sh",
    ".agents/hooks/pre-commit-gate.sh",
    ".agents/hooks/workflow-state-reminder.sh",
    ".agents/hooks/admission_package.py",
    ".agents/settings.json",
    "AGENTS.md",
    ".agents/rules/rust.md",
    ".agents/rules/typescript.md",
    "ruff.toml",
    # Shift-left commit hooks: the git pre-commit gained a `just lint` gate (so
    # human commits are held to the same static gate as CI, not only agent
    # commits), and pre-push gained a `just ci` gate. Deliberate content edits,
    # not lifecycle-move drift; their behavior is covered by test_commit_hook_gates.py.
    ".github/hooks/pre-commit",
    ".github/hooks/pre-push",
    # #629: every shipped workflow action is now pinned to a full commit SHA
    # (with a `# vX` comment for Renovate) so a fresh scaffold no longer trips
    # its own Semgrep mutable-action-tag gate. ci.yml and board-automation.yml
    # are already excluded above; project-init-upgrade.yml is the remaining
    # lifecycle workflow whose rendered bytes this deliberate edit changes.
    ".github/workflows/project-init-upgrade.yml",
    # PI-1086: validate-pr's required job reads CI_RUNS_ON (a deliberate edit).
    ".github/workflows/validate-pr.yml",
    # Hosted-pinned jobs skip when CI_RUNS_ON is set (deliberate if: guard).
    ".github/workflows/review-status.yml",
}
# The naming gate (gates/, vendor/naming/) postdates the captured baseline.
_ADDED_SINCE_BASELINE |= naming_gate_paths()
# The repo-root exemptions file carries the sibling baselines' rows (yard#1154).
_ADDED_SINCE_BASELINE |= {"naming-exemptions.tsv"}
# `.agents/` ignores what a session leaves in it, also where the project kept its own .gitignore.
_ADDED_SINCE_BASELINE |= {".agents/.gitignore"}
# The code-map generator gained the generated-by header and a --check mode (harbor#1434): a deliberate content edit.
_ADDED_SINCE_BASELINE |= {".agents/scripts/generate-code-map.py"}
# The docs index pages gained front matter (kind, owner, status; harbor#1435): a deliberate content edit.
_ADDED_SINCE_BASELINE |= {
    "docs/index.md",
    "docs/tutorials/index.md",
    "docs/how-to/index.md",
    "docs/reference/index.md",
    "docs/explanation/index.md",
}
# A scaffold starts its decision series with a first record (harbor#1429): a new file, not move-drift.
_ADDED_SINCE_BASELINE |= {"docs/decisions/0001-record-decisions.md"}
# Reuse-and-docs rule (validate-pr checks Reuse:/Docs: lines): a deliberate edit and a new guide.
_ADDED_SINCE_BASELINE |= {
    ".github/pull_request_template.md",
    ".agents/docs/guides/reuse-and-docs.md",
}
# yard#1168: the environments guide says its two scripts ship with a container deploy only.
_ADDED_SINCE_BASELINE |= {".agents/docs/guides/environments.md"}
# The naming-standard rename (1.2.3) keeps shims at some old names until 2026-12-01;
# the renamed paths themselves are re-keyed in the fixtures.
_ADDED_SINCE_BASELINE |= SHIMMED_OLD_PATHS


def _manifest(target: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for p in sorted(target.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(target)
        if "__pycache__" in rel.parts or rel.suffix == ".pyc":
            continue
        if rel.parts and rel.parts[0] == ".claude":
            continue
        if rel.as_posix() in _GENERATED:
            continue
        out[rel.as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


@pytest.mark.parametrize("preset_name,no_plugin", COMBOS)
def test_lifecycle_move_byte_identical(preset_name: str, no_plugin: bool, tmp_path: Path):
    preset = load_preset(preset_name)
    stack = preset.get("vars", {}).get("memory_stack", "obsidian-only")
    extra = overlay_layers([], no_plugin=no_plugin, memory_stack=stack, lifecycle=True)
    preset = {**preset, "layers": [*preset["layers"], *extra]}
    variables = make_variables(
        memory_stack=stack,
        plugin_mode="" if no_plugin else "true",
        no_plugin="true" if no_plugin else "",
    )
    target = tmp_path / "proj"
    scaffold(target, preset, variables)
    got = _manifest(target)

    # Plugin-mode settings.json legitimately gains the project-init-lifecycle
    # plugin enablement (#476 plugin split) — an intended edit, not move drift.
    # The no-plugin hook gating IS designed byte-identical-when-ON, so it stays
    # in the comparison. The plugin-mode change is covered by test_lifecycle_none.
    drop = set(_GENERATED) | _ADDED_SINCE_BASELINE
    if not no_plugin:
        drop.add(".agents/settings.json")
    got = {k: v for k, v in got.items() if k not in drop}

    mode = "no_plugin" if no_plugin else "plugin"
    expected = json.loads((FIXTURES / f"{preset_name}-{mode.replace('_', '-')}.json").read_text())
    # The pre-move baseline still carries the generated inventories; drop the
    # same keys so the comparison matches the move-focused manifest above.
    expected = {k: v for k, v in expected.items() if k not in drop}

    added = sorted(set(got) - set(expected))
    removed = sorted(set(expected) - set(got))
    assert not added and not removed, f"path drift — added={added} removed={removed}"
    mismatched = sorted(p for p in expected if got[p] != expected[p])
    assert not mismatched, f"content drift in: {mismatched}"
