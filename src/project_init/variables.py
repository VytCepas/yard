"""project-init variable resolution: flag→prompt→preset precedence + template context.

ScaffoldInputs, the pure resolvers (delivery/deploy/iac/agents/profile), the
per-language command table, and _build_variables/_resolve_inputs live here so the
most bug-prone surface (the ignored-flags class the 2026-07 review flagged) is a
leaf module, isolated from the CLI spine (__main__) and the wizard prompts
(PI-794). This module imports only scaffold/console — never the wizard or
subcommands.
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from project_init import __plugin_version__, __repo_url__, __version__
from project_init.scaffold import (
    CONTRACT_VERSION,
    marketplace_source_vars,
    memory_tier,
    normalize_memory_stack,
    overlay_layers,
    owner_handle,
    payload_digest,
    slugify,
)


@dataclass(frozen=True)
class ScaffoldInputs:
    """The resolved wizard inputs as one named record (PI-190).

    Replaces an 11-element positional tuple that was built and unpacked by hand
    across the interactive, non-interactive, and main paths — where a field
    reorder silently mis-mapped values with no error.
    """

    project_name: str
    project_description: str
    language: str
    owner: str
    license_choice: str
    devcontainer: bool
    mise: bool
    vscode: bool
    agents: list[str]
    no_plugin: bool
    profile: str
    no_egress: bool = False
    # Memory backend (#466): the resolved memory_stack — "obsidian-only",
    # "obsidian-graphify", or "none" (vault-free). Drives the obsidian/graphify
    # overlays via overlay_layers() and the memory/obsidian/graphify gate vars.
    # Resolved with precedence flag > interactive > preset var > "obsidian-only".
    memory: str = "obsidian-only"
    # GitHub lifecycle tier (#476, ADR-021): "github" ships the issue→branch→PR
    # →review→merge automation (DAG hooks/scripts, board/wiki/validation
    # workflows, issue/PR templates, lifecycle skills); "none" declines it for a
    # forge-agnostic / minimalist scaffold. Opt-OUT — default ON. Drives the
    # lifecycle/lifecycle-fallback overlays + the `lifecycle` gate var. Resolved
    # with precedence flag > interactive > preset var > "github". Forge-portable
    # quality hooks (commit-msg, gitleaks, lint/format gate, prod-safety) are
    # core and stay regardless.
    lifecycle: str = "github"
    # Delivery model (epic #316, ADR-015): how the project ships — drives the
    # env/CI/release bundle. "prototype" is the safe minimal default.
    delivery: str = "prototype"
    # Deploy target (epic #316, ADR-015): opt-in deploy overlay for services.
    # "none" = my platform owns deploy, or not deployed via Actions yet.
    deploy: str = "none"
    # Deploy identity (PI-899, harbor J1): captured app/region/health URL for
    # the descriptor deploy block. Empty = derive (slug / us-central1 / none).
    deploy_app: str = ""
    deploy_region: str = ""
    deploy_health_url: str = ""
    # IaC overlay (ADR-015, opt-in): none | opentofu. Independent of delivery.
    iac: str = "none"
    # Multi-model switching overlay (ADR-016, epic #315, opt-in): scaffolds the
    # claude-code-router config + setup-models.sh installer. Off by default.
    multi_model: bool = False
    # AI-governance overlay (ADR-018, epic #276, opt-in): scaffolds the
    # governance-as-code layer (AUP/system-card docs + CI gate). Off by default.
    # Distinct from the PI-145 CODEOWNERS/LICENSE governance prompts.
    governance: bool = False
    # Observability overlay (ADR-019, epic #269 Track A, opt-in): scaffolds the
    # file-based usage-report layer (transcript parser + guarded self-log +
    # stdlib HTML report). Off by default; no Docker/OTEL.
    observability: bool = False
    # Docs tooling axis (#477, ADR-022): gates the local docs-preview configs
    # (mkdocs for python, typedoc for node) so a project can decline them. Opt-OUT
    # — default ON; the per-tool language gate still applies (mkdocs→python,
    # typedoc→node), so this only narrows, it never forces docs on a new language.
    want_docs: bool = True
    # Renovate config (#477, ADR-022): gates renovate.json (dependency-update bot).
    # Opt-OUT — default ON to preserve today's always-shipped config.
    renovate: bool = True
    # Target CPython for a Python scaffold (#628). One value renders into
    # mise.toml (toolchain pin), mypy.ini (typeshed baseline), and the CI
    # matrix floor — before this, those three disagreed on day one. Empty means
    # "derive": an existing pyproject.toml's requires-python floor, else 3.11.
    # A declared requires-python is authoritative (CI derives its matrix from it
    # at run time), so a --python-version that disagrees is rejected outright
    # rather than half-applied; see _reject_conflicting_python_version.
    python_version: str = ""
    # Review-fix cycles the scaffolded watch-pr.sh runs before it stops asking
    # for another pass (#714). Rendered into .agents/config.yaml and read back by
    # gh-host.sh's review_cycles(). 0 = no review control (merge on green CI).
    # Only meaningful with the GitHub lifecycle; a --lifecycle none project ships
    # no watch-pr.sh, so the wizard doesn't ask and the key isn't rendered.
    review_cycles: int = 2
    # Co-Authored-By: Claude commit trailer (#888). When True, the scaffolded
    # agent commit guidance (project-init.md, conventions.md) and the optional
    # bootstrap initial commit (#887) append the trailer; when False no
    # scaffolded commit path emits it. Recorded in .agents/config.yaml so tooling
    # and future sessions can read the choice. Opt-OUT — default ON.
    coauthor: bool = True
    # Post-scaffold bootstrap (#887): run the environment setup a fresh scaffold
    # otherwise leaves to the user — git init, hook install, uv/deps, and an
    # initial commit. Consent is explicit either way, but the two entry points
    # differ: the interactive wizard asks as its FINAL question, defaulting to
    # Yes (the user asked to "init everything" — a visible prompt, not a hidden
    # side effect); --non-interactive/automation must pass --bootstrap, so this
    # FIELD defaults OFF and a headless run never shells out on its own.
    # Transient action, not a rendered/recorded variable.
    bootstrap: bool = False
    # Enforcement posture (ADR-031, superseding ADR-013 §5): "hard" for every
    # profile. "advisory" only from an explicit --enforcement advisory, which is
    # recorded (is_enforcement_lowered) so a posture checker sees it.
    enforcement: str = "hard"
    # Where a private repo's checks run (#1226): its own runners, or GitHub's paid
    # machines. A public repo always uses GitHub's, whatever this says.
    ci_runner: str = "self-hosted"


SUPPORTED_PYTHON_VERSIONS: tuple[str, ...] = ("3.11", "3.12", "3.13", "3.14")


def _python_floor_from_version_file(target: Path | None) -> str | None:
    """The X.Y floor pinned by an existing .python-version file, if any (#847).

    uv/pyenv write pins like ``3.13``, ``3.13.2``, or ``cpython@3.13`` — extract
    the major.minor prefix. An unreadable or unparsable file returns None.
    """
    if not target or not (target / ".python-version").exists():
        return None
    try:
        import re

        text = (target / ".python-version").read_text(encoding="utf-8").strip()
        m = re.search(r"(\d+\.\d+)", text.splitlines()[0] if text else "")
        return m.group(1) if m else None
    except Exception:
        return None


def _pinned_python_patch(target: Path | None) -> str | None:
    """The EXACT x.y.z a .python-version pins, if it pins one (PI-954).

    `_python_floor_from_version_file` deliberately reduces a pin to its x.y
    floor, which is right for mise/mypy/the CI matrix but wrong for a container
    base tag: `uv sync` honours the exact pin, so a floating `python:3.12-slim`
    whose patch differs makes uv download its own interpreter into the build
    stage and the runtime venv then points at a path the runtime never copies.
    Rendering the exact tag keeps one interpreter in play end to end.

    Returns None when the file is absent, unparsable, or pins only x.y — in
    which case the floor is already the most precise answer available.
    """
    if not target or not (target / ".python-version").exists():
        return None
    try:
        import re

        text = (target / ".python-version").read_text(encoding="utf-8").strip()
        match = re.search(r"(\d+\.\d+\.\d+)", text.splitlines()[0] if text else "")
        return match.group(1) if match else None
    except Exception:
        return None


def _declared_python_floor(target: Path | None) -> str | None:
    """The Python floor the project's own files declare, if any (#628, #847).

    pyproject.toml's requires-python is authoritative; .python-version answers
    when pyproject is silent — so a scaffold over an already-pinned project can
    never record a floor that contradicts the pin (#847: config.yaml carried a
    wizard answer while .python-version/pyproject pinned something else).
    """
    return _python_floor_from_pyproject(target) or _python_floor_from_version_file(target)


def rag_gate_variables(memory_stack: str, target: Path | None) -> dict[str, str]:
    """The rag_wired/rag_unwired template gates (#849).

    The full rag.md rule (~1.9KB) auto-loads every session, but until
    `memory.rag_endpoint` is set in .agents/config.yaml the stack it describes
    isn't wired — emit a one-line pointer instead. rag_endpoint is the durable
    signal setup-rag.sh tells the operator to set (the index cache itself is
    gitignored, so it can't gate re-renders on a fresh clone).
    """
    is_rag = memory_stack == "obsidian-graphify-rag"
    wired = False
    if is_rag and target:
        cfg = target / ".agents" / "config.yaml"
        if cfg.exists():
            import re

            m = re.search(r"(?m)^\s*rag_endpoint:([^#\n]*)", cfg.read_text(encoding="utf-8"))
            wired = bool(m and m.group(1).strip())
    return {
        "rag_wired": "true" if (is_rag and wired) else "",
        "rag_unwired": "true" if (is_rag and not wired) else "",
    }


def _python_floor_from_pyproject(target: Path | None) -> str | None:
    """The requires-python floor declared by an existing pyproject.toml, if any.

    Returns None for a greenfield scaffold — the case #628 is about, where no
    file declares a version and every consumer used to invent its own.
    """
    if not target or not (target / "pyproject.toml").exists():
        return None
    try:
        import tomllib

        with (target / "pyproject.toml").open("rb") as f:
            data = tomllib.load(f)
        req = data.get("project", {}).get("requires-python", "")
        if not req:
            req = data.get("tool", {}).get("poetry", {}).get("dependencies", {}).get("python", "")
        if req:
            import re

            m = re.search(r"(?:>=?|==|~=?|\^|^\s*)\s*(\d+\.\d+)", req)
            if m and m.group(1):
                return m.group(1)
    except Exception:
        return None
    return None


def _validate_review_cycles(
    args: argparse.Namespace, parser: argparse.ArgumentParser, effective_lifecycle: str | None
) -> None:
    """Reject an unusable --review-cycles before the target dir or any prompt.

    Runs on BOTH paths (PR #717 review). The interactive wizard used to copy the
    raw value, so `--review-cycles -1` recorded a count that later crashed
    watch-pr.sh, and a lifecycle-none pairing was dropped in silence.

    ``effective_lifecycle`` is the tier this run will actually scaffold, or None
    when it isn't knowable yet. A *preset* may set ``lifecycle = "none"`` with no
    --lifecycle flag in sight (PR #717 review, cycle 2), so checking args alone
    let that combination through. In an interactive run the preset only seeds the
    prompt's default, so the tier stays unknown here and the wizard warns instead.
    """
    if args.review_cycles is None:
        return
    if args.review_cycles < 0:
        parser.error(
            f"--review-cycles must be a non-negative integer (got {args.review_cycles}); "
            "0 disables review control."
        )
    if effective_lifecycle == "none":
        parser.error(
            f"--review-cycles {args.review_cycles} requires the GitHub lifecycle "
            "(the run resolves to lifecycle 'none'); no merge gate is scaffolded "
            "to run them."
        )


def _resolve_review_cycles(args: argparse.Namespace, effective_lifecycle: str) -> int:
    """The non-interactive count (#714). _validate_review_cycles has already run."""
    if effective_lifecycle == "none":
        return 0
    return 2 if args.review_cycles is None else args.review_cycles


_MEMORY_STACKS = (
    "none",
    "auto",
    "obsidian-only",
    "obsidian-graphify",
    "obsidian-graphify-rag",
)


def _normalize_memory(value: str | None) -> str | None:
    """Normalize a --memory value to a canonical memory_stack, or None if unset.

    Accepts the friendly ``obsidian`` alias for ``obsidian-only`` (#466).

    Delegates to ``scaffold.normalize_memory_stack`` rather than repeating the
    mapping: two copies of the alias table is how #958 happened — this one was
    right and the upgrade emit paths never consulted anything.
    """
    if not value:
        return None
    return normalize_memory_stack(value)


_LIFECYCLE_TIERS = ("github", "none")


def _normalize_lifecycle(value: str | None) -> str | None:
    """Normalize a --lifecycle value to a canonical tier, or None if unset (#476)."""
    return value or None


_DELIVERY = ("library", "service", "prototype")


_DELIVERY_ALIASES = {
    "service-or-app": "service",
    "app": "service",
    "prototype-or-none": "prototype",
    "none": "prototype",
}


_DELIVERY_SUMMARY = {
    "library": "a package/library published to a registry (PyPI/npm/crate)",
    "service": (
        "a deployed service or app — adds a Dockerfile + CI that builds the "
        "same container locally and in CI"
    ),
    "prototype": "just exploring / not sure yet — minimal setup, no deploy extras (default)",
}


def resolve_delivery(raw: str | None, language: str) -> str:
    """Normalize a delivery value; default 'prototype'.

    Rejects ``service`` + ``language none`` — there is no safe generic Dockerfile
    or test command for an unknown runtime (ADR-015). Raises ValueError otherwise.
    """
    value = (raw or "").strip().lower() or "prototype"
    value = _DELIVERY_ALIASES.get(value, value)
    if value not in _DELIVERY:
        valid = ", ".join(_DELIVERY)
        raise ValueError(f"invalid delivery '{raw}'. Choose one of: {valid}")
    if value == "service" and language == "none":
        raise ValueError(
            "delivery 'service' needs a language toolchain — pass "
            "--language python/node/go/rust, or choose 'prototype'"
        )
    return value


_DEPLOY_TARGETS = ("none", "cloud-run", "fly", "k8s", "registry", "custom")


_DEPLOY_CONTAINER = ("cloud-run", "fly", "k8s", "custom")


_DEPLOY_OIDC = ("cloud-run",)


_DEPLOY_SUMMARY = {
    "none": "my platform/PaaS deploys it, or not deployed via Actions yet (default)",
    "cloud-run": "Google Cloud Run (build one image, ship that exact image to prod)",
    "fly": "Fly.io (build one image, ship that exact image to prod)",
    "k8s": "Kubernetes (kubectl/helm set image to the built image)",
    "registry": ("publish the image to GitHub Container Registry (GHCR) only — not a deployment"),
    "custom": "container deploy with a TODO ship step you fill in",
}


def resolve_deploy(raw: str | None, delivery: str) -> str:
    """Normalize a deploy target; default 'none'.

    Deploy targets apply only to ``delivery=service`` — a non-'none' target on a
    library/prototype is a configuration error. Raises ValueError otherwise.
    """
    value = (raw or "").strip().lower() or "none"
    if value not in _DEPLOY_TARGETS:
        valid = ", ".join(_DEPLOY_TARGETS)
        raise ValueError(f"invalid deploy target '{raw}'. Choose one of: {valid}")
    if value != "none" and delivery != "service":
        raise ValueError(
            "deploy targets apply only to delivery=service "
            f"(got delivery={delivery!r}). Use --delivery service, or --deploy none"
        )
    return value


_IAC_OPTIONS = ("none", "opentofu")


_IAC_ALIASES = {"tofu": "opentofu", "terraform": "opentofu"}


_IAC_SUMMARY = {
    "none": "no infrastructure-as-code scaffolding (default)",
    "opentofu": (
        "OpenTofu (open-source Terraform) starter under infrastructure/ + a plan preview "
        "on each PR; applying stays manual"
    ),
}


def resolve_iac(raw: str | None) -> str:
    """Normalize an --iac value; default 'none'. Raises ValueError on an unknown tool.

    `tofu`/`terraform` alias to `opentofu` (we always emit plain HCL run by the
    OpenTofu binary — the license-safe default; ADR-015).
    """
    value = (raw or "").strip().lower() or "none"
    value = _IAC_ALIASES.get(value, value)
    if value not in _IAC_OPTIONS:
        valid = ", ".join(_IAC_OPTIONS)
        raise ValueError(f"invalid iac tool '{raw}'. Choose one of: {valid}")
    return value


_VALID_AGENTS = (
    "claude",
    "codex",
    "ollama",
    "cursor",
    "antigravity",
    "vscode",
    "amp",
    "junie",
)


_AGENT_SURFACES = (
    ("vscode", "VS Code (Claude extension; nothing extra is generated)"),
    ("cursor", "Cursor (generated hooks)"),
    ("antigravity", "Antigravity (skills layer + generated hooks)"),
    ("codex", "Codex (native overlay)"),
    ("amp", "Amp (skills layer)"),
    ("junie", "Junie (skills layer)"),
    ("ollama", "Ollama (portable AGENTS.md; full harness via --multi-model)"),
)


def resolve_agents(raw: str) -> list[str]:
    """Parse/validate an --agents value; claude is always included first."""
    selected = [a.strip().lower() for a in raw.split(",") if a.strip()]
    unknown = [a for a in selected if a not in _VALID_AGENTS]
    if unknown:
        msg = f"unknown agent(s): {', '.join(unknown)}. Valid: {', '.join(_VALID_AGENTS)}"
        raise ValueError(msg)
    ordered = ["claude"]
    ordered += [a for a in _VALID_AGENTS if a != "claude" and a in selected]
    return ordered


def agent_layers(agents: list[str]) -> list[str]:
    """Template layers contributed by the selected agents (no fallback)."""
    return overlay_layers(agents, no_plugin=False)


_PROFILES = ("individual", "standalone", "org")


_PROFILE_SUMMARY = {
    "individual": (
        "you maintain it — updates arrive through the project-init plugin, "
        "rules are enforced server-side (default)"
    ),
    "standalone": (
        "everything copied into the repo, no plugin dependency — you apply "
        "updates yourself, rules are enforced server-side"
    ),
    "org": (
        "your organization runs a project-init fork and controls updates — "
        "rules are enforced server-side"
    ),
}


_DEPLOY_IDENTITY_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def deploy_identity_error(field: str, value: str) -> str | None:
    """Schema-pattern gate for the captured deploy identity (PI-899).

    ``descriptor.schema.json`` pins app/region to ``^[A-Za-z0-9._-]+$``; a
    value violating it would render a config.yaml that fails the contract
    validation downstream. Empty is always fine (the derivation fills it).
    """
    if not value or _DEPLOY_IDENTITY_RE.fullmatch(value):
        return None
    return (
        f"deploy-{field} {value!r} must match [A-Za-z0-9._-]+ "
        "(the descriptor schema pattern for the deploy block)"
    )


def _profile_delivery_no_plugin(profile: str, explicit_no_plugin: bool) -> bool:
    """Resolve copied-in vs plugin delivery for a profile.

    ``standalone`` is copied-in by definition; ``individual``/``org`` default to
    plugin delivery (``org``'s copied-in-on-EMU is decided host-side, #248). An
    explicit ``--no-plugin`` always forces copied-in.
    """
    return explicit_no_plugin or profile == "standalone"


ENFORCEMENT_LEVELS = ("hard", "advisory")


CI_RUNNERS = ("self-hosted", "hosted")


def ci_runner_variables(ci_runner: str) -> dict[str, str]:
    """The recorded choice and the runner label ci.yml falls back to in a private repo (#1226)."""
    label = "self-hosted" if ci_runner == "self-hosted" else "ubuntu-24.04"
    return {"ci_runner": ci_runner, "ci_runner_label": label}


def _profile_enforcement(profile: str, explicit: str | None = None) -> str:  # noqa: ARG001
    """Enforcement for a scaffold: ``hard`` whatever the profile (ADR-031).

    *profile* no longer lowers it — ADR-013 §5's advisory default for
    individual/standalone is superseded; it stays in the signature so a call
    site still says which profile it resolves for. Only an explicit
    ``--enforcement advisory`` (*explicit*) lowers it, and that is recorded.
    """
    return explicit or "hard"


# Marker files that make a tree a project in a language (contracts/posture.tsv
# row config.language). Root-level only: a nested package.json in docs/ or a
# vendored dir does not make the repo a node project.
LANGUAGE_MARKERS: dict[str, tuple[str, ...]] = {
    "node": ("package.json", "tsconfig.json"),
    "python": ("pyproject.toml", "setup.py", "setup.cfg"),
    "go": ("go.mod",),
    "rust": ("Cargo.toml",),
}


def detect_languages(target: Path) -> dict[str, list[str]]:
    """Return ``{language: [marker, ...]}`` for each language present in *target*.

    Empty for a missing or empty directory. Order follows LANGUAGE_MARKERS.
    """
    if not target.is_dir():
        return {}
    found: dict[str, list[str]] = {}
    for language, markers in LANGUAGE_MARKERS.items():
        present = [m for m in markers if (target / m).is_file()]
        if present:
            found[language] = present
    return found


# Directories a nested-marker search never enters: dependency, build, VCS and
# agent trees hold other projects' markers, not this repo's own code.
_NESTED_SKIP = frozenset(
    {
        ".git",
        ".agents",
        ".claude",
        ".venv",
        "venv",
        "node_modules",
        "vendor",
        "target",
        "dist",
        "build",
        "__pycache__",
        ".tox",
        ".mypy_cache",
        ".ruff_cache",
    }
)
_NESTED_DEPTH = 3


def detect_nested_languages(target: Path) -> dict[str, list[str]]:
    """Return ``{language: [relative marker path, ...]}`` for markers BELOW *target*'s root.

    Up to three directory levels down, skipping dependency/build/VCS trees. A
    root-level marker is :func:`detect_languages`' business, not this one's.
    """
    found: dict[str, list[str]] = {}
    if not target.is_dir():
        return found
    by_name = {m: lang for lang, markers in LANGUAGE_MARKERS.items() for m in markers}
    frontier = [p for p in sorted(target.iterdir()) if p.is_dir() and p.name not in _NESTED_SKIP]
    for _depth in range(_NESTED_DEPTH):
        nxt: list[Path] = []
        for d in frontier:
            try:
                entries = sorted(d.iterdir())
            except OSError:
                continue
            for e in entries:
                if e.is_dir():
                    if e.name not in _NESTED_SKIP and not e.is_symlink():
                        nxt.append(e)
                elif e.name in by_name:
                    found.setdefault(by_name[e.name], []).append(e.relative_to(target).as_posix())
        frontier = nxt
    return found


_LANGUAGE_COMMANDS: dict[str, tuple[str, str, str, str]] = {
    "python": (
        "uv run ruff check .",
        "uv run ruff format .",
        "uv run pytest",
        "uv run python -m {project_slug}",
    ),
    # node recipes call the tools directly (PI-180): a freshly scaffolded
    # project has no package.json scripts to back `bun run lint`/`format`.
    "node": ("bunx eslint .", "bunx @biomejs/biome format --write .", "bun test", "bun run start"),
    "go": ("golangci-lint run", "golangci-lint fmt", "go test ./...", "go run ."),
    "rust": (
        "cargo clippy -- -D warnings -D clippy::pedantic "
        "-D clippy::cognitive_complexity -D missing_docs",
        "cargo fmt",
        "cargo test",
        "cargo run",
    ),
}


def package_name(project_slug: str) -> str:
    """Snake form of *project_slug* — the Python package/module identifier.

    A kebab slug cannot name a package directory or a module, so PI-932's
    pyproject template, ``render_run_command``'s ``python -m`` form and the
    upgrade/migration variable builders all need this same conversion. It is one
    function rather than four inline ``.replace("-", "_")`` calls because a
    conversion copied per call site is the drift this repo keeps finding: the
    first three agreed and the fourth would not have to.
    """
    return (project_slug or "my-app").replace("-", "_")


def render_run_command(run_command: str, project_slug: str) -> str:
    """Fill ``{project_slug}`` in a language ``run_command``.

    Only the Python command uses the placeholder (``uv run python -m
    {project_slug}``), and a module name can't contain the hyphens ``slugify()``
    emits — so substitute the underscore module form. A no-op for the other
    languages, whose ``run_command`` has no ``{project_slug}``. Shared by the
    scaffold and upgrade/backfill paths so the module name can't drift back to
    the invalid kebab form on `project-init upgrade`.
    """
    return run_command.replace("{project_slug}", package_name(project_slug))


def _build_variables(
    preset: dict[str, Any], inputs: ScaffoldInputs, target: Path | None = None
) -> dict[str, str]:
    """Assemble the template render context from the resolved inputs."""
    project_name = inputs.project_name
    project_description = inputs.project_description
    language = inputs.language
    owner = owner_handle(inputs.owner)
    license_choice = inputs.license_choice
    devcontainer = inputs.devcontainer
    mise = inputs.mise
    vscode = inputs.vscode
    agents = inputs.agents
    no_plugin = inputs.no_plugin
    # Memory backend variable contract (#466) — derived from the resolved
    # memory_stack, NOT the preset name/layers (which no longer carry obsidian/
    # graphify). none → all empty; obsidian-only → obsidian; obsidian-graphify →
    # obsidian + graphify. _backfill_variables and _migrate_semantic_config emit
    # the same table so scaffold + upgrade never diverge.
    memory_stack = inputs.memory
    # Tier 3 (obsidian-graphify-rag, ADR-024 §4) is a strict superset of tier 2,
    # so it lights up obsidian + graphify too, then adds the rag seam on top.
    is_rag = memory_stack == "obsidian-graphify-rag"
    has_obsidian = memory_stack in ("obsidian-only", "obsidian-graphify", "obsidian-graphify-rag")
    is_graphify = memory_stack in ("obsidian-graphify", "obsidian-graphify-rag")
    has_memory = memory_stack != "none"
    # GitHub lifecycle gate (#476, ADR-021): drives the lifecycle/lifecycle-fallback
    # overlays + every {{#if lifecycle}} block (settings hooks, pre-push branch
    # rule, AGENTS/project-init prose). Recorded so `upgrade` re-derives the same
    # set (PI-189); _backfill_variables / _migrate_semantic_config emit it too.
    has_lifecycle = inputs.lifecycle != "none"
    lint_command, format_command, test_command, run_command = _LANGUAGE_COMMANDS.get(
        language, ("", "", "", "")
    )

    # #628: one value answers "what Python is this project on" for mise.toml,
    # mypy.ini, and the CI matrix floor. A declared requires-python is the
    # source of truth (CI re-derives from it on every run); --python-version —
    # or the wizard's answer, which lands in the same field — supplies the
    # value when nothing declares one, and a contradicting flag was already
    # rejected by _reject_conflicting_python_version. Neither: oldest supported.
    python_floor = (
        _declared_python_floor(target) or inputs.python_version or SUPPORTED_PYTHON_VERSIONS[0]
    )
    # #847: on a greenfield Python scaffold, EMIT .python-version from the floor
    # so the later `uv init` derives requires-python from the same value —
    # previously the wizard answer lived only in config.yaml and uv pinned
    # whatever interpreter it found, leaving the record contradicting the files.
    # Empty when the pin already exists (never clobber the project's own pin —
    # it was just read as a floor source above) or on a non-Python scaffold; an
    # empty render skips the file entirely.
    # Skip only when the existing file actually SUPPLIED a floor (PR #860
    # review): an unparsable pin — pyenv's `system`, a virtualenv name — must
    # still render, so the .new-sibling conflict surfaces the drift instead of
    # the run silently pinning mise/mypy/CI to a floor the file contradicts.
    python_version_pin = ""
    if language == "python" and _python_floor_from_version_file(target) is None:
        python_version_pin = python_floor
    # PI-954: the container base tag. Same value as python_floor, EXCEPT when the
    # project pins an exact patch — then the tag has to carry it, or `uv sync`
    # inside the build stage requests an interpreter the image does not have.
    python_image_tag = _pinned_python_patch(target) or python_floor

    return {
        **rag_gate_variables(memory_stack, target),
        "python_floor": python_floor,
        "python_image_tag": python_image_tag,
        "python_version_pin": python_version_pin,
        # #714: read back by gh-host.sh's review_cycles(); only rendered under
        # the {{#if lifecycle}} gate in config.yaml.tmpl.
        "review_cycles": str(inputs.review_cycles),
        "project_name": project_name,
        # Kebab-cased name for identifier-ish slots (deploy app-name stubs);
        # a name with no ASCII alphanumerics falls back to a generic slug.
        "project_slug": slugify(project_name) or "my-app",
        # Snake form, for the one slot a kebab slug cannot fill: a Python
        # package directory and the [tool.hatch] packages entry that names it.
        # `render_run_command` has done this same replacement since #547 for
        # `uv run python -m {project_slug}`; PI-932 needs it in a TEMPLATE, and
        # a second inline `.replace("-", "_")` at the call site is the copy this
        # repo keeps finding. One variable, both consumers.
        "package_name": package_name(slugify(project_name)),
        "project_description": project_description,
        "created_date": date.today().isoformat(),
        "project_init_version": __version__,
        "project_init_digest": payload_digest(),
        "project_init_contract_version": CONTRACT_VERSION,
        "project_init_url": __repo_url__,
        # Host-aware plugin-marketplace source (ADR-013, #248) — replaces the
        # github.com-only removeprefix. Provides project_init_repo + _url +
        # _github/_enterprise flags so non-github.com forks get a valid source.
        **marketplace_source_vars(__repo_url__),
        # Version-record fields (#248): plugin version + the previous scaffolder
        # version (set on upgrade) for span detection (#250).
        "project_init_plugin_version": __plugin_version__,
        "project_init_version_prev": "",
        "language": language,
        # Delivery model (ADR-015): recorded in config; the parity bundle and
        # release/deploy overlays (later #316 tickets) gate on these flags.
        "delivery": inputs.delivery,
        "delivery_library": "true" if inputs.delivery == "library" else "",
        "delivery_service": "true" if inputs.delivery == "service" else "",
        "not_delivery_service": "" if inputs.delivery == "service" else "true",
        # Deploy overlay (ADR-015, opt-in): the deploy.yml / environments.yaml
        # templates gate on these. deploy_container = build-once-by-digest graph;
        # deploy_registry = publish-image-only; both imply deploy_enabled.
        "deploy_target": inputs.deploy,
        # Deploy identity (PI-899): captured values with derivations preserving
        # the pre-capture rendering (app = slug, region = us-central1,
        # health_url = empty). The orchestrator's doctor/orphans/cloud verbs
        # dispatch on app+region and probe health_url only when non-empty.
        "deploy_app": inputs.deploy_app or (slugify(inputs.project_name) or "my-app"),
        "deploy_region": inputs.deploy_region or "us-central1",
        "deploy_health_url": inputs.deploy_health_url,
        "deploy_enabled": "true" if inputs.deploy != "none" else "",
        "deploy_container": "true" if inputs.deploy in _DEPLOY_CONTAINER else "",
        "deploy_registry": "true" if inputs.deploy == "registry" else "",
        "deploy_cloud_run": "true" if inputs.deploy == "cloud-run" else "",
        "deploy_fly": "true" if inputs.deploy == "fly" else "",
        "deploy_k8s": "true" if inputs.deploy == "k8s" else "",
        # IaC overlay (ADR-015, opt-in): infrastructure/ HCL skeleton + infrastructure.yml gate on this.
        "iac": inputs.iac,
        "iac_enabled": "true" if inputs.iac != "none" else "",
        # Cloud-OIDC integration seam (#326): set whenever a deploy or IaC workflow
        # authenticates to a cloud via OIDC, so the contract doc ships for them.
        "cloud_oidc": ("true" if (inputs.deploy in _DEPLOY_OIDC or inputs.iac != "none") else ""),
        "memory_stack": memory_stack,
        "memory_tier": memory_tier(memory_stack),
        "memory": "true" if has_memory else "",
        # GitHub lifecycle tier (#476): the recorded value + the gate flag, plus
        # the inverse flag for the engine's else-less {{#if}} blocks (e.g. the
        # pre-push main/master remediation reads differently with the lifecycle
        # scripts absent), mirroring vscode_off / egress_ok.
        "lifecycle_tier": inputs.lifecycle,
        "lifecycle": "true" if has_lifecycle else "",
        "lifecycle_off": "" if has_lifecycle else "true",
        # No MCP servers ship (operator decision 2026-11-26); the descriptor's
        # `mcps.installed` stays as an always-empty record so its contract holds.
        "installed_mcps": "none",
        "installed_mcps_yaml": "[]",
        "lint_command": lint_command,
        "format_command": format_command,
        "test_command": test_command,
        "run_command": render_run_command(run_command, slugify(project_name)),
        # Docs tooling axis + Renovate gate (#477, ADR-022). Default-ON opt-outs;
        # recorded so `upgrade` re-derives the same set (PI-189). The mkdocs/typedoc
        # gates AND want_docs; renovate.json gates on renovate alone.
        "want_docs": "true" if inputs.want_docs else "",
        "renovate": "true" if inputs.renovate else "",
        # Co-Authored-By: Claude commit trailer (#888). Gates the {{#if coauthor}}
        # blocks in the agent commit guidance + config record; coauthor_off is the
        # inverse flag for the else-less engine (mirrors lifecycle_off), so
        # config.yaml can record a literal true/false.
        "coauthor": "true" if inputs.coauthor else "",
        "coauthor_off": "" if inputs.coauthor else "true",
        # Governance (PI-145). license_holder falls back to the project name
        # so a LICENSE rendered without --owner still has a copyright line.
        # The leading "@" is required for CODEOWNERS (project_owner) but is a
        # GitHub-handle artifact in a legal copyright notice, so strip it for
        # the license holder only (PI-181).
        "project_owner": owner,
        "license": license_choice,
        "license_holder": (owner or project_name).removeprefix("@"),
        "created_year": date.today().strftime("%Y"),
        # Conditional block flags (truthy/falsy strings).
        "python": "true" if language == "python" else "",
        "node": "true" if language == "node" else "",
        "go": "true" if language == "go" else "",
        "rust": "true" if language == "rust" else "",
        "justfile": "true" if language != "none" else "",
        "devcontainer": "true" if devcontainer else "",
        # A service delivery (ADR-015) gets a devcontainer automatically; the
        # standalone --devcontainer flag still works for non-service projects.
        "want_devcontainer": "true" if (devcontainer or inputs.delivery == "service") else "",
        # Multi-agent support (PI-137): the agents list drives overlay layers
        # on upgrade re-render; per-agent flags gate conditional blocks.
        "agents": ",".join(agents),
        "codex": "true" if "codex" in agents else "",
        "ollama": "true" if "ollama" in agents else "",
        # Antigravity has a flag (it ships an .agents/skills layer + an AGENTS.md
        # support note, PI-386). No flag for vscode: it generates nothing
        # ("vscode" here would also collide with the VS Code var). Cursor/Amp/
        # Junie flags gate only their AGENTS.md support-tier notes (2026-07 QA);
        # Cursor's hooks are generated by surfaces.emit.
        "antigravity": "true" if "antigravity" in agents else "",
        "cursor": "true" if "cursor" in agents else "",
        "amp": "true" if "amp" in agents else "",
        "junie": "true" if "junie" in agents else "",
        # The guard adapter is needed by every surface that wires a hook to it
        # (codex + the GUI surfaces cursor/antigravity); PI-366.
        "multi_agent": "true"
        if any(a in agents for a in ("codex", "cursor", "antigravity"))
        else "",
        "other_agents": "true" if len(agents) > 1 else "",
        # Multi-model switching overlay (ADR-016, #351): gates the multi_model
        # layer; recorded in config.yaml's variables block so `upgrade` re-derives
        # the same layer set (PI-189), exactly like the agents overlay.
        "multi_model": "true" if inputs.multi_model else "",
        # AI-governance overlay (ADR-018, #410): gates the governance layer and is
        # recorded so `upgrade` re-derives the same set. Unlike multi_model it can
        # also come from a preset's [vars] (the `governed` preset) — the CLI flag
        # takes precedence, falling back to the preset var. Mirror this resolution
        # in overlay_layers() at the call sites (scaffold + upgrade) so the layer
        # and the recorded variable can never disagree.
        "governance": "true"
        if (inputs.governance or preset.get("vars", {}).get("governance"))
        else "",
        # Observability overlay (ADR-019, #404): gates the observability layer
        # and is recorded so `upgrade` re-derives the same set, exactly like
        # multi_model. A flag-only overlay (no preset var in v1).
        "observability": "true" if inputs.observability else "",
        # Distribution profile (ADR-013, #247): recorded + drives delivery.
        # Enforcement is hard for every profile (ADR-031); is_enforcement_lowered
        # records an explicit --enforcement advisory so it is never by omission.
        "profile": inputs.profile,
        "enforcement": _profile_enforcement(inputs.profile, inputs.enforcement),
        **ci_runner_variables(inputs.ci_runner),
        "is_enforcement_lowered": "true" if inputs.enforcement == "advisory" else "",
        # Single trunk: feature PRs target 'main'. Pinned to 'main' (not the live
        # default branch) so the rendered workflows and gh_host's base_branch()
        # agree. Templates that key off the trunk (ci.yml, validate-pr.yml,
        # start-issue.sh) consume this.
        "base_branch": "main",
        # No-egress mode (#258): omit the external official marketplace. egress_ok
        # is the inverse flag the template gates on (the engine has no else-branch).
        "no_egress": "true" if inputs.no_egress else "",
        "egress_ok": "" if inputs.no_egress else "true",
        # Plugin cutover (PI-165): inverse pair, same pattern as vscode_off.
        "plugin_mode": "" if no_plugin else "true",
        "no_plugin": "true" if no_plugin else "",
        "mise": "true" if mise else "",
        "vscode": "true" if vscode else "",
        # Inverse flag: the template engine has no else-branch, and without
        # --vscode the gitignore must keep personal .vscode/ fully ignored.
        "vscode_off": "" if vscode else "true",
        "graphify": "true" if is_graphify else "",
        "obsidian": "true" if has_obsidian else "",
        "rag": "true" if is_rag else "",
        "license_mit": "true" if license_choice == "mit" else "",
        "license_apache": "true" if license_choice == "apache-2.0" else "",
        "license_proprietary": "true" if license_choice == "proprietary" else "",
    }


def _resolve_inputs(
    args: argparse.Namespace,
    parser: argparse.ArgumentParser,
    target: Path,
    preset_memory: str = "auto",
    preset_lifecycle: str = "github",
) -> ScaffoldInputs | None:
    """Resolve all scaffold inputs from flags; None means prompt instead.

    Validation errors call ``parser.error`` (exits) BEFORE the target dir is
    created (PI-20), so a typo'd flag never leaves an empty dir behind.

    ``preset_memory`` is the chosen preset's memory_stack and ``preset_lifecycle``
    its lifecycle tier — the fallbacks when --memory / --lifecycle are not given
    (#466, #476); the flags win.
    """
    if not args.non_interactive:
        return None
    try:
        # Only an absent flag (None) defaults to claude; an explicit value —
        # including `--agents ""` — is passed through so resolve_agents validates
        # it (an empty string still yields the always-included ["claude"]).
        agents = resolve_agents(args.agents if args.agents is not None else "claude")
    except ValueError as e:
        parser.error(str(e))
    profile = args.profile or "individual"
    no_plugin = _profile_delivery_no_plugin(profile, args.no_plugin)
    try:
        delivery = resolve_delivery(args.delivery, args.language or "none")
        deploy = resolve_deploy(args.deploy, delivery)
        iac = resolve_iac(args.iac)
    except ValueError as e:
        parser.error(str(e))
    # #714: the tier this run actually scaffolds — a preset may set it, with no
    # --lifecycle flag present (PR #717 review, cycle 2).
    effective_lifecycle = _normalize_lifecycle(args.lifecycle) or preset_lifecycle
    return ScaffoldInputs(
        project_name=args.name,
        project_description=args.description,
        language=args.language or "none",
        owner=args.owner,
        license_choice=args.license,
        devcontainer=args.devcontainer,
        mise=args.mise,
        vscode=args.vscode,
        agents=agents,
        no_plugin=no_plugin,
        profile=profile,
        no_egress=args.no_egress,
        enforcement=args.enforcement or "hard",
        ci_runner=args.ci_runner,
        python_version=args.python_version or "",
        review_cycles=_resolve_review_cycles(args, effective_lifecycle),
        delivery=delivery,
        deploy=deploy,
        deploy_app=args.deploy_app,
        deploy_region=args.deploy_region,
        deploy_health_url=args.deploy_health_url,
        iac=iac,
        multi_model=args.multi_model,
        governance=args.governance,
        observability=args.observability,
        memory=_normalize_memory(args.memory) or preset_memory,
        lifecycle=effective_lifecycle,
        want_docs=not args.no_docs,
        renovate=not args.no_renovate,
        coauthor=not args.no_coauthor,
        bootstrap=args.bootstrap,
    )


def _resolve_preset_memory(
    preset: dict[str, Any],
    parser: argparse.ArgumentParser,
    args: argparse.Namespace | None = None,
) -> str:
    """Normalize + validate a preset's ``memory_stack`` (#466).

    Normalizes the friendly ``obsidian`` alias and rejects a typo'd stack up
    front — otherwise a bad preset memory_stack silently yields a ``memory=true``
    config with no obsidian/graphify/rag gate set and zero memory files
    (PI review 2026-07).
    """
    raw = preset.get("vars", {}).get("memory_stack", "auto")
    resolved = _normalize_memory(raw) or "auto"
    if resolved not in _MEMORY_STACKS:
        parser.error(
            f"preset {preset['name']!r} declares an invalid memory_stack "
            f"{raw!r}; valid: {', '.join(_MEMORY_STACKS)}"
        )
    if args is not None:
        _warn_unevaluated_memory_tier(args, resolved, parser)
    return resolved


def _warn_unevaluated_memory_tier(
    args: argparse.Namespace, preset_memory: str, parser: argparse.ArgumentParser
) -> None:
    """Warn when a run explicitly names a memory tier above 0 (I10, ADR-033).

    No evaluation shows the vault, the Graphify graph or RAG improve agent recall,
    so only implicit paths (the default, the wizard, Enter-through) are held to
    tier 0. A preset or ``--memory`` that names a tier is an explicit choice: kept,
    with one stderr line. ``--unevaluated-memory-tiers`` silences it and unlocks
    the tiers in the wizard. ``parser`` is kept for the caller's signature.
    """
    if not (args.non_interactive or args.memory):
        return
    effective_memory = _normalize_memory(args.memory) or preset_memory
    tier = memory_tier(effective_memory)
    if args.unevaluated_memory_tiers or tier in ("", "0"):
        return
    sys.stderr.write(
        f"warning: unevaluated memory tier {tier} ({effective_memory}): no evaluation shows "
        "it improves agent recall (ADR-033); tier 0 (auto) is the default.\n"
    )


def _resolve_preset_lifecycle(preset: dict[str, Any], parser: argparse.ArgumentParser) -> str:
    """Validate a preset's ``lifecycle`` tier (#476).

    Only the exact string ``"none"`` disables the lifecycle downstream
    (``inputs.lifecycle != "none"``), so an off-meaning value — a TOML boolean
    ``false``, ``"off"``, a typo'd ``"None"`` — would silently ship the full
    lifecycle overlay, the opposite of the preset author's intent. Reject it up
    front instead (mirrors _resolve_preset_memory).
    """
    raw = preset.get("vars", {}).get("lifecycle", "github")
    if raw not in _LIFECYCLE_TIERS:
        parser.error(
            f"preset {preset['name']!r} declares an invalid lifecycle "
            f"{raw!r}; valid: {', '.join(_LIFECYCLE_TIERS)}"
        )
    # raw matched a tier in _LIFECYCLE_TIERS (all str), so str() is a no-op that
    # only narrows the JSON/TOML-sourced Any back to str for the checker.
    return str(raw)


def _text_field_error(flag: str, value: str, *, allow_empty: bool = False) -> str | None:
    """Return why *value* would corrupt config.yaml, or None if it is clean.

    Shared by the non-interactive gate (:func:`_validate_text_inputs`) and the
    wizard's per-field re-prompt, so an interactive user is corrected at the
    field instead of losing the whole wizard to ``parser.error`` at the end
    (PI review 2026-07). The returned message names *flag* without a ``--`` so
    each caller can prefix it as appropriate.
    """
    # name/description are required, single-line, human-facing fields: a value
    # that is empty or only whitespace slips past the `if not args.name` check
    # (a space is truthy) and renders literal blanks into pyproject.toml / docs.
    if not allow_empty and not value.strip():
        return f"{flag} must not be empty or whitespace-only"
    if (
        '"' in value
        or "\\" in value
        # DEL (0x7F) + the C1 control block (0x80-0x9F, which includes NEL 0x85)
        # are non-printable in the YAML spec — a strict parser (the descriptor
        # oracle + the orchestrator) rejects them even inside a double-quoted
        # scalar (PI-806, found via property-based test). 0x2028/0x2029 are
        # > 0x9F but Python's str.splitlines() breaks a single-line value on
        # them (PI-535). C0 (< 0x20) covers the rest.
        or any(
            ord(ch) < 0x20 or 0x7F <= ord(ch) <= 0x9F or ord(ch) in (0x2028, 0x2029) for ch in value
        )
    ):
        return (
            f"{flag} must not contain double-quotes, backslashes, newlines, or "
            "control/line-separator characters (they corrupt the generated config.yaml)"
        )
    # harbor#967: a name is judged by the standard's own lint, never by a rule
    # copied here. Advisory when harbor is absent (name_error returns None).
    if flag == "name":
        from project_init.naming import name_error

        return name_error(value)
    return None
