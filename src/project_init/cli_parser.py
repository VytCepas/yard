"""project-init CLI argument parser and pre-scaffold input validators.

`_build_parser()` defines the full argparse surface; the validators reject bad
flag combinations (a `--python-version` with no Python, a target that is a file,
an undecodable existing config) before any files are written. Extracted from
__main__.py so the spine stays orchestration-only (PI-794). Imports constants
from variables; the WIZARD_*_FLAGS enumerations pair with the parser so
test_wizard_explanations.py can partition every flag into concern-or-mechanical.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path, PureWindowsPath

from project_init import __version__
from project_init.variables import (
    ENFORCEMENT_LEVELS,
    SUPPORTED_PYTHON_VERSIONS,
    ScaffoldInputs,
    _declared_python_floor,
    _text_field_error,
    deploy_identity_error,
    detect_languages,
    detect_nested_languages,
)

_MCP_RETIRED = (
    "the scaffold ships no third-party MCP servers (operator decision 2026-11-26): "
    "the vendoring standard refuses MCP servers referenced unpinned or run resident, "
    "and browser automation belongs to a pinned CLI, not an MCP server. Remove the "
    "flag; a project that needs an MCP server can add its own."
)


def _reject_retired_mcp_flags(args: argparse.Namespace, parser: argparse.ArgumentParser) -> None:
    """Fail loudly on --mcps / --browser, which no longer select anything."""
    used = [f for f, v in (("--mcps", args.mcps is not None), ("--browser", args.browser)) if v]
    if used:
        parser.error(f"{' and '.join(used)} removed: {_MCP_RETIRED}")


def _reject_python_version_without_python(
    flag: str | None, language: str | None, parser: argparse.ArgumentParser
) -> None:
    """Refuse --python-version on a non-Python scaffold.

    Every python_floor consumer is gated on the `python` flag, so the value
    would render nowhere and a typo or wrapper bug would pass unnoticed
    (PR #713 review). Only checkable when --language is explicit; the wizard
    drops the flag with a warning instead, since language is chosen later.
    """
    if flag and language and language != "python":
        parser.error(
            f"--python-version {flag} requires --language python "
            f"(got --language {language}); nothing would consume the value."
        )


def _reject_conflicting_python_version(
    flag: str | None, target: Path | None, parser: argparse.ArgumentParser
) -> None:
    """Refuse a --python-version that contradicts a declared Python floor.

    project-init does not own pyproject.toml or .python-version, and the
    scaffolded CI matrix derives from requires-python whenever it exists.
    Honoring the flag anyway would pin mise.toml/mypy.ini to one version while
    CI tested another — mypy would green-light syntax the oldest tested CPython
    cannot run (PR #713 review). #847 extends the same rule to an existing
    .python-version pin. One value or none: make the user reconcile.
    """
    if not flag:
        return
    declared = _declared_python_floor(target)
    if declared and declared != flag:
        parser.error(
            f"--python-version {flag} conflicts with the Python floor "
            f"({declared}) declared by pyproject.toml/.python-version. The CI "
            f"matrix follows the declared floor (requires-python when present, "
            f"else the recorded floor), so mise.toml and mypy.ini would pin "
            f"{flag} while CI tested {declared}. Align the declaration with "
            f"{flag}, or drop --python-version to adopt the declared {declared}."
        )


def _describe_languages(detected: dict[str, list[str]]) -> str:
    return ", ".join(f"{lang} ({', '.join(markers)})" for lang, markers in detected.items())


def _resolve_language_from_tree(
    args: argparse.Namespace, target: Path, parser: argparse.ArgumentParser
) -> dict[str, list[str]]:
    """Make --language agree with the languages an existing *target* already holds.

    A tree scaffolded as ``none`` while it was a TypeScript app got none of the
    node checks (contracts/posture.tsv, config.language). So: one language
    detected and no --language → adopt it and say so; a --language that
    contradicts the tree, or two languages at the root, → refuse. Never a
    silent ``none``. Returns what was detected, for the post-wizard check.
    """
    detected = detect_languages(target)
    if not detected:
        return detected
    found = _describe_languages(detected)
    if len(detected) > 1:
        parser.error(
            f"{target} holds more than one language at its root: {found}. project-init "
            "scaffolds one language per project, so the checks for the others would be "
            "missing. Scaffold each language's code as its own project directory, or "
            "remove the marker files that do not belong."
        )
    (only,) = detected
    if args.language is None:
        args.language = only
        sys.stderr.write(f"note: {target} holds {found}; scaffolding as --language {only}.\n")
    else:
        _reject_language_tree_mismatch(args.language, detected, target, parser)
    return detected


def _reject_language_tree_mismatch(
    language: str,
    detected: dict[str, list[str]],
    target: Path,
    parser: argparse.ArgumentParser,
) -> None:
    """Refuse a chosen language that leaves a language present in *target* unscaffolded."""
    missing = {lang: m for lang, m in detected.items() if lang != language}
    if missing:
        parser.error(
            f"--language {language} leaves {target} under-checked: it holds "
            f"{_describe_languages(missing)}, whose lint, type and CI checks would not "
            f"be scaffolded. Pass --language {next(iter(missing))}."
        )


def _prog() -> str:
    """The command typed: `yard` (the repo's name, harbor #966) or `project-init`, kept one minor version."""
    return "yard" if PureWindowsPath(sys.argv[0]).stem == "yard" else "project-init"


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog=_prog(),
        description="Scaffold agentic-development infrastructure into a project.",
        epilog=(
            "Subcommands:\n"
            "  project-init upgrade [target] [--apply]        re-render from the "
            "recorded config and report drift (PI-142)\n"
            "  project-init add|remove <concern> [--target DIR]  toggle an overlay "
            "on an existing scaffold (#528)\n"
            "  project-init preset new <name> --extends <base>  author a company "
            "preset (#252)\n"
            "  project-init new <target> --kind <repo-kind> [--adopt] [--dry-run]  create "
            "or adopt a repo with the kit its kind inherits (harbor#1436)\n"
            "To scaffold INTO a directory whose name matches a subcommand, pass a "
            "path (e.g. ./upgrade), not the bare name."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument(
        "target",
        nargs="?",
        default=".",
        help="Target directory (default: current directory)",
    )
    p.add_argument("--preset", help="Preset name (skip interactive selection)")
    p.add_argument("--name", help="Project name")
    p.add_argument("--description", help="One-line project description")
    p.add_argument(
        "--language",
        choices=["python", "node", "go", "rust", "none"],
        help="Primary language/runtime",
    )
    p.add_argument(
        "--python-version",
        metavar="X.Y",
        choices=list(SUPPORTED_PYTHON_VERSIONS),
        help=(
            "Target CPython for a Python project — pins mise.toml, mypy.ini, and "
            "the CI matrix floor to one version "
            f"(choices: {', '.join(SUPPORTED_PYTHON_VERSIONS)}; "
            "default: pyproject.toml's requires-python floor, else "
            f"{SUPPORTED_PYTHON_VERSIONS[0]}). Rejected if it contradicts a "
            "declared requires-python."
        ),
    )
    p.add_argument(
        "--delivery",
        metavar="MODEL",
        default=None,
        # No argparse `choices`: resolve_delivery() validates so the documented
        # aliases (service-or-app, prototype-or-none) are accepted, not rejected
        # before normalization (PR #332 review).
        help=(
            "How the project is delivered (ADR-015): library (published package), "
            "service (deployed app — gets the container parity bundle), prototype "
            "(default — single trunk, nothing env-specific). service needs a "
            "language."
        ),
    )
    p.add_argument(
        "--deploy",
        metavar="TARGET",
        default=None,
        # Validated by resolve_deploy(); only meaningful for delivery=service.
        help=(
            "Deploy overlay for a service (ADR-015, opt-in): none (default — your "
            "platform/PaaS owns deploy, or not yet), cloud-run, fly, k8s, registry "
            "(publish image only), or custom. Requires --delivery service."
        ),
    )
    p.add_argument(
        "--deploy-app",
        default="",
        help=(
            "deploy identity: the app/service name for the descriptor deploy "
            "block (default: the project slug). Schema pattern [A-Za-z0-9._-]+."
        ),
    )
    p.add_argument(
        "--deploy-region",
        default="",
        help=(
            "deploy identity: the region for the descriptor deploy block "
            "(default: us-central1). Schema pattern [A-Za-z0-9._-]+."
        ),
    )
    p.add_argument(
        "--deploy-health-url",
        default="",
        help=(
            "deploy identity: HTTP health-check URL the orchestrator probes "
            "(default: empty = no probe)."
        ),
    )
    p.add_argument(
        "--iac",
        metavar="TOOL",
        default=None,
        # Validated by resolve_iac(); independent of delivery.
        help=(
            "Infrastructure-as-Code overlay (ADR-015, opt-in): none (default) or "
            "opentofu (emits an HCL skeleton + plan-on-PR workflow; apply is "
            "manual/gated). OpenTofu is the license-safe default vs BUSL Terraform."
        ),
    )
    p.add_argument(
        "--multi-model",
        action="store_true",
        help=(
            "Scaffold the opt-in multi-model switching overlay (ADR-016): a "
            "claude-code-router config + setup-models.sh installer to run other "
            "models (DeepSeek/Kimi/Ollama) through the Claude Code harness with "
            "live /model switching and background cost-routing. Clean by default."
        ),
    )
    p.add_argument(
        "--governance",
        action="store_true",
        help=(
            "Scaffold the opt-in AI-governance overlay (ADR-018): governance-as-"
            "code. Ships an AI usage policy, approved-tools / data-handling / "
            "code-provenance docs, a NIST RMF crosswalk, a system-card template + "
            "example, a generated AIBOM, and a CI gate (governance_gate.py, "
            "wired into the merge gate) that never passes on silence: it stays "
            "red until a real SYSTEM_CARD.md or a dated NO_AI_SYSTEM.md "
            "declaration exists — adopting NIST AI RMF / EU AI Act conventions. "
            "Off by default."
        ),
    )
    p.add_argument(
        "--observability",
        action="store_true",
        help=(
            "Scaffold the opt-in observability overlay (ADR-019): a file-based "
            "usage report. Parses Claude Code transcript JSONL plus a guarded "
            "hook self-log into a stdlib HTML report — no Docker, no OTEL, no "
            "egress. Off by default."
        ),
    )
    p.add_argument(
        "--memory",
        choices=[
            "none",
            "auto",
            "obsidian",
            "obsidian-only",
            "obsidian-graphify",
            "obsidian-graphify-rag",
        ],
        default=None,
        help=(
            "Memory backend (#466, #497, ADR-024) — a superset ladder: none (no memory — "
            "the vault-free `core` preset), auto (flat agent-fact files in .agents/memory/, "
            "no vault — pure files, installs nothing), obsidian (auto PLUS a human "
            "Obsidian vault; alias for obsidian-only), obsidian-graphify (obsidian "
            "PLUS a derived code knowledge graph for agents), or obsidian-graphify-rag "
            "(tier 3 — graphify PLUS a keyless on-device semantic/vector recall surface; "
            "run .agents/scripts/setup-rag.sh to install cocoindex-code — no API key, no "
            "container; worth it only at multi-project / monorepo scale). Overrides the "
            "preset's default."
        ),
    )
    p.add_argument(
        "--unevaluated-memory-tiers",
        action="store_true",
        default=bool(os.environ.get("PROJECT_INIT_UNEVALUATED_MEMORY_TIERS")),
        help=(
            "Unlock memory tiers above 0 (obsidian vault, Graphify graph, RAG) in the wizard and silence "
            "the warning an explicit tier prints. No evaluation shows they improve agent recall yet "
            "(ADR-033), so tier 0 (auto) is the default. Env equivalent: PROJECT_INIT_UNEVALUATED_MEMORY_TIERS=1."
        ),
    )
    p.add_argument(
        "--lifecycle",
        choices=["github", "none"],
        default=None,
        help=(
            "GitHub lifecycle tier (#476, ADR-021): github (default — ship the "
            "issue→branch→PR→review→merge automation: DAG guard hooks, lifecycle "
            "scripts, board/wiki/validation workflows, issue/PR templates, "
            "lifecycle skills) or none (decline it for a forge-agnostic or "
            "minimalist scaffold). Forge-portable quality hooks (commit-msg, "
            "gitleaks, lint/format gate, prod-safety) stay either way. Overrides "
            "the preset's default."
        ),
    )
    p.add_argument(
        "--review-cycles",
        metavar="N",
        type=int,
        default=None,
        help=(
            "Review-fix passes the merge gate runs before it stops asking for "
            "another (#714): 0 disables review control and merges on green CI, "
            "1 comments once then merges, 2 (default) re-reviews the resolved "
            "comments. Requires the GitHub lifecycle."
        ),
    )
    # Retired (operator decision 2026-11-26): the scaffold ships no third-party
    # MCP servers. Still parsed — hidden from --help — only so
    # _reject_retired_mcp_flags can fail loudly instead of argparse's generic
    # "unrecognized arguments"; a silent accept would hide a stale caller.
    p.add_argument("--mcps", default=None, help=argparse.SUPPRESS)
    p.add_argument("--browser", action="store_true", help=argparse.SUPPRESS)
    p.add_argument(
        "--license",
        choices=["mit", "apache-2.0", "proprietary", "none"],
        default="none",
        help="LICENSE file to render (default: none — no file)",
    )
    p.add_argument(
        "--owner",
        default="",
        help=(
            "Project owner/team: CODEOWNERS default owner (@user or "
            "@org/team), SECURITY contact, and LICENSE copyright holder"
        ),
    )
    p.add_argument(
        "--agents",
        # Default None (not "claude") so an explicit `--agents claude` is
        # distinguishable from an absent flag: in interactive mode the former
        # honors the claude-only request, the latter opens the surface chooser.
        # Non-interactive resolution falls back to "claude" (claude is always
        # included regardless).
        default=None,
        help=(
            "Comma-separated agents/surfaces the project supports: claude "
            "(always included), codex, ollama, cursor, antigravity, vscode, amp, "
            "junie. Codex gets a native overlay; antigravity gets an .agents/ "
            "skills layer + generated hooks; cursor gets generated hooks; "
            "amp/junie get a skills layer; vscode generates nothing extra (the "
            "Claude extension reads .claude/); ollama gets the portable AGENTS.md "
            "contract as a standalone surface (to run models with the full "
            "hooks/skills harness — "
            "local ones via Ollama, or cloud ones like DeepSeek/Kimi — route them "
            "through Claude Code with --multi-model) (PI-137, PI-366, PI-386, "
            "PI-397; antigravity hooks experimental)"
        ),
    )
    p.add_argument(
        "--mise",
        action="store_true",
        help=(
            "Render mise.toml pinning toolchain versions (mise owns versions "
            "only; uv/bun own deps, just owns commands, .env owns environment)"
        ),
    )
    p.add_argument(
        "--vscode",
        action="store_true",
        help=(
            "Render .vscode/extensions.json + minimal settings.json "
            "(format-on-save wired to the preset formatter; nothing personal)"
        ),
    )
    p.add_argument(
        "--devcontainer",
        action="store_true",
        help=(
            "Render .devcontainer/ (base image + toolchain bootstrap) for "
            "Codespaces, fresh clones, and remote agent sessions"
        ),
    )
    p.add_argument(
        "--no-docs",
        action="store_true",
        help=(
            "Skip the local docs-preview tooling config (#477, ADR-022): mkdocs.yml "
            "for a python project, typedoc.json for a node project. On by default; "
            "the per-language gate still applies (no docs config for go/none)"
        ),
    )
    p.add_argument(
        "--no-renovate",
        action="store_true",
        help=(
            "Skip renovate.json (#477, ADR-022): the Renovate dependency-update "
            "bot config. On by default — decline it if you use a different "
            "update mechanism or none"
        ),
    )
    p.add_argument(
        "--no-coauthor",
        action="store_true",
        help=(
            "Omit the `Co-Authored-By: Claude <noreply@anthropic.com>` trailer "
            "from scaffolded agent commit guidance and the optional bootstrap "
            "commit (#888). On by default — decline it for a clean history or "
            "org policy that forbids AI co-author trailers"
        ),
    )
    p.add_argument(
        "--bootstrap",
        action="store_true",
        help=(
            "After scaffolding, initialize the environment (#887): git init, "
            "install lifecycle hooks, uv init + just setup for python, and an "
            "initial commit. Idempotent (skips what is already done). Required "
            "for --non-interactive/automation, which never bootstraps on its own; "
            "the interactive wizard instead asks as its final question "
            "(defaulting to Yes)"
        ),
    )
    p.add_argument(
        "--no-plugin",
        action="store_true",
        help=(
            "Copy hooks/skills into the project and wire them in settings "
            "instead of relying on the project-init-workflow plugin "
            "(offline / no-marketplace-trust fallback; ADR-010 cutover)"
        ),
    )
    p.add_argument(
        "--profile",
        choices=["individual", "standalone", "org"],
        default=None,
        help=(
            "Distribution profile (ADR-013): individual (default — plugin-first, "
            "track upstream), standalone (copied-in, owner-driven, pinned), org "
            "(fork source-of-truth). Enforcement is hard for all three (ADR-031)"
        ),
    )
    p.add_argument(
        "--enforcement",
        choices=list(ENFORCEMENT_LEVELS),
        default=None,
        help=(
            "Enforcement posture (ADR-031): hard (default, every profile — branch "
            "protection and an owner-binding ruleset, no admin bypass). advisory "
            "lowers it and is recorded in .agents/config.yaml (is_enforcement_lowered) "
            "for a posture checker to report"
        ),
    )
    p.add_argument(
        "--ci-runner",
        choices=["self-hosted", "hosted"],
        default="self-hosted",
        help=(
            "Where a private repo's checks run (#1226): self-hosted (default: your own "
            "runners, no paid minutes; register one first) or hosted (GitHub's machines). "
            "A public repo always uses GitHub's"
        ),
    )
    p.add_argument(
        "--no-egress",
        action="store_true",
        help=(
            "Org no-egress mode: omit the external official marketplace "
            "(claude-plugins-official) and its plugins from scaffolded settings "
            "(ADR-013, #258). The project-init/fork marketplace is kept"
        ),
    )
    p.add_argument(
        "--non-interactive",
        action="store_true",
        help="Skip all prompts (requires --preset, --name, --description)",
    )
    p.add_argument(
        "--strict",
        action="store_true",
        help="Fail if any {{...}} placeholder survives rendering (PI-17)",
    )
    p.add_argument(
        "--list-presets",
        action="store_true",
        help="Print available presets and exit (machine-readable with --json) — for "
        "orchestrator-driven scaffolding (#510)",
    )
    p.add_argument(
        "--json",
        action="store_true",
        help="Emit a machine-readable JSON result to stdout instead of the human "
        "summary (scaffold result, or the preset list with --list-presets); for a "
        "root orchestrator driving project-init (#510)",
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return p


WIZARD_CONCERN_FLAGS: dict[str, str] = {
    "preset": "preset",
    "profile": "profile",
    "memory": "memory",
    "lifecycle": "lifecycle",
    "review_cycles": "review_cycles",
    "delivery": "delivery",
    "deploy": "deploy",
    "iac": "iac",
    "multi_model": "multi_model",
    "governance": "governance",
    "observability": "observability",
    "devcontainer": "devcontainer",
    "mise": "mise",
    "vscode": "vscode",
    "docs": "no_docs",
    "renovate": "no_renovate",
    "coauthor": "no_coauthor",
    "bootstrap": "bootstrap",
}


WIZARD_MECHANICAL_FLAGS: frozenset[str] = frozenset(
    {
        "help",
        "target",
        "name",
        "description",
        "language",
        "python_version",
        "owner",
        "deploy_app",
        "deploy_region",
        "deploy_health_url",
        "license",
        "agents",
        "mcps",  # retired; rejected by _reject_retired_mcp_flags
        "browser",  # retired; rejected by _reject_retired_mcp_flags
        "no_plugin",
        "no_egress",
        "enforcement",
        "ci_runner",
        "non_interactive",
        "unevaluated_memory_tiers",
        "strict",
        "list_presets",
        "json",
        "version",
    }
)


def _require_non_interactive_args(
    args: argparse.Namespace, parser: argparse.ArgumentParser
) -> None:
    """Fail fast when --non-interactive is missing one of its required flags."""
    missing = []
    empty = []
    for value, flag in (
        (args.preset, "--preset"),
        (args.name, "--name"),
        (args.description, "--description"),
    ):
        if value is None:
            missing.append(flag)
        elif not value.strip():
            # An explicit --name "" is a different mistake than a missing flag;
            # don't tell the user to pass a flag they already passed (2026-07 QA).
            empty.append(flag)
    problems = []
    if missing:
        problems.append(f"--non-interactive requires: {', '.join(missing)}")
    if empty:
        problems.append(f"must not be empty: {', '.join(empty)}")
    if problems:
        parser.error("; ".join(problems))


def _validate_text_inputs(inputs: ScaffoldInputs, parser: argparse.ArgumentParser) -> None:
    """Reject text fields that would corrupt the rendered config.yaml.

    name/description/owner are embedded into a double-quoted YAML string in
    config.yaml; a literal double-quote, backslash (an invalid/lossy YAML escape,
    as in a Windows-style path), newline, or control character there produces
    invalid YAML (which then breaks ``upgrade`` and descriptor reads). These are
    short single-line fields, so a clean rejection beats silent corruption
    (e2e sweep; Codex/Copilot review).
    """
    for flag, value, allow_empty in (
        ("name", inputs.project_name, False),
        ("description", inputs.project_description, False),
        ("owner", inputs.owner, True),
    ):
        err = _text_field_error(flag, value, allow_empty=allow_empty)
        if err:
            parser.error(f"--{err}")
    # Deploy identity (PI-899): app/region must satisfy the descriptor schema
    # pattern or the rendered config.yaml fails contract validation downstream.
    for field, value in (("app", inputs.deploy_app), ("region", inputs.deploy_region)):
        id_err = deploy_identity_error(field, value)
        if id_err:
            parser.error(f"--{id_err}")


def _validate_existing_config(target: Path, parser: argparse.ArgumentParser) -> None:
    """Reject a pre-existing, undecodable ``.agents/config.yaml`` before any writes.

    The scaffold/upgrade readers tolerate non-UTF-8 bytes (errors="ignore") so
    they don't crash mid-run, but ``write_scaffold_record`` rewrites the config
    with strict UTF-8 afterwards. Letting the scaffold proceed would fail *late*,
    after files are written — a partial-write state. Decode-check up front so the
    run aborts cleanly with nothing changed (PI-535, Codex review).
    """
    config = target / ".agents" / "config.yaml"
    if not config.is_file():
        return
    try:
        config.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        parser.error(
            f"existing {config} is not valid UTF-8 — fix or remove it before scaffolding "
            "(project-init reads and rewrites this file as UTF-8)"
        )


def _validate_existing_target(
    language: str,
    detected: dict[str, list[str]],
    target: Path,
    parser: argparse.ArgumentParser,
) -> None:
    """The post-input checks on an existing *target*: its languages and its config."""
    _reject_language_tree_mismatch(language, detected, target, parser)
    _note_nested_languages(language, target)
    _validate_existing_config(target, parser)


def _note_nested_languages(language: str, target: Path) -> None:
    """Name each nested marker of a language this scaffold does not check.

    Warned, not refused: a subdirectory with its own manifest is usually its own
    package (a frontend/ beside a Python root), which is scaffolded as its own
    project, and refusing would make every such monorepo un-adoptable. But it
    is never silent — the user is told which checks this scaffold will not run.
    """
    for lang, paths in detect_nested_languages(target).items():
        if lang == language:
            continue
        sys.stderr.write(
            f"note: {target} also holds {lang} below its root ({', '.join(paths)}); this "
            f"scaffold does not lint, type-check or CI-gate it. Scaffold that directory "
            f"as its own project (--language {lang}) to give it those checks.\n"
        )


def _ensure_target_dir(target: Path, parser: argparse.ArgumentParser) -> None:
    """Create the target directory, rejecting a non-directory target.

    ``mkdir(exist_ok=True)`` would otherwise raise an uncaught FileExistsError
    when the target already exists as a file/symlink (e2e sweep).
    """
    if target.exists() and not target.is_dir():
        parser.error(f"target {target} exists and is not a directory")
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError as exc:  # e.g. PermissionError on a read-only parent
        parser.error(f"cannot create target {target}: {exc.strerror or exc}")
