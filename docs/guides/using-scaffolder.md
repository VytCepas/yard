---
kind: how-to
owner: @VytCepas
status: unreviewed
---

# Using project-init in Your Project

project-init scaffolds a `.agents/` folder into any project so that Claude Code (and other agents) have memory, documentation, hooks, and GitHub workflow infrastructure ready from day one.

---

## 1. Install (once)

```bash
curl -sSL https://raw.githubusercontent.com/VytCepas/project-init/main/install.sh | bash
```

Installs `uv` if missing, clones the repo to `~/.local/share/project-init`, and writes a `/project-init` slash command into `~/.claude/commands/`.

---

## 2. Two Ways to Scaffold

### Option 1 — Inside Claude Code (interactive)

In any Claude Code session, run:

```
/project-init
```

The wizard asks for project name, language, memory stack, and MCPs — then scaffolds `.agents/` in the current project directory.

### Option 2 — From a shell (non-interactive, for CI or scripting)

```bash
cd your-project
uvx --from ~/.local/share/project-init project-init . \
  --non-interactive \
  --preset obsidian-only \
  --name my-app \
  --description "A short description" \
  --language python
```

The most-used flags:

| Flag | Values | Default |
|------|--------|---------|
| `--preset` | `core`, `auto`, `obsidian-only`, `obsidian-graphify`, `governed` (see `--list-presets`) | (asked interactively) |
| `--language` | `python`, `node`, `go`, `rust`, `none` | `none` |
| `--python-version` | `3.11`, `3.12`, `3.13`, `3.14` | `pyproject.toml`'s `requires-python` floor, else `3.11` |
| `--memory` | `none`, `auto`, `obsidian-only`, `obsidian-graphify`, `obsidian-graphify-rag` | the preset's tier |
| `--lifecycle` | `github`, `none` | `github` |
| `--review-cycles` | `0` (no review control), `1`, `2`, … | `2` (requires `--lifecycle github`) |
| `--strict` | flag (fail on unrendered placeholders) | off |

A **review cycle** is one pass of the merge gate: push → the review agents comment
→ you resolve → they re-review. `--review-cycles` sizes how many `watch-pr.sh`
runs before it stops asking for another. `0` disables review control and merges on
green CI — it is *not* an admin override, so an approval policy still blocks the
merge. Whatever the count, the merge rule is the same: once the agents' comments
are resolved (or none arise), the PR is free to merge. Change it later in
`.agents/config.yaml`, or per-run with `PI_REVIEW_CYCLES`.

`--python-version` is the single source for "what Python is this project on": it
pins `mise.toml`'s toolchain, `mypy.ini`'s typeshed baseline, and the floor of the
CI test matrix to one value. On a greenfield scaffold the wizard asks. Once your
`pyproject.toml` declares `requires-python`, that file is authoritative — CI
re-derives the matrix from it on every run — so the wizard stops asking, and a
`--python-version` that contradicts it is rejected rather than half-applied.
To move an existing project, edit `requires-python` and re-run `project-init upgrade`.

The full surface (delivery/deploy/IaC overlays, governance, observability,
multi-model, agents, license, profile, …) is documented by `project-init --help`
and the [README](https://github.com/VytCepas/project-init#readme); machine-readable
preset discovery via `project-init --list-presets --json`.

---

## 3. Choosing a Preset

A preset is just a starting bundle — every piece can still be declined or
added individually at the prompts (or later, see §7).

| Preset | When to use |
|--------|-------------|
| **core** | Leanest: the agentic base layer with **no memory backend** and no vault. |
| **auto** | Flat agent-memory files in `.agents/memory/` — no Obsidian vault. |
| **obsidian-only** | Small to medium projects. Plain markdown vault, no external APIs needed. Human-friendly and agent-readable. **Recommended default.** |
| **obsidian-graphify** | Code-heavy projects. Adds a Graphify code knowledge graph agents query before grepping. No API keys for IDE use (ADR-009). |
| **governed** | obsidian-only plus the AI-governance policy layer (for projects that build/operate an AI system). |

Start with `obsidian-only` when in doubt. Move up or down the memory ladder
later with `project-init add memory <stack> --target . --apply` (a stack name:
`auto`, `obsidian-only`, `obsidian-graphify`, `obsidian-graphify-rag`; or
`remove memory`) — it merges without overwriting your existing memory or
vault content.

---

## 4. What Gets Created

```
your-project/
├── AGENTS.md                    # Canonical agent instructions (most agents read this)
├── CLAUDE.md                    # Claude Code entry point — redirects to AGENTS.md
└── .agents/
    ├── project-init.md          # Workflow and conventions
    ├── config.yaml              # Record of wizard answers
    ├── settings.json            # Claude Code hooks
    ├── memory/
    │   ├── MEMORY.md            # Grep-able memory index
    │   ├── SCHEMA.md            # Memory type definitions
    │   ├── project-context.md   # Starter: project goals
    │   └── user-rules.md        # What you said that still holds; read in every session
    ├── vault/                   # Obsidian vault — open this dir as vault root
    │   ├── log.md               # Operational log (auto-appended by hooks)
    │   ├── decisions/           # Architecture Decision Records
    │   ├── design/              # Design notes
    │   ├── sessions/            # Session summaries
    │   └── knowledge/           # Reference material
    ├── docs/                    # Agent-readable reference docs
    ├── hooks/                   # Deterministic safety hooks
    ├── scripts/                 # GitHub lifecycle scripts
    ├── skills/                  # Slash commands (/start-task, etc.)
    ├── rules/                   # Language-specific agent rules
    └── agents/                  # Sub-agent persona specs
```

Plus `.github/` additions: CI workflows, issue templates, PR template, board automation.

---

## 5. Day-to-Day Usage

### Agent Entry Point

Agents read `CLAUDE.md` first. It links to:

- `.agents/project-init.md` — workflow conventions, GitHub issue/PR patterns
- `.agents/memory/MEMORY.md` — memory index (context without loading every file)
- `.agents/docs/` — development guides; decision records are in `docs/decisions/`

Keep `CLAUDE.md` updated with project-specific rules as conventions emerge.

### Memory System

Memory lives in `.agents/memory/`. Four types:

| Type | What goes here |
|------|---------------|
| `user` | Team role, preferences, expertise |
| `feedback` | What approaches worked or failed |
| `project` | Current goals, deadlines, key decisions |
| `reference` | Where to find things (dashboards, issue trackers, etc.) |

Each memory is a markdown file with YAML frontmatter. `MEMORY.md` is the index — agents grep it without loading every file.

Run `/session-summary` at the end of each session to record what was done and update memory.

### Obsidian Vault

Open `.agents/vault/` as the vault root in Obsidian to get wikilinks, graph view, and Templater templates for ADRs, session notes, design notes, and knowledge entries.

Session notes land in `vault/sessions/` via `/session-summary` — a running operational log.

Write an ADR for every non-obvious architectural decision. Future agents will understand why choices were made.

### Hooks

Wired in `.agents/settings.json`:

| Hook | Trigger | Purpose |
|------|---------|---------|
| `pre-commit-gate.sh` | Pre-commit | Runs lint and format before every commit |
| `github_command_guard.sh` | git/gh commands | Steers toward lifecycle scripts |

Security enforcement is agent-agnostic (ADR-007): a gitleaks `pre-commit`
git hook scans staged changes for secrets, `commit-msg`/`pre-push` git hooks
gate the lifecycle (install once per clone with
`.agents/scripts/install-hooks.sh`), and CI mirrors both with a
`secret-scan` job and the `validate-pr` workflow. Claude-side guidance comes
from the official `security-guidance` plugin, enabled in `settings.json`.

### Skills (Slash Commands)

| Skill | Purpose |
|-------|---------|
| `/start-task` | Create GitHub issue + branch + draft PR |
| `/session-summary` | Save session note and update memory |
| `/github-workflow` | Load PR lifecycle instructions |
| `/add-hook` | Add a new hook to `settings.json` |
| `/add-decision-record` | Record an architectural decision (MADR template) |
| `/add-command` | Create a new slash command |
| `/audit` | Review for security and quality issues |

Use `/start-task` before any non-trivial work — one issue, one branch, one PR keeps work traceable.

---

## 6. Graphify (Optional — Code-Heavy Projects)

If you chose `obsidian-graphify`, run the one-time setup and build the graph:

```bash
.agents/scripts/setup-graphify.sh   # installs the CLI, skill, and post-commit hook
# then inside your agent: /graphify .
```

The graph rebuilds incrementally per commit; agents query `graphify-out/graph.json` before grepping (see `.agents/rules/graphify.md`). No API keys needed for IDE use.

---

## 7. Common Customization

**Add a hook**: run `/add-hook` or edit `.agents/settings.json` directly. Scripts go in `.agents/hooks/`.

**Add a slash command**: run `/add-command`. Creates a `SKILL.md` in `.agents/skills/<name>/`. Register it in `.agents/skills/index.md`.

**Upgrade to current templates**: `project-init upgrade .` reports drift between
your project and the current templates (nothing is touched); `project-init
upgrade . --apply` re-renders, 3-way-merging files you edited and parking real
conflicts as `<file>.new` siblings. Re-running the wizard itself is also safe
anytime — it never overwrites `memory/` or `vault/` content.

**Plugin vs `--no-plugin`**: by default a scaffold is *plugin-first* — its
`settings.json` references the `project-init-workflow` / `project-init-lifecycle`
plugins, so hook/skill updates arrive through the plugin marketplace. Pass
`--no-plugin` to copy everything into `.agents/` instead (offline or
no-marketplace-trust environments).

**Add or remove a whole concern later**: to opt into a tier you declined at init —
or drop one you no longer want — use `add` / `remove` instead of re-running the
wizard. They toggle one concern and re-render the shared wiring:

```bash
project-init add governance --target . --apply        # opt into a declined tier
project-init add memory obsidian-only --target . --apply
project-init remove lifecycle --target . --apply       # drop a concern
```

Concerns: `lifecycle`, `governance`, `observability`, `multi-model`, `docs`,
`renovate`, `memory <stack>`. Both default to a **dry-run** (report only) until you
pass `--apply`, which requires a clean git tree.

`remove` deletes only the files it scaffolded unchanged — your edits are kept. And
`remove memory` **keeps your notes** (`memory/`, `vault/`) by default; to also move
or delete that source data, add `--export <dir>` (move it out first) or `--purge`
(delete it — destructive, commit first so git can recover it):

```bash
project-init remove memory --target . --apply --export ~/notes-backup
project-init remove memory --target . --apply --purge
```

---

## 8. Validation After Scaffolding

```bash
# Verify hooks are in place
ls .agents/hooks/

# Lint memory index integrity
bash .agents/scripts/lint-memory.sh

# Confirm pre_commit_gate fires
git commit --allow-empty -m "test: verify hooks"
```

---

## 9. Troubleshooting

| Problem | Fix |
|---------|-----|
| `/project-init` not found | Re-run install script; check `~/.claude/commands/project-init.md` exists |
| `uv: command not found` | Add `export PATH="$HOME/.local/bin:$PATH"` to shell profile |
| `bunx: command not found` when adding MCPs | `curl -fsSL https://bun.sh/install \| bash` |
| Hooks don't fire on commit | Check `python3 --version`; hooks need `python3` on PATH |
| `native Windows shell ... is not supported` | Native Windows (Git Bash, MSYS2, Cygwin) is refused. Run inside WSL2, from the WSL filesystem (#1070). |
| Unrendered `{{...}}` in output | Re-run with `--strict` to surface the missing variable |
| `lint-memory.sh` reports errors | Each file in `memory/` needs a matching entry in `MEMORY.md` |
| CRLF line ending errors on WSL | Edit and commit from inside WSL, not from the Windows side |
