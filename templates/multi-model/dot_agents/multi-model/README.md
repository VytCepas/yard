# Multi-model switching (claude-code-router)

This directory is the opt-in **multi-model** overlay (ADR-016, epic #315). It lets
you drive other models **through the Claude Code harness** — one terminal, live
`/model` switching, and automatic cost-routing (cheap model for background work)
— without changing any of this project's standards, hooks, or CI guardrails.
Those run below the model and stay identical whichever model you point at.

## Files

- `config.json` — the [claude-code-router (CCR)](https://github.com/musistudio/claude-code-router)
  config template: providers (Claude / DeepSeek / Kimi / Gemini / Ollama) and `Router`
  cost defaults. This is the **seed** for the machine-global config at
  `~/.claude-code-router/config.json` (CCR is machine-level, not per-project).
- `.env.example` — provider API-key slots. Copy to `.env` (gitignored) and fill in.
- `../scripts/setup-models.sh` — one-time installer: installs CCR (pinned below
  3.x), seeds the global config from `config.json` + your `.env`, optionally pulls
  local Ollama models sized to your RAM, and wires your shell so plain `claude`
  routes through CCR. It never starts the router and leaves your Claude Code
  settings as it found them; `--help` changes nothing.
- `../scripts/models.sh` — day-2 helper: `list` / `add` / `rm` models (Ollama +
  cloud) after setup, editing the global CCR config via `jq` (needs `jq`; warns
  below the ~7B tool-calling floor).

## Quick start

```bash
cp .agents/multi-model/.env.example .agents/multi-model/.env   # then fill in keys
.agents/scripts/setup-models.sh                                # one-time setup
claude                                                          # opens as usual
/model deepseek,deepseek-v4-flash                              # switch, context kept
/model ollama,qwen3-coder:30b
/model anthropic,claude-opus-4-8                               # back to Claude
```

## Provider notes

- **Claude / DeepSeek / Kimi / Gemini / Ollama** are seeded CCR providers (or have no
  first-party harness), so routing them through CCR is appropriate. Gemini's
  translation is less battle-tested — Antigravity (`agy`) is the higher-fidelity
  alternative (Gemini CLI was retired 2026-06-18).
- **OpenAI's Codex** performs better in its own native harness (`--agents codex`) and
  is **not** seeded — add it to `config.json` only if you want it in the `/model`
  switcher. See the [model-switching guide](../docs/guides/using-multi-model.md).
- **Ollama** is local and gated on hardware: a ~24–32B agent-tuned model is the
  practical floor for reliable tool-calling; anything below ~7B loops on
  "Invalid tool parameters".

Reverting is clean: stop using CCR (plain `claude` against Anthropic) or
`rm ~/.claude-code-router/config.json` to remove it entirely.
