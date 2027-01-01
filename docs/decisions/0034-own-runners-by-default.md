---
kind: decision-record
owner: @VytCepas
status: accepted
alias: D-34
date: 2026-12-31
supersedes: -
superseded_by: -
---

# ADR-034: A private repo's checks run on its own runners, before the merge only

- Status: Accepted
- Date: 2026-12-31
- Implements: [#1226](https://github.com/VytCepas/yard/issues/1226)
- Relates to: ADR-007 (CI binds, local hooks do not), ADR-031

## Context

A private scaffold ran its checks on GitHub's paid machines, and again after the merge on code the pull request had already tested. `CI_RUNS_ON` (PI-666) was an escape hatch for the day the minutes ran out: by then every check had stopped.

## Decision

- `ci_runner` in `.agents/config.yaml` says where a private repo's checks run. A new project gets `self-hosted`. A project that never recorded a choice keeps `hosted`: moved without a registered runner, its checks would queue and never start.
- A public repo always uses GitHub's machines. They are free there, and a fork's code must not run on a private machine.
- The checks run on the draft pull request. `promote-review.sh` and `finish-pr.sh` take it out of draft only when `CI gate` is green on its current head.
- After a merge only `merged-check` runs. It starts the rest when the merged tree is not the tree the pull request tested, and on any doubt.
- `CI gate` writes the tree it tested as a notice on its own check, and `merged-check` compares with that. The branch head's tree is not it: CI tests the head merged into its base (#1228).
- `finish-pr.sh` says so when no runner is online. A workflow cannot: its token may not list runners.

## Rejected

- **A result posted from a developer's machine.** Anyone who can push can post one, so the required check would prove nothing.
- **Tests in the pre-push hook.** `--no-verify` skips it, and #1149 took them out because they used every core on each push.
- **A separate workflow file for the check after a merge.** An upgrade offers a new file as an optional addition; declining it would leave the default branch unchecked with no message.

## Consequences

- A new private project needs a runner before its first pull request.
- Each update of a branch that fell behind runs the checks again, on the project's own runners.
- Deploys, Scorecard, the workflows pinned for their token (board, review status) and the two Docker jobs of `ci.yml` (image build, Dockerfile lint) stay on GitHub's machines and still cost minutes. A runner may have no Docker; `CI_RUNS_ON` moves the Docker jobs to one that has it.
