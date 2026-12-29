# Memory Schema

`lint-memory.sh` enforces this; `MEMORY.md` indexes every file.

Each memory file carries frontmatter `name`, `description` (one line) and `type`: `user` (the human's role and preferences), `feedback` (a correction, with **Why** and **How to apply**), `project` (current-state facts, with **Why** and **How to apply**) or `reference` (a pointer to an external system). Name files `<type>-<slug>.md`.

What the user said that holds beyond one request is a row in `user-rules.md`, the one table: every session reads all of it. Anything else is one fact per file, under 100 lines (`LINT_MEMORY_MAX_LINES`). Not here: anything derivable from the repo or `git log`, task state, or what `CLAUDE.md` already says.

Assert only what is mechanically checkable or will not change (a rationale, a decision and its date). Point at the file that owns a volatile value instead of copying it.
