---
kind: decision-record
owner: @VytCepas
status: accepted
alias: D-35
date: 2027-01-01
supersedes: D-9, D-16, D-18, D-19, D-26
superseded_by: -
---

# ADR-035: The scaffold ships only what projects use

- Status: Accepted
- Date: 2027-01-01
- Implements: [#1230](https://github.com/VytCepas/yard/issues/1230)
- Supersedes: ADR-009 (Graphify), ADR-016 (model routing), ADR-018 (AI governance), ADR-019 (observability), ADR-026 (RAG engine)
- Narrows: ADR-004 and ADR-024 (no vault, one memory tier), ADR-015 (Cloud Run only, no IaC), ADR-017 (Codex only)
- Relates to: ADR-025 (descriptor contract)

## Context

Yard had grown an option for most things a project might want. A count over the fifteen projects that record a scaffold found no project with Graphify, RAG, the Obsidian presets, OpenTofu, a deploy target other than Cloud Run, or any agent surface beyond Claude, Codex and Ollama. AI governance and observability were on in two projects and model routing in one; nobody had run the usage report in December. Every one of them still cost templates, tests and upgrade work on each change.

## Decision

Removed, with their templates, flags, wizard steps, docs and tests:

- the Obsidian vault, Graphify and RAG, and the presets `obsidian-only`, `obsidian-graphify` and `governed`
- the Cursor, Antigravity, Amp and Junie surfaces
- OpenTofu, and the deploy targets `fly`, `k8s`, `registry` and `custom`
- AI governance, the observability report with the hooks' self-log, and model routing
- the skills `diagram`, `session-summary`, `status` and `report-upstream-issue`
- the weekly bump of pinned third-party tools, whose one entry was the model router

Kept although little used: Go and Rust, by the operator's decision.

A removed flag fails and names this record. It is not accepted in silence.

## What happens to an existing project

- `upgrade` drops the retired options from the record and says which it found. An old agent, deploy target or memory stack maps to what still ships.
- In a project that also uses Codex, it says that the guard no longer blocks in Cursor or Antigravity. Without Codex the old guard files are left as they were and still block.
- It keeps the ignore rules of a removed option while files they cover are still there.
- It deletes nothing. Files those options wrote stay in place and are listed as no longer rendered. Notes in `.agents/vault/` and files in `.agents/governance/` are still never copied into `.claude/`.
- The descriptor contract stays at v2, which only ever adds. The schema keeps the old stack names and fields, marked retired, so a descriptor written before this record stays valid.

## Rejected

- **Off by default, but kept.** That was the state of most of these, and the cost was the same.
- **Contract v3 without the old names.** It would break every project that has not upgraded, and every reader at once, for no gain.

## Consequences

- An option comes back through its own issue, with the project that needs it.
- A project that relied on a removed part keeps its files and owns them from now on.
