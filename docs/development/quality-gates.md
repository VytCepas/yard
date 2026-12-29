---
kind: explanation
owner: @VytCepas
status: unreviewed
---

# Quality-gate policy (repo ↔ template)

The canonical, deliberately-calibrated policy for every quality/security gate this
project runs — both in the **scaffolded output** (what a generated project gets) and in
**this repo's own CI**. Epic #751.

Consult on demand; the per-turn rules stay in `CLAUDE.md`. When you add,
promote, demote, or drop a gate, update this file **and** the workflow in the same PR — a
contract test (`tests/ci/contracts/test_quality_gate_policy.py`) fails CI if the repo's
required-check set drifts from the marker below.

## Model: one thing gates, many inform

Two knobs pull in opposite directions (#589):

- **Required status checks** — what actually blocks a merge. *Fewer is strictly better.*
  Exactly one context gates each repo: the `ci-gate` aggregator job. It fans in the jobs
  that must pass and asserts every result is `success` (`if: always()`, so a *skipped*
  dependency also reds the gate). Robust to matrix renames.
- **Jobs / steps** — the rows you see run. Many, deliberately. In the **scaffolded template**
  `ci-gate.needs` carries every quality job it ships (#1154): lint-and-test, secret-scan,
  semgrep (new-only on PRs), zizmor, license-scan, integration-tests, build-image (Trivy),
  dockerfile-lint and governance, and validate-pr is a second required context. Only the
  scheduled scans (scorecard, fuzz, mutation) stay advisory. This repo's own CI is a subset
  (see the table below). The template also ships `gates/baseline-growth.sh` and CODEOWNERS
  over `gates/`, hooks, workflows and the justfile, so a gate cannot be loosened silently.
  `gates/drift-check.sh` (#1185) is red when a project edits a shared file instead of the template; exceptions are rows with a reason under `drift.accepted`.
  `baseline-growth.sh` judges every non-script file under `gates/` with "baseline" in its name; a baseline that exists under no name on the base, in the change that adds the gate, is a reported seed (a renamed one is judged against its old rows), a later new one is growth, and deleting one with rows needs a `# baseline-growth-ok:` marker naming that exact path. An upgrade parks a merge that duplicates a TOML table or a just recipe as a conflict, and drops the retired `_py.sh`/`install_hooks.sh` shims.

**The template is the canonical policy; this repo is a faithful *subset* of it.** The
scaffolded output is the product and gates itself most strictly. The repo adopts the gates
that earn their keep on a small, single-language (Python) scaffolder repo and documents the
rest as deliberately not adopted — the same declared-divergence discipline the semi-scaffold
sync uses (`tools/sync_agents_from_templates.py`, PI-685).

## Repo required-check set (source of truth)

The `ci-gate` job in `.github/workflows/ci.yml` must require exactly these contexts. The
drift-guard test asserts this list equals `ci-gate.needs`:

<!-- required-gates: checks, test, wheel-smoke, secret-scan, shellcheck -->

- `checks` — ruff check + mypy `--strict` + pip-audit, across the full Python matrix
- `test` — the suite sharded into 4 parallel jobs (pytest-split), single Python version per PR; the full matrix runs nightly (PI-762, `nightly.yml`)
- `wheel-smoke` — build the wheel, scaffold from it, assert no unrendered placeholders / exec bits
- `secret-scan` — gitleaks full-history scan
- `shellcheck` — shellcheck over rendered scaffold scripts

## CI clustering policy (jobs & workflows) — #589

"Consolidate the checks" splits into two things that pull opposite ways; only one
is worth doing.

**DO — one required check.** The `ci-gate` aggregator is the endorsed cluster:
many jobs run and show individually, exactly one context (`ci-gate`) gates the
merge. Already in place. This is the whole of "reduce what blocks a merge."

**DON'T — merge jobs into one mega-job.** Collapsing `lint-and-test` /
`secret-scan` / `shellcheck` / `wheel-smoke` into a single job is a regression:
- kills parallelism (they run concurrently on separate runners; serialized, wall-clock = sum, not max — directly fights time-to-merge),
- can't span OSes (`macos-portability` needs its own runner),
- loses failure isolation (one red X instead of "gitleaks vs shellcheck"),
- loses per-piece conditional/scheduled triggers,
- a flaky step re-runs the whole blob (no per-job re-run).

**DON'T — merge the workflow files.** Folding `validate-pr` / `review-status` /
`board-automation` into `ci.yml` doesn't reduce the visible rows (jobs still
render separately) and it widens the permission scope (board/review jobs need
`projects`/`statuses` write), entangles triggers, and enlarges the blast radius
of a single YAML error (#719).

**Supersedes the original #589 proposal.** #589 first suggested regrouping jobs
into ~3 workflow files to get GitHub checks-UI headings. That's the "merge the
workflow files" move above — investigating it showed it doesn't reduce the visible
rows and costs permission scope + trigger clarity, so we deliberately *don't* do
it. Closing #589 with this policy is the reasoned resolution, not a dropped
requirement: the cognitive-load goal is met by the one-required-gate model plus
the drift guard, without the file reshuffle.

**Adopted low-risk wins (both surfaces):** `concurrency: cancel-in-progress` on
`ci.yml` — a new PR push cancels the superseded run, saving runner-minutes on
review-cycle churn. `cancel-in-progress` is gated to pull-request events (its
value is `${{ github.event_name == 'pull_request' }}`), so scheduled
(nightly/weekly) and base-branch-push runs are never cancelled — schedule-safe,
so the template ships the same form. The group key includes `github.event_name`
so push/schedule/PR runs don't share a group and serialize.

**Considered, not adopted — a composite "setup" action.** The only step repeated
across jobs is `Install uv` (5×, identical pinned SHA); renovate keeps those pins
in sync automatically, so extracting a composite action adds indirection for
negligible DRY gain. Revisit if per-job setup grows.

## Agent rules and what holds them

[`contracts/agent-rules.tsv`](https://github.com/VytCepas/yard/blob/main/contracts/agent-rules.tsv) has one row per rule in
`templates/base/AGENTS.md.tmpl`: the files that hold it and `block`, `warn` or `none` with the
reason. `tests/policy/contracts/test_agent_rules_table.py` keeps it true.

The checks outside that file, per stack (`just lint`):

| Check | Python | Node | Go | Rust |
|---|---|---|---|---|
| Task `## Validation` block | warn | warn | warn | warn |
| Added comment blocks | block | block | block | block |
| Import layers | block, off until `.agents/layers.toml` has layers | none: ESLint `no-restricted-imports` can, not configured | none: golangci-lint `depguard` can, not configured | none: no tool in the scaffold |
| Exact exit codes | block | none | none | none |
| Every test file is collected | block | none | none | none |

The CI job that lints checks out full history, and with `CI` set the comment check fails when it
finds no base to compare with. The Go job calls both scripts itself, not `just lint`.

## Inventory & decisions

Decision legend: **keep** (unchanged), **promote** (make stronger / adopt onto the repo),
**demote** (advisory), **drop**. "Template" = scaffolded output; "Repo" = this repo's own CI.

| Gate | Template | Repo | Decision | Rationale |
|---|---|---|---|---|
| PR `Reuse:` and `Docs:` lines | ✅ blocking in `validate-pr` (ready PRs; lifecycle on) | — | **keep** template | Makes AGENTS.md's 'Reuse before you write' and 'Read the docs for the installed version' checkable at the moment a PR leaves draft: the body must carry both lines with a value, and the unfilled template fails. It checks that a decision was recorded, not that it was right; review judges that. The repo does not adopt it: its own PR template and `validate-pr` predate the rule and its PRs are scaffolder changes. |
| `ci-gate` aggregator | ✅ single required check | ✅ single required check | **keep** both | One gate, matrix-rename-robust. |
| ruff `check` (lint + `S`/bandit) | ✅ blocking | ✅ blocking | **keep** both | Lint + in-linter SAST. |
| ruff `format --check` | ✅ in `just lint` | ✅ in `just lint` (PI-772) | **done** (promoted) | Repo now dogfoods the format gate it ships; CI's `checks` job runs `just lint` (check + format-check). |
| mypy `--strict` | ✅ blocking | ✅ blocking | **keep** both | Type gate, dogfooded (#639). |
| Exact exit codes (test contract rule 2) | ✅ in `just lint` (Python) | ✅ in `just lint` | **keep** both | `check-test-contract.py exit-codes` fails an assertion that accepts any non-zero exit; ratchet at zero, an exemption needs a reason on the line (#1052). |
| Test discovery (test contract rule 4) | ✅ in `just lint` (Python) | ✅ in `just lint` | **keep** both | `check-test-contract.py discovery` fails a file under `tests/` defining a test that a full `pytest --collect-only` never reaches (#1053). |
| Stop / TaskCompleted gate (#1163) | ✅ `stop-gate.sh` runs `just test-quick` when files changed; red blocks the stop | — | **keep** template | A turn cannot end on red tests; `stop_hook_active` always passes so it cannot loop; `PROJECT_INIT_STOP_GATE=0` turns it off (ADR-032). |
| Review record before a push (#1023) | ✅ `pre-push`, opt in: `agent-review required` in `.agents/ship.config` of the pushed commit or of origin's default branch, and `gate-review` on PATH | — (this repo's `ship.config` has no such line) | **new** | A plain `git push` skipped the review that `gate-push` asks for. Without the line or the tool the hook is silent, so a scaffold needs neither. Tags, deletions and docs-only branches owe no review; a `gate-review` that crashes or says nothing refuses the push. This repo's own hook only asks `gate-push` for a recorded lint pass. |
| Validation contract (#1163, #1154) | ✅ `check-test-contract.py validation --warn` on `.agents/tasks/*.md`, in `just lint` of every stack | — | **keep** template | A missing or empty `## Validation` block is reported, not blocking; drop `--warn` to block, `PROJECT_INIT_VALIDATION_CHECK=0` turns it off. Lint never runs the rows; `--run` does. |
| Import layers (#1163) | ✅ in `just lint` (Python; empty `.agents/layers.toml` = off) | — | **keep** template | `check-layers.py` fails a cross-layer import and names the fix. |
| Comment policy (#1163) | ✅ ruff `ERA` (Python), no forced `D`; `check-comments.py` in `just lint` of every stack | — | **keep** template | More than 3 added comment lines in a row fails unless `comment-ok: <why>`; configurable in `.agents/comments.toml`. Rust `///`, a Go block on a declaration and scaffold-owned dirs (`.agents/`, `.claude/`, `gates/`, `vendor/`) are not judged. |
| Readiness level (#1163) | ✅ `project-init doctor --readiness` / `--fleet` | — | **keep** template | L0 to L4; branch protection is read from GitHub, "not checked" when unreadable. |
| Naming standard ratchet | ✅ in `just lint` (`just naming`; Go CI runs the script as its own step) | ✅ in `just lint` (`just naming`) | **promote** (repo adopts) | `gates/naming-check.sh` judges names with harbor's vendored `lint-name.sh` (`vendor/naming/`, no harbor checkout in CI) against a committed `gates/naming.baseline`: a new finding fails, a fixed one must be deleted from the baseline, and no vendored package or harbor means `UNCHECKED`, exit 3. A scaffold baselines the template's own findings; `upgrade --accept-new naming-gate` seeds the repo's current ones (harbor#967). Where the project's own files share a finding, the seed holds their form as one row (`data/*.tab`, `shops/*/Shop.toml`; `gates/baseline-match.sh`), so the next file of that form passes and a new form is red; what the scaffold laid makes no form (harbor#1961: seven of twelve sound changes to adopted projects were refused for their names alone). Rules whose lists are the standard's own stay out of a scaffold: test folders, and, unless the repo has a `naming-words.tsv`, words, file endings (every `.rs` file of a Rust project was a finding), and names that begin with a number or are a date (`letters/2026-10`, harbor#1966). The repo runs the shipped gate in place (`NAMING_ROOT=. sh templates/base/gates/naming-check.sh`) with its own `naming-exemptions.tsv` and `gates/naming.baseline`. |
| uv/bun toolchain ratchet (yard#1154) | ✅ in `just lint` (`just toolchain`) | ✅ in `just lint` (`just toolchain`; the Go CI job runs the script as its own step) | **promote** (repo adopts) | `gates/toolchain-check.sh` applies in a scaffold (`.agents/config.yaml`) wherever a `package.json` (bun) or `pyproject.toml`/`requirements*.txt` (uv) exists, lockfile or not; elsewhere where `uv.lock` or `bun.lock`/`bun.lockb` exists. It flags bare `pip install`, `python -m venv`, `pipx`, `npm`/`yarn`/`pnpm` install, ci, run, pack, publish, `npx`, and a `package-lock.json`, `yarn.lock` or `pnpm-lock.yaml` beside a bun-owned `package.json` (in a scaffold: any `package.json`), in Dockerfiles, workflows, justfile, Makefile, `*.sh` and `package.json`; `uv pip` and `bunx` pass. A baseline (`gates/toolchain.baseline`, `--seed`) holds today's findings: a new one fails, a fixed one must be deleted. The matcher is a separate script (`gates/toolchain-match.sh`, `--uv`/`--bun`, stdin ok) so a write-time rule can call it. A scaffold and `upgrade --accept-new naming-gate` seed the baseline. The repo runs the shipped gate in place (`TOOLCHAIN_ROOT=.`). |
| Docs front matter and generated files (harbor#1434, #1435) | ✅ in `just lint` (`just docs-check`, strict) | ✅ in `just lint` (`just docs-check`, ratchet) | **promote** (repo adopts) | `gates/doc-check.sh` runs the vendored `doc-shape.sh` (every `docs/**/*.md` carries `kind`, `owner`, `status`; a `generated-by:` header equals its `contracts/fresh-checks.tsv` row both ways) and `doc-fresh-verify.sh` (each listed generated file equals a fresh regeneration: CODEOWNERS, the naming MANIFEST, the code map and its `.claude/` copy). A scaffold ships the gate as a ratchet (yard#1154): `gates/doc.baseline` holds today's doc-shape findings, a new one fails and a fixed one must be deleted from the baseline (`--seed` adopts and holds forms as the naming gate does, `--strict` ignores the baseline); a stale generated file is always red. This repo runs it strict (`DOC_ROOT=.`). JSON and byte-mirror outputs cannot carry the header and stay guarded by their own tests. |
| Test coverage floor | ✅ 70% blocking (×4 langs) | ✅ 85% nightly (PI-765) | **done** (promoted) | Gated in the nightly full-suite run (accurate single-process); 85% keeps headroom below ~92%. Per-PR shards stay ungated (a floor there needs a cross-shard combine for little gain). |
| pip-audit (SCA) | ✅ blocking | ✅ blocking | **keep** both | Dependency CVE scan. |
| gitleaks secret-scan | ✅ CI + pre-commit | ✅ CI + pre-commit (PI-767) | **keep** both | CI scans full history (blocking); a git pre-commit hook scans the staged diff locally (fail-open). The repo previously scanned only in CI — the local half was the parity gap. **PI-933: the template's CI now runs the pinned gitleaks BINARY, not `gitleaks/gitleaks-action`** — the action refuses to run on an organisation-owned repo without a `GITLEAKS_LICENSE` key, so every org scaffold was born with a permanently red secret-scan that failed *without scanning*. The binary has no licence gate and is what `just scan` and the pre-commit hook already run, so all three surfaces now agree. The download is checksum-verified against the release's own manifest before it executes, and the version carries a `# renovate:` marker because no built-in manager sees a version literal in a shell step. **This repo's own `.github/workflows/ci.yml` still uses the licensed action** — it works today because `VytCepas` is a personal account, and it becomes the same permanent red the day this repo moves under an organisation. Tracked separately; not changed in PI-933's PR, because it is a required check on this repo. |
| wheel-smoke | — (repo-specific) | ✅ blocking | **keep** repo | Proves the built wheel scaffolds; no template analogue. |
| zizmor workflow lint | ✅ blocking | ✅ in the test suite | **keep** | #1188. The repo checks the rendered templates with the same pinned release (`test_workflow_safety.py`); its own workflows are not yet linted. |
| semgrep SAST | ✅ advisory | ✅ advisory (PI-769) | **done** (promoted) | Semantic SAST over the scaffolder's `src/`; advisory (not in ci-gate) until calibrated, matching the template. |
| license-scan | ✅ advisory | ✅ advisory (PI-769) | **done** (promoted) | Deny GPL/AGPL via `just license`; advisory while the deny-list is calibrated. |
| scorecard | ✅ weekly cron, advisory | ❌ | **keep** template; **not adopted** by repo | OSSF posture score is low-ROI on a solo scaffolder repo. |
| fuzz | ✅ nightly cron, advisory | ❌ | **keep** template; **not adopted** by repo | Property/fuzz targets are a per-project concern, not this repo's. |
| Mutation gate | ✅ nightly, 80% kill (Python) | ❌ | **keep** template; repo uses the on-demand skill | Test-strength on the repo is covered by the `verify-test-strength` skill (#747, PR #756); a nightly mutation *gate* on this repo is not worth the runtime. |
| Container/Dockerfile/trivy | ✅ advisory (delivery only) | ❌ (repo ships no image) | **n/a** to repo | Repo has no container surface. |
| Strict posture register (`contracts/posture.tsv`, ADR-031, #1144) | ✅ every scaffold, all four languages | ✅ blocking test (`tests/policy/contracts/test_posture_register.py`) | **new** | The register is the one statement of the strictest posture a scaffold starts at. The repo's test reads its rows and fails when a fresh python/node/go/rust scaffold falls below one, or when a row is neither checked by it nor listed as live-only (`github.ruleset`, `hooks.installed` need the live repo). A fleet posture checker is the reader for live repos; this test is the scaffold-time half. |
| Server-side protection (`setup-github.sh`) | ✅ hard for every profile: branch protection (1 approval, `enforce_admins`) + owner-binding ruleset, applied by default | — (a script, not a CI gate; this repo's own copy is synced from the template) | **promote** (was org-only) | ADR-031 supersedes ADR-013 §5. Advisory only with a recorded `is_enforcement_lowered: true`. The script reads the live state first and never lowers it (exit 3 without `--allow-lowering`), refuses a non-default branch under hard (exit 2), and exits 1 naming GitHub's error when a layer is not applied or the live state is unreadable. `watch-pr.sh` refuses every admin-merge under hard. |
| Language detection on an existing tree | ✅ refuses a `--language` that leaves a root marker's language unchecked, or two root languages; names nested markers | — | **new** | A tree adopted as `none` while it was a TypeScript app got none of the node checks. Root markers decide; nested ones (e.g. `frontend/package.json`) are named on stderr, not refused, because they are usually their own project. |

## The four known gaps — decisions

1. **ruff format** — **done** (PI-772): the repo's `just lint` now runs `ruff format --check`
   (a one-time `ruff format .` reformat preceded it), and CI's `checks` job invokes `just lint`,
   so the repo dogfoods the format gate its python scaffold ships. (#726 was a separate
   *template* audit — no format-*check* in some languages — already resolved by PR #728.)
2. **Coverage floor** — **done** (PI-765): the repo is gated at **85%** via
   `--cov-fail-under=85` in the nightly full-suite run (`nightly.yml`), where coverage is
   measured accurately in one process. Per-PR CI shards the tests (PI-762), so each shard sees
   only a slice — a per-PR floor would need a cross-shard combine for little benefit. The
   template keeps its per-language 70% (a fresh scaffold's baseline).
3. **Security-scan parity** — **done** (PI-769 semgrep + license-scan; PI-767 gitleaks
   pre-commit): the repo now runs semgrep + license-scan as advisory jobs (not in
   `ci-gate.needs`), plus a local gitleaks pre-commit. scorecard/fuzz stay template-only (see
   table).
4. **Test-strength** (#747) — **resolved**: the `verify-test-strength` skill ships and is the
   on-demand mechanism for both repo and output; the template additionally runs a nightly
   mutation gate. No repo mutation *gate* is added (calibrated-not-maximal).

## Deliberately not adopted by this repo

Documented so their absence is a decision, not an oversight:

- **scorecard** — OSSF Scorecard posture reporting; low ROI for a single-maintainer scaffolder.
- **fuzz** — fuzz/property targets are a scaffolded-project concern; this repo has no fuzz surface.
- **mutation gate** — test-strength is exercised via the `verify-test-strength` skill on demand
  rather than a nightly CI gate on this repo.
- **container/trivy/hadolint** — the repo publishes a wheel, not an image.

## CI cost note

The repo's required path is `checks` (lint/typecheck/audit) plus a 4-way sharded `test` job
(PI-762: pytest-split, race-free, ~5min→~1.5min wall-clock) and three light jobs (wheel-smoke,
gitleaks, shellcheck). The advisory scans (semgrep, license) run in parallel off the critical
path and do not extend `ci-gate` wall-clock. The full Python matrix and coverage floor run
nightly (`nightly.yml`), not per-PR.

**Levers applied.** Test wall-clock: sharded parallel jobs (repo, PI-762). Runner-minutes:
per-PR runs one Python version, the full matrix runs nightly — in the repo (PI-762) and, for
scaffolded projects, the template resolves its matrix per event (PI-761: floor on PR/push,
full window on the nightly `schedule`). Review-cycle churn: `concurrency: cancel-in-progress`
on PR pushes (PI-589). None of these drop a gate — the nightly run restores full-matrix
testing and coverage within a day.
