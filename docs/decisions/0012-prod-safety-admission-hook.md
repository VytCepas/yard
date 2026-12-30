---
kind: decision-record
owner: @VytCepas
status: accepted
alias: D-12
date: 2026-06-12
supersedes: -
superseded_by: -
---

# ADR-012: Prod-safety guard — deny-table guardrail, credential separation as boundary

- Status: Accepted
- Date: 2026-06-12
- Implements: #168

## Context

Autonomous agent sessions ("auto mode") can execute destructive commands —
`terraform destroy`, `kubectl delete`, `DROP DATABASE`, cloud-CLI deletes —
that never pass the git/CI enforcement boundary (ADR-007 covers commits,
pushes, and merges; it cannot see an `aws s3 rb`). The PI-127 heredoc
false-positive episode showed that command-pattern matching is a cat-and-
mouse game, so any solution must be honest about what it can guarantee.

## Decision Outcome

Two layers, with explicitly different strength claims:

**1. `prod_guard.py` — a deterministic guardrail** (PreToolUse on Bash,
scaffolded into every project and shipped in the `project-init-workflow`
plugin):

- A deny-table of destructive patterns (terraform destroy, kubectl/helm
  delete, aws/gcloud/az deletes, SQL DROP/TRUNCATE, recursive force-remove
  outside the project, `gh repo delete`, docker prune).
- Permission-mode-aware: interactive sessions get `permissionDecision:
  "ask"` (a human confirms); fully autonomous sessions
  (`bypassPermissions`) get a hard `block` — there is no human to ask.
- Escape hatch: `safety.allow` in `.agents/config.yaml` — a JSON list of
  regex patterns for known-safe contexts, audited in git like any config.
- Fail-open on internal errors: a guardrail must never brick a session.

**2. Credential separation — the actual boundary** (documented in the
scaffolded `secrets.md` and `AGENTS.md`): agent sessions hold dev/staging
credentials only; production credentials are injected exclusively into
review-gated CI deploy jobs. A guard cannot delete what the session cannot
reach. This is the only claim strong enough to call a guarantee.

## Rejected

- LLM-based command classification — violates the determinism rule and
  adds latency to every Bash call.
- Hard-blocking in interactive mode — a present human is a better judge
  than a regex; "ask" preserves their authority.
- Environment auto-detection heuristics (kube context names, profile
  sniffing) — fragile; the explicit `safety.allow` list is auditable.

## Consequences

- Every scaffolded project flags destructive operations out of the box;
  plugin distribution (ADR-010) propagates new deny patterns without
  re-scaffolding.
- The deny-table will produce occasional false positives; `safety.allow`
  and the interactive "ask" path keep the cost one keystroke.
- Docs must keep stating the guardrail-vs-boundary distinction wherever
  the guard is mentioned, so nobody mistakes pattern-matching for safety.

## Update (PI-394)

`prod_guard.py` moved to the always-scaffolded `base` layer (was `fallback`)
so it ships to plugin-mode targets too, and the shared
`agent_guard_adapter.py` now runs it for the non-Claude surfaces
(Codex/Cursor/Antigravity), not just Claude. Those surfaces are
non-interactive, so the adapter invokes prod_guard in autonomous mode →
destructive commands **block** outright (no "ask" path on a surface that
can't render one). Still a guardrail, not a boundary: git/CI + credential
separation remain the guarantee (ADR-007).

## Update (PI-906)

The deny-table's class list above described infrastructure destruction. Two
extensions, both because running the live table against real data-stack
commands showed the gap rather than reasoning about it:

**Data-plane destruction.** BigQuery removal and truncation, `--replace`
overwrites, GCS recursive removal in both spellings, SQL `DELETE FROM` and
`MERGE`, and dbt writes against a production target. A `--replace` load and a
`dbt run` on a `table` materialisation destroy the prior contents as surely as
a `DROP`; the verb reading like an ordinary write is the reason they were
missed. One of these was a defect in an existing rule, not a gap:
`gcloud storage rm -r` carries no `delete` token, so the `gcloud delete` rule
that appears to cover GCS never saw the modern spelling of emptying a bucket.

**Access mutation, which is not destruction.** IAM binding changes, policy
replacement, service-account key creation, bucket ACL changes, and GTM
container publish. *Granting* access is not destructive and so was never
modelled, but where an identity is shared it changes other people's reach
without their knowledge, and it is the least reversible thing in the table.
Grants are narrowed to owner/editor/admin so routine reader grants stay
unflagged; removals and wholesale policy replacement are flagged
unconditionally.

The posture is unchanged — `ask` interactively, `deny` in autonomous modes —
and it is load-bearing here, because these verbs have legitimate routine uses.
`dbt run --full-refresh --target dev` is ordinary work, so the dbt rules
require a production target to be *named*: the cost is that a profile whose
default target is prod is not reached, and naming the target is the supported
way to be protected.

Two limits stated rather than papered over. The GTM rule matches a `curl` in a
Bash call; the same publish through a non-Bash tool or an MCP server bypasses
it entirely, and the durable control is a GTM-side permission. And **the
false-positive rate of the new rules is unmeasured, not zero** — `bq` and
`dbt` traffic is too rare in this repo's corpus to establish a rate. What is
measured is that the rules fire zero times on the known-good corpus in
`tests/admission/contracts/test_prod_admission_hook.py`, which grew a negative case for every
rule added.

## Update (PI-893)

A second class joins the deny table: **reading a secret-bearing file**. It
destroys nothing, which is why it was outside the original model, and the
scaffold's whole secret apparatus turned out to be write/commit-oriented —
gitleaks and the pre-commit gate stop you *committing* a secret, `.gitignore`
stops you *tracking* one, and nothing stopped reading one in Bash. The
contents land in the transcript, are re-sent on every following turn, and
outlive the session.

Two controls ship together because neither covers the other. `permissions.deny`
in the scaffolded `settings.json` closes the `Read` **tool**; it cannot close
Bash, because a permission rule matches a tool's arguments and Bash's argument
is one opaque string. The hook closes Bash.

It lives in `prod_guard.py` rather than a sibling hook, which is a deviation
from how PI-893 proposed it. The check needs the identical machinery — the
config walk with its symlink refusal, `safety.allow`, ask/deny-by-mode,
fail-open — and a second copy of security-critical code is the drift this repo
keeps finding. Extending this hook also reaches the non-Claude surfaces through
`agent_guard_adapter.py` for free. The cost is that the module's name now
understates its scope, which its docstring says out loud.

The posture is deliberately narrow: name, metadata and directory-entry
operations are not reads, writing a secret file is not exposure (the values
came from the session, they did not enter it), and the four documented
example spellings stay readable. This is still a guardrail. A base64
round-trip, an unusual reader, or any non-Bash tool walks past it; credential
separation remains the boundary.

## Update (auto mode)

Auto mode joins the modes in which the guard refuses instead of asking. Claude
Code puts a hook's `ask` to the person at the prompt in auto mode too, and the
prompt has no time limit. "A present human is a better judge than a regex"
still holds, but auto mode is what people choose in order to leave.

Measured on one long session: the guard asked 42 times, each question was
answered with yes, and the work stood still for 18 of 40 hours. In most of them
the word it fired on stood in a text that the command only wrote to a file. A
refusal takes no time, reaches the model with its reason, and names a way that
passes: write that text with the file tool.

A refusal that nobody can lift must not fire on harmless work, so two shapes
stop firing: what `--exclude=` leaves out of a `tar`, `grep` or `rsync` (with a
blank for the `=` too, except behind an option that may take it as a value), and
the field names in a `jq` program that stands before the other words. Text inside
a mixed command stays judged, because the hook cannot tell which text something
else runs.

The person keeps the last word: `safety.allow`, or running the command
themselves.

`package_guard` and the pre-edit issue guard refuse in auto mode the same way.
The package guard has no allow list: its refusal says that the person can run
the command, or that the checked name goes into the dependency file and is
installed from there. The second way is open to the model as well, so for a
name that exists the guard asks for a second look and does not stop it.
