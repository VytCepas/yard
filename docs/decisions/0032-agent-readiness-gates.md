---
kind: decision-record
owner: @VytCepas
status: accepted
alias: D-32
date: 2026-12-20
supersedes: -
superseded_by: -
---

# ADR-032: Agent-readiness gates: a Stop gate, a validation contract, layers, short comments, a readiness level

- Status: Accepted
- Date: 2026-12-20
- Implements: [#1163](https://github.com/VytCepas/yard/issues/1163)
- Relates to: ADR-007 (hooks are advisory; git hooks and CI bind), ADR-031

## Context

"Done" in a scaffold was defined only by pre-commit, pre-push and CI, so an agent
could end its turn on red tests. A task carried no checkable acceptance contract.
No import-layer rule existed. Ruff `D` forced a docstring on every public
function, which agents fill with a restatement of the signature, and nothing
limited long comment blocks, which agents use to justify a workaround. `doctor`
checked wiring, not whether a repo is ready for an agent, and it did not read
branch protection.

## Decision

1. **Stop gate.** `stop-gate.sh` runs on `Stop` and `TaskCompleted`. When the
   working tree has changes it runs `just test-quick`; on red, Stop gets
   `{"decision":"block"}` with the last 40 lines and TaskCompleted gets exit 2.
   `stop_hook_active` always passes, so an unfixable test cannot loop. Off with
   `PROJECT_INIT_STOP_GATE=0`; the command is overridable with `PROJECT_INIT_STOP_GATE_COMMAND`.
2. **Validation contract.** The task template (`.agents/templates/task.md`)
   carries a `## Validation` table of `command | expected` rows
   (`exit N` or `contains: <text>`) written before the code.
   `check-test-contract.py validation [--run]` rejects a missing block, an empty
   row or an unfilled placeholder, and with `--run` executes the rows.
3. **Layers.** `.agents/layers.toml` declares layers and what each may import;
   `check-layers.py` (Python repos, in `just lint`) fails a cross-layer import
   and names the fix. Empty means off. Other languages use their own tool with
   the same table.
4. **Comments.** Ruff `D` is no longer selected and `ERA` (commented-out code)
   is. `check-comments.py` (in `just lint`) fails a change that adds more than
   three consecutive comment lines, unless the block carries `comment-ok: <why>`.
   Configurable by `max_block_lines` in `.agents/comments.toml`; a project that
   wants docstrings adds `D` back to its `select`. Reason: a comment is a short
   why, not a place to argue for a workaround.
5. **Readiness.** `doctor --readiness` prints L0 to L4 (tests exist, lint green,
   reproducible env, `ci-gate` required on the default branch); `--fleet` runs it
   over a list of repos. A criterion that cannot be read is "not checked" and
   stops the climb; it is never counted as passed. `doctor` itself reports
   branch protection as PASS or FAIL when readable and SKIP ("not checked")
   otherwise.

## Consequences

- Existing scaffolds pick the gates up with `upgrade`; the plugin version moves
  to 0.10.7 so installs refresh.
- A repo that relied on forced docstrings re-adds `D`.
- The comment gate reads the diff against `origin/main`'s merge-base; with no
  such ref it passes, and CI judges.
- Not done here: a TypeScript or Go layer-rule renderer; the table is the
  contract and each language maps it to its own tool.
