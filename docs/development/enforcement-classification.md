---
kind: explanation
owner: @VytCepas
status: unreviewed
---

# Hybrid enforcement — enforced vs overridable

- Status: reference (#251); implements ADR-013 as revised by ADR-031, grounded in ADR-007.
- Date: 2026-06-18; revised 2026-11-28 (#1144)

project-init's guardrails are **hybrid** (ADR-007): only some bind server-side.
Since ADR-031 the *hard* layer binds by default for **every** profile; it is
lowered only by an explicit `--enforcement advisory`, recorded as
`is_enforcement_lowered: true` in `.agents/config.yaml`.

## Classification

| Guardrail | Class | Mechanism | Binds whom |
|---|---|---|---|
| Required CI checks (lint/test, secret scan) | **enforced (hard)** | ruleset / branch protection — required status checks | everyone (empty bypass) |
| Pull-request review required | **enforced (hard)** | ruleset `pull_request` rule | everyone |
| No force-push / no branch deletion | **enforced (hard)** | ruleset `non_fast_forward` + `deletion` | everyone |
| Conversation resolution | **enforced (hard)** | ruleset / branch protection | everyone |
| DAG workflow lifecycle gate | advisory | Claude/git hooks | the agent / committer (bypassable) |
| Commit-message format | advisory | commit-msg hook + CI title check | committer (the CI check is the real gate) |
| Lint-on-edit | advisory | PostToolUse hook | the agent only |

Only **server-side** controls (CI required checks + rulesets / branch protection)
are true gates (ADR-007). Agent/git hooks are fast-feedback UX, not a boundary.

## Every profile: the hard layer binds by default

- **Rulesets, applied directly to the repo.** A ruleset with an empty
  `bypass_actors` binds owners/admins too, and classic branch protection is
  applied with `enforce_admins: true` and one required approval. Forks do **not**
  inherit branch/tag rulesets, so each repo gets them directly: `setup-github.sh`
  applies both without a flag (`--protect` is still accepted).
- **No admin bypass.** `watch-pr.sh` refuses `--admin` under hard enforcement —
  merge via auto-merge / the merge queue under the required checks instead. A repo
  with one human approves from a second identity (an agent's App authors the PR).
- **Required workflows** use the org ruleset "require workflows" rule (Enterprise
  Cloud / GHES); Team-tier orgs fall back to required status checks.

## Availability by tier (per the support matrix)

| Primitive | Team | Enterprise Cloud | GHES |
|---|---|---|---|
| Branch protection / branch+tag rulesets / push rulesets | ✅ | ✅ | ✅ |
| Org rulesets targeting repos | ✅ | ✅ | ✅ |
| "Require workflows" ruleset rule | ⚠️ likely Enterprise-only | ✅ | ✅ |
| Merge queue (private/internal) | ⚠️ → Enterprise Cloud | ✅ | ✅ |

`setup-github.sh` feature-probes the rulesets API and degrades gracefully (warns,
falls back to branch protection) where a primitive is unavailable. See the
[enterprise support matrix](enterprise-github-support-matrix.md) for sources.
