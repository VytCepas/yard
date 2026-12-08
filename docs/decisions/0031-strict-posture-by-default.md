---
kind: decision-record
owner: @VytCepas
status: accepted
alias: D-31
date: 2026-11-28
supersedes: -
superseded_by: -
---

# ADR-031: Every profile starts at the strictest posture; enforcement is hard by default

- Status: Accepted
- Date: 2026-11-28
- Implements: [#1144](https://github.com/VytCepas/yard/issues/1144)
- Supersedes in part: [ADR-013](0013-distribution-governance-model.md) §5, the
  advisory enforcement of the `individual` and `standalone` profiles
- Relates to: ADR-007 (hard enforcement is server-side only), ADR-021 (the
  lifecycle tier)

## Context

ADR-013 §5 made enforcement **advisory** for the `individual` and `standalone`
profiles and **hard** only for `org`, "to keep the default install
frictionless". In practice that meant: `setup-github.sh` applied classic branch
protection only when `--protect` was passed, with `enforce_admins: false` and
zero required approvals; the owner-binding repository ruleset (empty
`bypass_actors`) was applied only under `org`; and `watch-pr.sh` admin-merged
past the protection on every other profile. A repository's posture was decided
by which profile it happened to default to, and lowered by omission.

The operator decided on 2026-11-28 that every new project, in every language
Yard supports (python, node, go, rust), starts at the strictest safety and
quality posture, whatever the profile. The posture is written down as one
register, [`contracts/posture.tsv`](https://github.com/VytCepas/yard/blob/main/contracts/posture.tsv), which a
checker reads rather than restating.

A second gap fed the same outcome: scaffolding into an existing tree recorded
`language: none` for a tree that was plainly a TypeScript app, so none of the
node lint, type and CI checks were scaffolded.

## Decision

1. **Enforcement is `hard` for every profile.** `project.enforcement` in
   `.agents/config.yaml` renders `hard` for `individual`, `standalone` and `org`
   alike. The profile still decides delivery and updates (ADR-013 §1–§4, §6,
   §7 stand); it no longer decides enforcement.
2. **Protection is applied by default.** `setup-github.sh` applies the repo
   merge policy, classic branch protection (one approving review, stale
   approvals dismissed, threads resolved, strict required checks,
   `enforce_admins: true`, no force-push, no deletion) and the
   `project-init-baseline` repository ruleset with an empty bypass list, without
   `--protect`. `--protect` is still accepted and changes nothing.
3. **A lower posture is explicit and recorded, never by omission.** The only
   route is `--enforcement advisory` (at scaffold, or on `upgrade`), which
   records `enforcement: advisory` plus `is_enforcement_lowered: true` in
   `.agents/config.yaml` and the scaffold record. The scripts read the visible
   lines and are advisory only when both are present; a bare `advisory` line
   (the old default), an absent line, anything else reads as `hard`. An upgrade raises a recorded `advisory` that carries no
   `is_enforcement_lowered` to `hard`, because before this decision `advisory` was
   the default, not a choice.
4. **`setup-github.sh` never lowers live protection, and fails loudly.** It
   reads the live branch protection and ruleset first, because the config comes
   from whichever checkout runs it: a stricter live approval count is kept, and
   an advisory config that would drop `enforce_admins`, approvals or the
   existing ruleset is refused (exit 3) unless `--allow-lowering` is passed —
   which takes effect only with the recorded marker and never deletes the
   ruleset. A live state it cannot read (protection, the ruleset list or the
   ruleset itself) stops the run before any write, so a lower value is never
   written blind. A protection layer GitHub did not accept ends the run non-zero
   with GitHub's own error; a plan without rulesets is named as that only when
   GitHub's message says so. Under hard enforcement the branch argument must be
   the default branch (exit 2 otherwise): the ruleset binds `~DEFAULT_BRANCH`, so
   protecting another branch would put the two layers on different branches.
5. **Admin-merge is refused under hard enforcement.** `watch-pr.sh` refuses
   every admin path (`--admin`, `--no-review`, exhausted review cycles) unless
   the posture was lowered explicitly.
6. **An existing tree's languages decide the scaffold.** A root
   `package.json`/`tsconfig.json` means node, `pyproject.toml`/`setup.py`/
   `setup.cfg` python, `go.mod` go, `Cargo.toml` rust. With no `--language`,
   the one language found is used and named on stderr; a `--language` (flag or
   wizard answer) that leaves a present language out is refused; two languages
   at the root are refused, since a scaffold renders one language's checks.
   A marker of another language up to three levels below the root
   (`frontend/package.json`) is named on stderr, not refused: it is usually its
   own package, scaffolded as its own project, and refusing would make every
   such monorepo un-adoptable. Dependency and build trees are not searched.
   Never a silent `none`.

## Consequences

- **No admin bypass, so a repository with one human needs a second identity to
  approve.** GitHub refuses self-approval and the bot reviewers submit
  `COMMENTED`, never `APPROVED`. The workable shape is that the PR is authored by
  an agent's GitHub App identity and the human approves it; a human-authored PR
  in a one-human repo cannot merge. This reverses PI-715's zero-approval default
  for solo repos, which survives only under an explicitly recorded advisory
  posture.
- The default install is no longer frictionless: `setup-github.sh` now changes
  repository settings on every run. It still needs admin permission and still
  warns, never fails, where the plan has no rulesets.
- Existing repos reach the posture through `project-init upgrade --apply` plus a
  re-run of `setup-github.sh`; the 1.2.3 migration note says so.
- A polyglot repository with two languages at its root cannot be scaffolded as
  one project until the templates render more than one language's checks.

## Out of scope

- The posture checker itself (the fleet's reader of `contracts/posture.tsv`).
  This decision commits the register and makes the scaffold meet it.
- `setup-environment-protection.sh`'s production-reviewer gate, which stays keyed
  on the `org` profile.
