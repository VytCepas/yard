"""Curated per-version upgrade notes surfaced by `project-init upgrade` (#244).

Deterministic and offline: the notes live in the package and are sliced by the
version span an upgrade crosses — no changelog fetch, no network (ADR-001). One
entry per version that introduced a user-visible change or needs action; a
version with no entry simply has no note. Maintained by hand at release time —
add an entry here whenever a release changes user-facing behaviour or needs a
migration step.
"""

from __future__ import annotations

from project_init.scaffold import parse_version as _parse  # canonical (2026-07 review)

# version -> {"summary": str, "action_required": str | None}
# Order here is irrelevant — notes are sliced and sorted by parsed version.
MIGRATION_NOTES: dict[str, dict[str, str | None]] = {
    "1.2.3": {
        "summary": (
            "The governance gate no longer passes on silence. With `--governance` "
            "(or the `governed` preset) a repo that had no real "
            "`.agents/governance/**/SYSTEM_CARD.md` printed 'nothing to check "
            "(pass)' and exited 0, so 'this repo ships no AI system' and 'nobody "
            "declared anything' were indistinguishable. The gate now passes only "
            "when every real SYSTEM_CARD.md validates, or when there is no card "
            "AND `.agents/governance/NO_AI_SYSTEM.md` carries a real `reason` and a "
            "`declared_on` date. No card and no declaration fails; a card and a "
            "declaration together fail as a contradiction. A copy-me template "
            "ships at `.agents/governance/examples/no-ai-system-template.md`. "
            "Template names now follow the naming standard: snake_case scripts, "
            "hooks and skills are kebab case (`monitor_pr.sh` is `watch-pr.sh`, "
            "`create_nojira_pr.sh` is `create-pr-without-issue.sh`, `gen_code_map.py` "
            "is `generate-code-map.py`, the `add_adr` skill is `add-decision-record`), "
            "`.agents/docs/adr/` and `.agents/docs/decisions/` are `docs/decisions/` "
            "(one decision series; your own records move with it), `infra/` is "
            "`infrastructure/` and `PLAN.md` is `plan.md`. `upgrade --apply` moves each "
            "file to its new name before it merges, so a local edit and your own files "
            "in a renamed directory come along, and it carries the naming gate's "
            "baseline across the moves. Two agent rules join AGENTS.md, 'Reuse "
            "before you write' and 'Read the docs for the installed version', and "
            "`validate-pr` now holds a ready (non-draft) PR to a filled `Reuse:` "
            "line and a filled `Docs:` line in its body. The scaffold no longer ships "
            "any third-party MCP server: Context7 and Playwright are gone, along with "
            "`--mcps` and `--browser` (both now fail with a message naming the "
            "decision) and every generated MCP config file (`.mcp.json` and the "
            "per-editor equivalents). Enforcement is now hard for every profile "
            "(ADR-031, superseding ADR-013 §5): config.yaml records "
            "`enforcement: hard` whatever the profile, `setup-github.sh` applies "
            "branch protection (one approving review, admins bound) and the "
            "owner-binding ruleset (no bypass actors) without `--protect`, and "
            "`watch-pr.sh` refuses every admin-merge path. A lower posture comes "
            "only from an explicit `--enforcement advisory`, recorded as "
            "`is_enforcement_lowered: true`. Scaffolding into an existing tree now "
            "detects its language (package.json/tsconfig.json, pyproject.toml/"
            "setup.py/setup.cfg, go.mod, Cargo.toml) instead of recording `none`, "
            "and refuses a `--language` that would leave a present language "
            "unchecked. Options no project used are gone (ADR-035): the Obsidian "
            "vault, Graphify and RAG, the Cursor, Antigravity, Amp and Junie "
            "surfaces, OpenTofu, every deploy target but Cloud Run, AI governance, "
            "observability, model routing, and the skills diagram, session-summary, "
            "status and report-upstream-issue. Their flags fail with a message."
        ),
        "action_required": (
            "Every repo, to reach the strict posture: run `project-init upgrade "
            "--apply` (it raises a defaulted `enforcement: advisory` to `hard` in "
            "config.yaml), then `.agents/scripts/setup-github.sh` with admin rights "
            "to apply the branch protection and the ruleset (it exits non-zero, "
            "naming GitHub's error, when a layer is not applied, and refuses to "
            "lower live protection from an advisory checkout without "
            "`--allow-lowering`). After that no one can "
            "admin-merge, so a repo with one human needs a second identity to "
            "approve: author PRs from an agent's GitHub App identity and approve "
            "them as the human. To keep advisory instead, run `project-init upgrade "
            "--apply --enforcement advisory`, which records `is_enforcement_lowered: "
            "true` (a bare `enforcement: advisory` line now reads as hard); the "
            "choice is recorded and a posture "
            "check reports it. A repo recorded as `language: none` that holds a "
            "language's marker file: re-run the scaffolder in it with `--language "
            "<lang>` (or with no `--language`: the marker decides) so that "
            "language's lint, type and CI checks arrive; files you edited are kept "
            "and the new render lands beside them as `.new` siblings. The scaffold "
            "record takes the new language, but the human-readable `language:` line "
            "in config.yaml keeps its old value until you edit it. "
            "A repo with its own records under `.agents/docs/`: the doc gate judges them "
            "for the first time in `docs/decisions/`, so the upgrade lists the ones without "
            "front matter in `gates/doc.baseline`. Add the front matter (`sh "
            "vendor/naming/doc-shape.sh --write`) and drop those lines, or keep them with a "
            "`# baseline-growth-ok: <why>` comment. "
            "Only repos with governance enabled and no real SYSTEM_CARD.md: after "
            "upgrading, the `governance` CI job (and the `CI gate` that needs it) "
            "goes red until the repo declares something. Pick one. (1) It ships an "
            "AI system: copy `.agents/governance/examples/system-card-template.md` "
            "to `.agents/governance/SYSTEM_CARD.md` and fill it in. (2) It ships "
            "none: create `.agents/governance/NO_AI_SYSTEM.md` holding a "
            "`reason: <why>` line and a `declared_on: <YYYY-MM-DD>` line between "
            "two `---` fences (template: "
            "`.agents/governance/examples/no-ai-system-template.md`, which an "
            "upgrade adds once you accept new files). Check locally with "
            "`bash .agents/scripts/governance-gate.sh`. A repo with a valid card, "
            "or without governance enabled, needs nothing. Everyone: anything outside "
            "the scaffolder's own files that names an old path (your scripts, aliases, "
            "notes) needs the new name; the old-name shims (`.agents/scripts/install_hooks.sh` "
            "and four hooks) were removed on 2026-12-01. In plugin mode the skill commands are renamed "
            "too (`/add-hook`, not `/add_hook`). Notes in `.agents/memory/` keep their "
            "names: an upgrade never touches them. Repos with lifecycle enabled: an "
            "open ready PR goes red on `validate-pr` until its body carries "
            "`Reuse: none` (or what was hand-built, the library rejected and why) and "
            "`Docs: <what was read>` (or `n/a`); editing the body re-runs the check. "
            "Drafts are not checked. Projects that already carry a generated MCP "
            "config (`.mcp.json`, `.cursor/mcp.json`, `.vscode/mcp.json`, "
            "`.codex/config.toml`, `.agents/mcp_config.json`): `upgrade` leaves "
            "those files untouched and lists them as no longer rendered; delete "
            "them by hand if the servers are not wanted, or keep them."
        ),
    },
    "1.2.2": {
        "summary": (
            "Fixes three defects in how additive changes reach existing "
            "projects. (1) `upgrade` never spliced newer config.yaml fields into "
            "an existing scaffold: the `ci:` backfill anchored on a `hooks:` key "
            "that a config old enough to need `ci:` does not have, and the "
            "visible `project:` fields came from a hand-kept list, so "
            "`monitor_ignore_checks` (#837) and `review_cycles` never arrived. "
            "The backfill is now derived from a fresh render of your own "
            "variables, so an upgraded config carries the same project fields a "
            "fresh one would (#880). (2) The GitHub-lifecycle plugin's payload "
            "changed without a version bump, so Claude Code kept serving the "
            "stale cached copy — the PI-845 issue-guard fix never reached "
            "existing installs. The lifecycle plugin is bumped to 0.2.1 and a "
            "payload-version guard now fails the sync if a plugin's payload "
            "changes without a bump (#881). (3) The issue-create guard compared "
            "`gh --repo` slugs host-blind, so `-R github.com/OWNER/this-repo` "
            "bypassed the wrapper that stamps issue metadata; the compare is now "
            "host-aware in both directions (#882)."
        ),
        "action_required": (
            "Nothing required. On your next `project-init upgrade` an existing "
            "config gains the `ci:` block plus `review_cycles` and "
            "`monitor_ignore_checks`, all with safe defaults (an empty "
            "`status_url` means 'my CI is the forge's', so probing is unchanged). "
            "Claude Code re-fetches the lifecycle plugin at 0.2.1, delivering the "
            "corrected issue-create guard and the previously-stranded PI-845 fix."
        ),
    },
    "1.2.1": {
        "summary": (
            "Fixes three paths that pointed at directories nothing reads. The "
            "1.1.2-era `.claude/` -> `.agents/` migration (#620) also renamed "
            "machine-global directories owned by OTHER tools, so each of these "
            "wrote or read a file that was silently ignored. (1) The installer "
            "wrote `/project-init` to `~/.agents/commands/`, which Claude Code "
            "never loads — every install since then produced a slash command "
            "that did nothing (#878). (2) The multi-model overlay seeded CCR's "
            "config to `~/.agents-code-router/`, so the cost-saving "
            "background->DeepSeek route never applied and provider keys never "
            "took effect (#871). (3) The observability overlay read transcripts "
            "from `~/.agents/projects/`, so the usage report could never find "
            "one (#875). All three now use the upstream-owned `~/.claude*` "
            "paths, and a contract test fails if a future rename sweeps them up "
            "again."
        ),
        "action_required": (
            "Re-run the installer to get a working `/project-init` at "
            "`~/.claude/commands/project-init.md`, then delete the dead "
            "`~/.agents/commands/project-init.md` if present (older README "
            "uninstall instructions named that stale path, so it may survive an "
            "uninstall). If you use --multi-model: re-run "
            "`.agents/scripts/setup-models.sh` to seed "
            "`~/.claude-code-router/config.json`. IMPORTANT — if you hand-edited "
            "`~/.agents-code-router/config.json` (adding providers or keys), "
            "those edits were never read by CCR but are still your only copy: "
            "port them across BEFORE deleting that directory. Observability "
            "needs no action; `usage_report.py` simply starts finding "
            "transcripts."
        ),
    },
    "1.1.7": {
        "summary": (
            "Adds an optional `ci:` block to the descriptor (#828): `status_url` "
            "(a JSON endpoint reporting the latest build) and `status_field` (an "
            "optional dot-path for odd response shapes). It lets a root "
            "orchestrator read the CI state of a project whose CI is NOT its "
            "forge's — Jenkins, Buildkite, Drone, a self-hosted runner — which "
            "`gh`/`glab` can only ever report as `unknown`. The contract version "
            "stays 2: this is an additive optional field, and a consumer "
            "feature-detects it. `upgrade` splices the block into an existing "
            "config (config.yaml is excluded from drift, so it would otherwise "
            "only ever reach fresh scaffolds); the splice is idempotent and never "
            "overwrites a `status_url` you set by hand."
        ),
        "action_required": (
            "Nothing, unless your CI is not your forge's. The block is emitted "
            "empty, and an empty `status_url` means 'my CI is the forge's' — so "
            "`gh`/`glab` keep probing exactly as before. To use it, set "
            "`ci.status_url` in `.agents/config.yaml` to your build's JSON status "
            "endpoint."
        ),
    },
    "1.1.6": {
        "summary": (
            "Fixes two more holes in the branch-protection diagnostic (#825). "
            "`setup-github.sh` enforces through TWO layers — classic branch "
            "protection AND (org profile) a `project-init-baseline` repository "
            "ruleset — and the check read only the first, so a PR blocked solely by "
            "a stale RULESET check was told 'all required checks are reported'. It "
            "now unions both layers (paginated). And `setup-github.sh` itself only "
            "CREATED a ruleset, warning if one already existed — so re-running it, "
            "the remedy the diagnostic prints, never fixed a stale ruleset. It now "
            "updates an existing one."
        ),
        "action_required": (
            "Org-profile repos: re-run `.agents/scripts/setup-github.sh --protect` "
            "(note the flag — without it the script touches neither branch "
            "protection nor the ruleset). It now re-syncs a stale ruleset instead of "
            "warning and doing nothing."
        ),
    },
    "1.1.5": {
        "summary": (
            "Fixes a FALSE ALARM in the 1.1.4 branch-protection diagnostic (#822). "
            "Run without a PR number, `.agents/scripts/check-branch-protection.sh` "
            "compared required contexts against the default branch's check-runs and "
            "reported a PR-only check (`Check PR title, branch, and linked issue`) "
            "as unsatisfiable — telling you to rewrite branch protection that was "
            "perfectly fine. A required context can legitimately be PR-only, and on "
            "the default branch a PR-only check and a real phantom look identical: "
            "absent. It now uses the PR's own check rollup — the exact set GitHub "
            "matches against — and declines to guess when there is no PR."
        ),
        "action_required": (
            "If 1.1.4's diagnostic told you a required check was unsatisfiable, "
            "re-check with a PR number before changing anything: "
            "`.agents/scripts/check-branch-protection.sh <PR>`. If it now reports "
            "all checks satisfied, your branch protection was always correct and "
            "needs no change."
        ),
    },
    "1.1.4": {
        "summary": (
            "Diagnoses the silent forever-block (#819). Branch protection is written "
            "once, at scaffold time; the workflows keep changing. A REQUIRED status "
            "check that no job reports is never satisfied, so the branch sits "
            "`BLOCKED` with every check green and no error anywhere — and EVERY pull "
            "request in the repo becomes unmergeable. Projects scaffolded before "
            "PI-555 require the per-version matrix contexts (`Lint and test (3.12)` "
            "…), and PI-761 stopped producing those on a PR, so they are stranded. "
            "The new `.agents/scripts/check-branch-protection.sh` names the "
            "unsatisfiable checks, and `watch-pr.sh` runs it whenever a PR is "
            "BLOCKED instead of leaving the cause to be guessed."
        ),
        "action_required": (
            "If your PRs are stuck 'BLOCKED' while every check passes, run "
            "`.agents/scripts/check-branch-protection.sh` — it names the required "
            "checks nothing reports. The fix is to re-run "
            "`.agents/scripts/setup-github.sh`, which re-syncs protection to require "
            "the single `CI gate` job (it `needs:` the whole matrix and the secret "
            "scan, so it survives any future matrix change). Scaffolds created after "
            "PI-555 already require `CI gate` and need nothing."
        ),
    },
    "1.1.3": {
        "summary": (
            "Fixes a data-loss bug in the 1.1.2 `.claude/` -> `.agents/` migration "
            "(#816). That migration re-rendered the files the templates own and "
            "DELETED everything else: project-authored ADRs and the entire `memory/` "
            "tier were removed and never recreated — silently, with the upgrade "
            "reporting success. The migration now moves the whole `.claude/` tree "
            "into `.agents/` before computing drift, so your own files survive and "
            "your edits to managed files 3-way merge instead of being overwritten."
        ),
        "action_required": (
            "If you already upgraded to 1.1.2 from a pre-v1.0.1 (`.claude/`) layout, "
            "your project-authored files under `.claude/` — ADRs, the `memory/` tier — "
            "were DELETED. Recover them from the commit BEFORE the upgrade; do not "
            "restore from HEAD, which may already contain the deletion:\n"
            "  1. Find the deleting commit (search all history, not just the last "
            "one): `git log --diff-filter=D --name-only -- .claude/`\n"
            "  2. Restore from its parent: `git checkout <sha>^ -- .claude/`\n"
            "  3. Move each recovered file to the matching `.agents/` path, then "
            "delete the leftover `.claude/` copies (`.claude/` is now a generated "
            "mirror).\n"
            "If the upgrade was never committed, `git checkout -- .claude/` is enough. "
            "If the tree was NOT clean at upgrade time, uncommitted content is gone. "
            "Upgrading straight from 1.0.x to 1.1.3 is unaffected — it never loses the "
            "files in the first place."
        ),
    },
    "1.1.2": {
        "summary": (
            "Three fixes, all of which failed silently in 1.1.x. (1) Both plugins "
            "were uninstallable and loaded ZERO hooks: the marketplace manifests "
            "sat at `.agents-plugin/`, which Claude Code never reads, and each "
            "plugin.json redeclared the standard hooks file so the client rejected "
            "it as a duplicate. Plugin-first scaffolds take their hooks only from "
            "the plugin, so they ran with no commit gate, no lint-on-edit and no "
            "prod guard — while `.agents/rules/hooks.md` said the hooks were firing "
            "(#810). (2) The git `pre-commit` hook DESTROYED UNSTAGED WORK: "
            "`git apply` is not atomic, and the hook read its non-zero exit as "
            "'nothing was touched', so a single commit could delete uncommitted "
            "files and still exit 0 (#812). (3) `upgrade` refused to run on any "
            "pre-v1.0.1 scaffold, reporting it as never scaffolded (#814)."
        ),
        "action_required": (
            "Run `.agents/scripts/install-hooks.sh` after upgrading. The git hooks "
            "are COPIED into `.git/hooks/` at install time, so upgrading the "
            "template does NOT replace the copy you are running — without this "
            "step you keep the pre-commit hook that destroys unstaged work, while "
            "believing 1.1.2 fixed it. Also re-add the plugin marketplace "
            "(`claude plugin marketplace add <your project-init repo>`) if you "
            "tried before 1.1.2 and it failed: every install attempt against the "
            "old manifests errored out."
        ),
    },
    "1.0.2": {
        "summary": (
            "TypeScript projects gain a BLOCKING security lint "
            "(eslint-plugin-security + eslint-plugin-no-unsanitized, severities "
            "pinned to error), and `typescript` is pinned to ^5 because "
            "typescript-eslint cannot parse TypeScript 7 — unpinned, `just lint` "
            "crashed with exit 2 on every fresh Node scaffold (#729, #732)."
        ),
        "action_required": (
            "Node projects: run `just setup` after upgrading. Your package.json "
            "predates the new eslint plugins, and `bun install` cannot add what "
            "it never listed — without this, eslint.config.mjs fails to import "
            "and `just lint` exits 2. The scaffolded CI now seeds them "
            "automatically, but local runs need the one-time install."
        ),
    },
    "1.0.1": {
        "summary": (
            "Patch release from live E2E testing against real mini-projects. "
            "Fresh Python and Node scaffolds now pass day-one `just ci` before "
            "application sources/tests exist; the interactive wizard can finish "
            "with Enter defaults by deriving a description from the project "
            "name; generated observability and multi-agent hook adapter files "
            "satisfy the scaffolded ruff gates; and the pre-push hook resolves "
            "the scaffolded project root when run outside an initialized git "
            "repo."
        ),
        "action_required": (
            "Re-run `project-init upgrade` to pick up the day-one justfile, "
            "observability, multi-agent hook, and pre-push fixes. No breaking "
            "changes."
        ),
    },
    "1.0.0": {
        "summary": (
            "First stable release, following a full QA sweep (~180 scaffolder "
            "invocations across presets, languages, overlays, hostile input, "
            "and subcommand lifecycles — zero crashes). Fixes: `--strict` no "
            "longer rejects user text containing literal `{{...}}`; wizard "
            "menus re-prompt on a mistyped number instead of silently using "
            "the default, and invalid MCP selections re-ask; `add`/`remove` "
            "reject a positional path with a `--target` hint (including `add "
            "memory <path>`); clearer errors for empty `--name`/`--description` "
            "and a bare trailing subcommand word; failing runs print nothing "
            "on stdout. Scaffolded fixes: CI's integration and nightly-mutation "
            "jobs skip cleanly before a pyproject.toml exists; deploy.yml ship "
            "stubs name your project (new `{{project_slug}}` variable) instead "
            "of `my-service`; AGENTS.md support-tier notes now cover "
            "Cursor/Amp/Junie. Wizard explainers were rewritten for newcomers "
            "(profile panel, glossed MCP/RAG/OpenTofu/GHCR jargon, accurate "
            "default lines)."
        ),
        "action_required": (
            "Re-run `project-init upgrade` to pick up the CI-guard, deploy-stub, "
            "and AGENTS.md fixes. No breaking changes."
        ),
    },
    "0.6.1": {
        "summary": (
            "Bug-fix pass from a full code review. Scaffolder: `upgrade --apply` "
            "no longer resets a hand-set `memory.rag_endpoint`, preset control "
            "vars (governance/lifecycle/memory_stack) no longer leak into the "
            "template gates (so `remove governance` on a governed-preset project "
            'now converges, and a preset\'s `lifecycle = "none"` renders '
            "correctly), and the wizard honors `--agents`, re-prompts on a "
            "mistyped language/license instead of silently coercing to `none`, "
            "and still offers the browser concern when `--mcps` is passed. "
            "Scaffolded fixes: the GitHub command-guard closes a quoted "
            "global-option bypass (`git -c foo='a b' push`), its hook budget no "
            "longer fails open on one slow gh call, start-issue.sh reports a "
            "nonexistent issue instead of dying silently, watch-pr.sh "
            "surfaces bot review comments instead of a false timeout message, "
            "and the commit gate no longer blocks commits in uv projects that "
            "don't ship ruff."
        ),
        "action_required": (
            "Re-run `project-init upgrade` to pick up the guard and script "
            "fixes. No breaking changes."
        ),
    },
    "0.6.0": {
        "summary": (
            "Robustness + hardening pass (2026-07 review). Re-running the "
            "scaffolder over a recorded project no longer clobbers files you "
            "edited after scaffolding — edited/unrecorded managed files are "
            "parked as `<file>.new` siblings using the recorded content hashes. "
            "The GitHub lifecycle command-guard closes bypasses (git global "
            "options, GraphQL merge mutations, interpreter heredocs). Scaffolded "
            "fixes: the rust/go/node + service justfile no longer defines `build` "
            "twice (the container recipe is now `image`), `.gitignore` stops "
            "ignoring committed `.codex/` wiring, watch-pr.sh requires an "
            "explicit --admin to override a BLOCKED merge, and several hooks/"
            "scripts are more portable. CI SHA-pins its Actions and verifies the "
            "shfmt download against published checksums."
        ),
        "action_required": (
            "Python projects: `just ci` now includes a blocking strict-mypy "
            "`typecheck` gate (new in 0.6.0). Pre-existing untyped code can turn "
            "CI red on upgrade — either fix the reported errors, or soften "
            "mypy.ini (`strict = False`) / drop `typecheck` from the `ci:` "
            "recipe while you migrate. If you rely on `just build` in a "
            "service-delivery project, note the container build recipe is now "
            "`just image` (`just build` is the language build). Re-run "
            "`project-init upgrade` to pick up the guard/template fixes."
        ),
    },
    "0.5.0": {
        "summary": (
            "Base is now à-la-carte and self-explaining (ADR-023, epic #470): a "
            "core preset plus opt-out concerns — --memory none, --lifecycle "
            "none, --no-docs, --no-renovate. Memory gains a tiered model "
            "(ADR-024): memory/ split from vault/ as an auto tier with a "
            "staleness lint, a low-token code-map for agents, and an opt-in "
            "tier-3 code-RAG engine (--memory obsidian-graphify-rag, "
            "cocoindex-code, keyless/on-device, ADR-026). Adds --observability "
            "and --governance overlays, the "
            "agentic-OS cross-project memory descriptor contract, and "
            "orchestrator-friendly --json scaffold output."
        ),
        "action_required": (
            "No action required to keep current behaviour — the new concerns "
            "default ON (opt-out), so an upgrade scaffolds the same surface as "
            "before. Tier-3 RAG is opt-in: scaffold with "
            "--memory obsidian-graphify-rag, then run "
            "`.agents/scripts/setup-rag.sh` in the project to install the "
            "engine."
        ),
    },
    "0.4.0": {
        "summary": (
            "Delivery model (--delivery library|service|prototype) drives the "
            "env/CI/release bundle: a container parity bundle for services, "
            "opt-in deploy (--deploy) and IaC (--iac) overlays, a library "
            "release workflow, and a single-trunk default (ADR-015, epic #316)."
        ),
        "action_required": (
            "Branch-per-env was removed — if you used dev/staging branches, "
            "branch protection is now centralized: run "
            "`.agents/scripts/setup-github.sh --protect`."
        ),
    },
    "0.3.0": {
        "summary": (
            "Distribution profiles (--profile individual|standalone|org), the "
            "`project-init upgrade` drift/apply system, a host-aware plugin "
            "marketplace, and opt-in --no-egress (ADR-013)."
        ),
        "action_required": None,
    },
}


def notes_for_span(
    prev: str | None, current: str | None
) -> list[tuple[str, dict[str, str | None]]]:
    """Return ``[(version, entry)]`` for the span, newest version first.

    Selects versions ``v`` with ``prev < v <= current``. When *prev* is missing
    or unparseable (a first upgrade, or a pre-record migration), only the
    *current* version's note is returned so the user sees where they are landing
    without a flood of historical notes. An empty list means nothing to show
    (e.g. a same-version re-run, or a downgrade).
    """
    c = _parse(current)
    if c is None:
        return []
    p = _parse(prev)
    # Carry the parsed tuple ``v`` through so the sort never re-parses and never
    # needs a None fallback: an unparseable version can't reach the sort because
    # the comprehension already dropped it (Codex review).
    selected = [
        (v, version, entry)
        for version, entry in MIGRATION_NOTES.items()
        if (v := _parse(version)) is not None and v <= c and (p is None or v > p)
    ]
    if p is None:
        selected = [(v, version, entry) for v, version, entry in selected if v == c]
    selected.sort(key=lambda item: item[0], reverse=True)
    return [(version, entry) for _v, version, entry in selected]
