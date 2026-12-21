# project-init — agent notes

This repo is a **scaffolder**: it produces a `.agents/` layout inside *other* projects. Nothing here runs as a long-lived service. [AGENTS.md](AGENTS.md) redirects here; [README.md](README.md) is the user-facing behaviour.

**`templates/` is the product.** `src/`, `.agents/` and this repo's CI are scaffolding for it. A fix that lands only in this repo's `.agents/` or `justfile` helps one project; the same fix in `templates/` ships to every project generated. When a defect exists in both places, fix the template first and say in the PR whether the repo's own copy needs it too. Guidance for agents working *on* the scaffolder goes here; guidance for agents in *every scaffolded project* goes in `templates/base/AGENTS.md.tmpl`.

**Scaffolder source ≠ scaffolded project.** The hooks and scripts under `.agents/` here are development infrastructure for this repo. A scaffold gets a richer set from `templates/` (pre-commit gate, gitleaks, the lifecycle pre-push gate; ADR-007). A script or skill referenced in `templates/` but absent under `.agents/` here is expected, and this repo is not always a good example of its own output. Do not infer template behaviour from this repo's config: read `templates/`, or scaffold into a temp dir and look.

Before any GitHub issue, branch, push, PR, review, CI or merge work, read [.github/copilot-instructions.md](.github/copilot-instructions.md) and load `.agents/skills/github_workflow/SKILL.md`. Branch `<type>/PI-<n>-<slug>`, PR title `type(PI-N): desc`, body includes `Closes #N`.

## Conventions

- **Deterministic and small.** Copy and render are pure file ops, never an LLM call. `tomllib` and `argparse` before any new dependency.
- **`just --list` is the command surface.** While iterating use `just test-quick`; run the full `just test` once at the end.
- **Edit sources, not generated files.** `templates/base/justfile.tmpl` comes from `uv run python tools/generate_justfile.py --write`. `.claude/` mirrors `.agents/` (`just sync-claude`). Files shared with `templates/` are edited there, then `just sync-agents` (the semi-scaffold, PI-685). `.agents/docs/CODE_MAP.md` is the module index (`just code-map`): read it before grepping `src/`.
- **A template change is tested by scaffolding into a temp dir**, in the focused `tests/<area>/` module for that behaviour.
- **A new optional concern needs its wizard explainer** (ADR-023): chooser, `WIZARD_CONCERN_FLAGS` entry, `--help` and README copy.
- **A payload edit under `plugins/` bumps its `plugin.json` version** (PI-881), or existing installs keep the stale cache.
- **Verify the premise before planning against it.** An issue, an audit note or a tool's documented behaviour is a claim. Say what you checked and how.
- **Prove a new guard can fail**: break what it guards, watch it go red, restore, and say so in the PR.
- **Personal `~/.claude/skills/` copies of shared skills** (e.g. `diagram`) live outside this repo. Port an edit both ways in the same session; `just skill-drift` reports drift but never gates.
- **This file is a word budget** (`tests/context/contracts/test_context_budget.py`). Before adding a line, check whether a test, hook or lint already holds it; if one does, point at it instead.

## Reference (on demand)

[`docs/development/repo-reference.md`](docs/development/repo-reference.md) — CI optimisation, the skill-vs-hook-vs-agent table, non-goals.
[`docs/development/quality-gates.md`](docs/development/quality-gates.md) — every gate with its keep/promote/demote/drop decision and the required-check set; update it in the same PR as a gate change.
