# Using Memory

Two complementary memory systems work together in this project.

## `.agents/memory/` — Agent recall

Small, structured facts that agents read at the start of each session.

- **Index:** `memory/MEMORY.md` — one line per memory file, loaded every session
- **What the user said that still holds:** `memory/user-rules.md` — one row each, added before the work it came with, loaded every session
- **Files:** `memory/<topic>.md` with frontmatter (`name`, `description`, `type`)
- **Types:** `user`, `feedback`, `project`, `reference`
- **When to write:** Learning something reusable that would save time next session

Quick-save via slash command:
```
/save-memory <fact>
```

## `.agents/vault/` — Human workspace

Exploratory notes, session logs, design sketches. Managed in Obsidian.

- **Sessions:** `vault/sessions/YYYY-MM-DD.md` — written by the `/session-summary` skill
- **Decisions:** `vault/decisions/` — working notes before a decision solidifies
- **Knowledge:** `vault/knowledge/` — concepts, research, architecture explorations

## The one-way flow

When an exploratory vault note becomes a real decision:

1. Record it in `docs/decisions/` with the `add-decision-record` skill
2. Commit and push
3. Delete or summarise the vault note (avoid duplication)

Agents read `docs/decisions/` — not vault — for authoritative decisions.
