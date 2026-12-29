"""Core scaffolding logic — pure functions, no user interaction."""

from __future__ import annotations

import ast
import contextlib
import fnmatch
import hashlib
import json
import os
import re
import shutil
import tempfile
import time
import tomllib
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypeVar

_T = TypeVar("_T")

_PACKAGE_DIR = Path(__file__).resolve().parent
_TEMPLATES_DIR = _PACKAGE_DIR / "templates"
if not _TEMPLATES_DIR.exists():
    # Dev mode: templates live at repo root, not inside the package.
    _TEMPLATES_DIR = _PACKAGE_DIR.parent.parent / "templates"


def templates_dir() -> Path:
    """The directory this process renders templates from.

    Public because staleness is only diagnosable by comparing it to a source
    checkout — see :func:`stale_install`.
    """
    return _TEMPLATES_DIR


def _templates_digest(root: Path) -> str:
    """Content digest of a templates tree: path + bytes of every file.

    ~15ms for the 288-file tree, so it is cheap enough to run before an upgrade.
    Content rather than mtimes: a fresh `uv pip install` rewrites mtimes without
    changing a byte, and warning on that would be a false positive.
    """
    h = hashlib.sha256()
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        # Byte-compiled droppings are not part of the product, and one tree
        # having them would otherwise read as drift.
        if path.suffix == ".pyc" or "__pycache__" in path.parts:
            continue
        h.update(path.relative_to(root).as_posix().encode())
        h.update(path.read_bytes())
    return h.hexdigest()


def payload_digest() -> str:
    """What this install delivers, as a short content digest (yard#995).

    Recorded in every scaffold as ``project_init_digest``. ``project_init_version``
    stays 1.2.2 across every unreleased change, so two repos rendered from
    different sources looked identical. A scaffold is decided by the templates AND
    the code that renders them, so both are hashed (see :func:`_delivering_modules`).
    Same value for any install (wheel, local path, git, editable).
    """
    h = hashlib.sha256(_templates_digest(_TEMPLATES_DIR).encode())
    for path in _delivering_modules():
        h.update(path.name.encode())
        h.update(path.read_bytes())
    return h.hexdigest()[:12]


#: The engines a scaffold runs through: render, record, upgrade, add/remove.
_DELIVERY_ROOTS = ("scaffold", "variables", "upgrade", "concerns")


def _delivering_modules() -> list[Path]:
    """The package modules a scaffold can execute: the import closure of the delivery engines.

    Walked at digest time over ``project_init`` imports, top-level and lazy alike, so a
    module the engines start importing is covered with no list to keep. The CLI, the
    wizard and doctor stay out: they decide nothing a scaffold holds.
    """
    seen: set[str] = set()
    todo = ["__init__", *_DELIVERY_ROOTS]
    while todo:
        name = todo.pop()
        path = _PACKAGE_DIR / f"{name}.py"
        if name in seen or not path.is_file():
            continue
        seen.add(name)
        for node in ast.walk(ast.parse(path.read_bytes())):
            if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                if node.module == "project_init":
                    todo += [a.name for a in node.names]
                elif node.module.startswith("project_init."):
                    todo.append(node.module.split(".")[1])
            elif isinstance(node, ast.Import):
                todo += [
                    a.name.split(".")[1] for a in node.names if a.name.startswith("project_init.")
                ]
    return sorted(_PACKAGE_DIR / f"{n}.py" for n in seen)


def _is_project_init_checkout(root: Path) -> bool:
    pyproject = root / "pyproject.toml"
    if not pyproject.is_file() or not (root / "templates").is_dir():
        return False
    try:
        with pyproject.open("rb") as fh:
            data = tomllib.load(fh)
    except (OSError, tomllib.TOMLDecodeError):
        return False
    # Every level is type-checked before it is walked. `project` being a valid
    # TOML *non-table* (`project = "invalid"`) is syntactically fine, so the
    # decode above succeeds and a chained .get() then raises AttributeError —
    # which, because this runs before upgrade validates its target, aborted every
    # `upgrade` invoked from such a directory with a traceback. An advisory check
    # that can harden into a crash is worse than no check (PR #910 review, P2).
    project = data.get("project")
    if not isinstance(project, dict):
        return False
    return project.get("name") == "project-init"


def stale_install(cwd: Path | None = None) -> Path | None:
    """A project-init checkout at/above *cwd* whose templates differ from ours.

    Returns the checkout root when this process would render templates that are
    NOT the ones in the checkout the user is standing in, and their contents
    actually differ. ``None`` otherwise.

    Why this exists: ``templates/`` is the product, and a non-editable install
    copies it *into* the package. Reinstall the package and the copy freezes;
    keep committing to the checkout and the two diverge. ``project-init upgrade``
    then renders the frozen copy while the user reasonably believes it is
    applying the checkout they are looking at — it reports success having
    re-applied stale files. That is how a fixed prod_guard was re-shipped with
    its vulnerability intact (downstream of PI-903), because the installed
    package still carried the pre-fix template.

    Deliberately advisory, not fatal: someone with a legitimate PyPI install who
    happens to ``cd`` into a clone is doing nothing wrong, and a guard that
    blocks ordinary work gets switched off.
    """
    start = (cwd or Path.cwd()).resolve()
    ours = _TEMPLATES_DIR.resolve()
    for root in (start, *start.parents):
        if not _is_project_init_checkout(root):
            continue
        theirs = (root / "templates").resolve()
        if theirs == ours:
            return None  # editable/dev install — already the checkout's own
        if _templates_digest(theirs) != _templates_digest(ours):
            return root
        return None
    return None


_DOT_PREFIX = "dot_"
_VAR_RE = re.compile(r"\{\{(\w+)\}\}")
# Matches an INNERMOST conditional block — the tempered dot forbids another
# opener inside the body. _render loops to a fixpoint, so nested
# {{#if outer}}...{{#if inner}}...{{/if}}...{{/if}} resolves inside-out.
# A named closing tag must match the opener via the \1 backreference, so
# {{#if x}}...{{/if y}} does NOT match — it's left unrendered (strict mode then
# flags it) instead of silently gating on x and ignoring the typo'd y (PI-205).
_BLOCK_RE = re.compile(
    r"\{\{#if\s+(\w+)\}\}((?:(?!\{\{#if\s).)*?)\{\{/if(?:\s+\1)?\}\}",
    re.DOTALL,
)
# Used by strict mode to detect unrendered handlebars-style markers.
# The (?<!\$) negative lookbehind exempts GitHub Actions expressions (${{ ... }}).
_ANY_PLACEHOLDER_RE = re.compile(r"(?<!\$)\{\{[^}]+\}\}")

# Paths under these dirs are never overwritten on re-run (idempotency).
_PRESERVE_DIRS = {"memory", "vault"}
# Except READMEs — those are always refreshed.
_ALWAYS_OVERWRITE = {"README.md"}
# User-owned governance files (ADR-018, #412): seeded once, then never
# overwritten on re-run/upgrade. Preserved *intrinsically* (not via config.yaml
# globs) so the seed-once lifecycle holds even for a project that adopts
# governance after its initial scaffold, when config.yaml — already carrying a
# record — is not re-rendered (Codex #416). The generated ai-bom.generated.md is
# deliberately absent here: it must refresh every run.
_GOVERNANCE_USER_FILES = frozenset(
    {
        ".agents/governance/SYSTEM_CARD.md",
        ".agents/governance/NO_AI_SYSTEM.md",
        ".agents/governance/ai-declarations.md",
        ".agents/governance/config.json",
    }
)
# Seed-once, owner-owned (harbor#967, #1154): each ratchet gate's baseline (naming, toolchain, doc) is written
# when absent, then seeded from the repo's own findings and only ever shrunk by hand. So is the table of what the
# user said: AGENTS.md names it, so a project with older notes is offered it too (harbor#1972).
# A re-scaffold and an upgrade never compare it to the pristine render.
SEED_ONCE_FILES = frozenset(
    {
        "gates/naming.baseline",
        "gates/toolchain.baseline",
        "gates/doc.baseline",
        ".agents/memory/user-rules.md",
    }
)
# The owner-edited record file. On a re-scaffold it is preserved (not re-rendered)
# once it carries the scaffold record, so hand-edits — preserve list, project_key,
# declined_additions, safety.allow — survive (#296); write_scaffold_record then
# updates the record block in place. A first scaffold (no record) renders it.
_CONFIG_REL = Path(".agents/config.yaml")
# Marker that write_scaffold_record (upgrade.py) appends to .agents/config.yaml
# after a real project-init scaffold. Its PRESENCE — not the file merely
# existing — distinguishes a re-run from a first scaffold (PI-196).
_RECORD_MARKER = (
    "# --- scaffold record (generated by project-init; used by `project-init upgrade`) ---"
)


class TemplateRenderError(Exception):
    """Raised in strict mode when unrendered placeholders survive scaffolding."""


def list_presets() -> list[dict[str, Any]]:
    """Return all available presets as parsed dicts, sorted by name."""
    presets_dir = _TEMPLATES_DIR / "presets"
    results: list[dict[str, Any]] = []
    for p in sorted(presets_dir.glob("*.toml")):
        with p.open("rb") as f:
            results.append(tomllib.load(f))
    return results


def parse_version(value: str | None) -> tuple[int, int, int] | None:
    """Parse a leading ``X.Y.Z`` (optional ``v`` prefix) into a tuple, or None.

    Canonical version parser shared by the upgrade engine and migration notes
    (2026-07 review — was triplicated).
    """
    m = re.match(r"v?(\d+)\.(\d+)\.(\d+)", str(value or ""))
    return (int(m[1]), int(m[2]), int(m[3])) if m else None


def _version_tuple(value: str) -> tuple[int, int, int]:
    """Compat variant: an unparseable version sorts lowest ``(0, 0, 0)``."""
    return parse_version(value) or (0, 0, 0)


def _merge_deps(
    parent: dict[str, dict[str, list[str]]], child: dict[str, dict[str, list[str]]]
) -> dict[str, dict[str, list[str]]]:
    """Union ``scaffolded_project_dependencies`` per language and core/dev kind."""
    merged = {lang: {k: list(v) for k, v in spec.items()} for lang, spec in parent.items()}
    for lang, spec in child.items():
        dest = merged.setdefault(lang, {})
        for kind, deps in spec.items():
            existing = dest.setdefault(kind, [])
            existing.extend(d for d in deps if d not in existing)
    return merged


def _merge_presets(parent: dict[str, Any], child: dict[str, Any]) -> dict[str, Any]:
    """Merge a child preset onto its parent (#252).

    Layers append + dedup; vars and deps union with the child winning; other keys
    (name/description/markers) are overridden by the child.
    """
    merged = dict(parent)
    for key, value in child.items():
        if key not in ("layers", "vars", "extends", "scaffolded_project_dependencies"):
            merged[key] = value
    layers = list(parent.get("layers", []))
    layers.extend(layer for layer in child.get("layers", []) if layer not in layers)
    merged["layers"] = layers
    merged["vars"] = {**parent.get("vars", {}), **child.get("vars", {})}
    merged["scaffolded_project_dependencies"] = _merge_deps(
        parent.get("scaffolded_project_dependencies", {}),
        child.get("scaffolded_project_dependencies", {}),
    )
    merged.pop("extends", None)
    return merged


def _check_preset_compat(preset: dict[str, Any]) -> None:
    """Enforce a preset's ``min_project_init_version`` compat marker (#252)."""
    minimum = preset.get("min_project_init_version")
    if not minimum:
        return
    # A malformed marker (e.g. a hand-authored two-component "1.0") must be a
    # hard error: _version_tuple would sort it lowest (0,0,0), silently
    # disabling the compat gate the preset author asked for.
    if parse_version(str(minimum)) is None:
        msg = (
            f"preset {preset.get('name')!r} has an unparseable "
            f"min_project_init_version {minimum!r} — use X.Y.Z."
        )
        raise ValueError(msg)
    from project_init import __version__

    if _version_tuple(__version__) < _version_tuple(minimum):
        msg = (
            f"preset {preset.get('name')!r} requires project-init >= {minimum} "
            f"(installed {__version__}) — update project-init first."
        )
        raise ValueError(msg)


def load_preset(name: str, _seen: tuple[str, ...] = ()) -> dict[str, Any]:
    """Load a preset by name, resolving ``extends`` inheritance (#252).

    A company preset may ``extends`` a base preset; layers/vars/deps merge with
    the child winning. Cycles raise, and a ``min_project_init_version`` marker is
    enforced after merge.
    """
    presets_dir = _TEMPLATES_DIR / "presets"
    path = presets_dir / f"{name}.toml"
    # A preset name is a bare stem, never a path — reject traversal so a value
    # like `--preset ../../x` can't read a .toml outside presets/ (PI-188).
    safe_name = bool(name) and not ({"/", "\\"} & set(name)) and ".." not in name
    if not safe_name or path.resolve().parent != presets_dir.resolve() or not path.exists():
        available = [p.stem for p in sorted(presets_dir.glob("*.toml"))]
        msg = f"Unknown preset {name!r}. Available: {', '.join(available)}"
        raise ValueError(msg)
    with path.open("rb") as f:
        preset = tomllib.load(f)
    parent_name = preset.get("extends")
    if parent_name:
        if parent_name == name or parent_name in _seen:
            chain = " -> ".join([*_seen, name, parent_name])
            raise ValueError(f"circular preset extends: {chain}")
        preset = _merge_presets(load_preset(parent_name, (*_seen, name)), preset)
    _check_preset_compat(preset)
    return preset


def _toml_str(value: str) -> str:
    """Serialize *value* as an escaped TOML basic string (tomllib has no dumper)."""
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )
    return f'"{escaped}"'


def generate_preset(name: str, *, extends: str, description: str = "", version: str = "") -> Path:
    """Write a starter company preset that extends *extends* (#252).

    Returns the written path. The parent must resolve (catches typos up front),
    and an existing preset is never clobbered. The name must be a safe slug; all
    interpolated values are TOML-escaped so quotes can't corrupt the file.
    """
    if not re.match(r"^[A-Za-z0-9._-]+$", name or ""):
        raise ValueError(f"invalid preset name {name!r} — use letters, digits, '.', '_', '-'")
    load_preset(extends)  # validates the base exists + is compatible
    path = _TEMPLATES_DIR / "presets" / f"{name}.toml"
    if path.exists():
        raise ValueError(f"preset {name!r} already exists at {path}")
    desc = description or f"Company preset extending {extends}."
    lines = [
        f"# Company preset: {name} (generated by project-init, #252)",
        f"name = {_toml_str(name)}",
        f"description = {_toml_str(desc)}",
        f"extends = {_toml_str(extends)}",
    ]
    if version:
        lines.append(f"min_project_init_version = {_toml_str(version)}")
    lines += [
        "",
        "[vars]",
        "# House defaults + custom template variables for this preset. A value",
        "# here fills a variable the CLI left unset (e.g. project_owner,",
        "# license_holder) and adds new ones your own layers reference; an",
        "# explicit CLI flag always wins. Across an extends chain, this child's",
        "# vars win over the parent's.",
        "",
        "# Dependencies recorded and merged across the extends chain for external",
        "# tooling to read. NOTE: project-init does not itself install these — it",
        "# emits no pyproject.toml — so treat this as a manifest, not an installer.",
        "[scaffolded_project_dependencies.python]",
        "core = []",
        "dev = []",
        "",
    ]
    # newline="\n" keeps rendered output LF even if the scaffolder runs on a
    # native-Windows Python (PI-362). No effect under WSL/macOS.
    path.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    return path


# Agents whose native wiring ships as a template layer (PI-137); ollama is
# instructions-level only. Antigravity ships .agents/skills via this layer and its
# hooks via surfaces.py (PI-386). Single source for scaffold + upgrade (PI-189).
_AGENT_LAYERS = ("codex", "antigravity", "amp", "junie")


# Version of the machine-readable descriptor contract a root orchestrator reads
# (#498, ADR-025): the config.yaml `memory:` block schema + the top-level
# descriptor fields. Bumped only when that contract changes shape — independent
# of project_init_version (the tool version). A child config that PREDATES this
# field is contract v0 by the reader's rule; the scaffolder always stamps current.
CONTRACT_VERSION = "2"

_MEMORY_TIERS = {
    "auto": "0",
    "obsidian-only": "1",
    "obsidian-graphify": "2",
    "obsidian-graphify-rag": "3",
}

#: Legacy memory-stack spellings the descriptor contract declares PERMANENT
#: aliases (#466), recording a prior rename regression as the reason. They are
#: canonicalised here — in the lowest module that knows about stacks — rather
#: than at each call site, because #958 was exactly a call site that forgot:
#: `variables` normalised on the scaffold path, the two `upgrade` emit paths did
#: not, and the recorded stack is precisely where a legacy alias lives.
_MEMORY_STACK_ALIASES = {"obsidian": "obsidian-only"}


def normalize_memory_stack(memory_stack: str) -> str:
    """Canonical stack name for *memory_stack*, resolving permanent aliases.

    Unknown values pass through unchanged: this resolves documented aliases, it
    does not validate. `_MEMORY_STACKS` in `variables` owns validation.
    """
    return _MEMORY_STACK_ALIASES.get(memory_stack, memory_stack)


def memory_tier(memory_stack: str) -> str:
    """Descriptor tier number for *memory_stack* (#498, ADR-024).

    The rung on the recall ladder a root orchestrator (ADR-025) reads to feature-
    detect a child's retrieval surfaces: ``auto``→0, ``obsidian-only``→1,
    ``obsidian-graphify``→2, ``obsidian-graphify-rag``→3. ``none`` returns ``""``
    (no descriptor — the config memory block is gated out). Single source for the
    scaffold + the two upgrade emit paths so they never diverge (PI-189).

    Aliases are resolved first (#958). Before that, ``memory_tier("obsidian")``
    — a spelling the contract guarantees forever — returned ``""``, and the
    producer rendered a blank ``tier:`` beside a PRESENT ``vault_path``: a record
    both schemas reject, which the runtime reader then read as tier 0. A tier-2
    project lost its retrieval surfaces while `doctor` printed ``[ok]``.
    """
    return _MEMORY_TIERS.get(normalize_memory_stack(memory_stack), "")


def memory_layers(memory_stack: str) -> list[str]:
    """Template layers contributed by the memory backend (#466, #497).

    The ladder is a strict superset chain (ADR-024): ``auto`` → ``["auto"]``
    (flat agent facts in ``.agents/memory/`` — no vault); ``obsidian-only`` →
    ``["auto", "obsidian"]`` (adds the human Obsidian vault on top of the memory
    facts); ``obsidian-graphify`` → ``["auto", "obsidian", "graphify"]`` (adds
    the derived code knowledge graph); ``obsidian-graphify-rag`` → ``["auto",
    "obsidian", "graphify", "rag"]`` (tier 3, ADR-024 §4 — adds the RAG *seam*:
    docs + a user-run setup stub + the ``rag_endpoint`` descriptor, no engine
    and no dependency; the tool pick stays parked in #495); ``none`` → ``[]``.
    The memory backend
    used to be hard-coded in each preset's ``layers``; it is now derived from
    the recorded ``memory_stack`` so memory can be declined (``none``) and so
    scaffold + upgrade derive the same layers (PI-189).
    """
    if memory_stack == "auto":
        return ["auto"]
    if memory_stack == "obsidian-only":
        return ["auto", "obsidian"]
    if memory_stack == "obsidian-graphify":
        return ["auto", "obsidian", "graphify"]
    if memory_stack == "obsidian-graphify-rag":
        return ["auto", "obsidian", "graphify", "rag"]
    return []


def overlay_layers(  # noqa: PLR0913 — one parameter per independent overlay selector
    agents: str | list[str],
    *,
    no_plugin: bool,
    memory_stack: str = "none",
    lifecycle: bool = False,
    multi_model: bool = False,
    governance: bool = False,
    observability: bool = False,
) -> list[str]:
    """Extra template layers appended to a preset beyond its base definition.

    The memory overlays derived from ``memory_stack`` (#466) come first — right
    after ``base`` — preserving the historical layer order from when presets
    listed obsidian/graphify in ``layers``. Then the ``fallback`` layer when
    plugins are off, then the GitHub-lifecycle overlay (#476/ADR-021): the
    ``lifecycle`` layer (scripts, the DAG library, board/wiki/validation
    workflows, issue/PR templates — scaffolded in both plugin and no-plugin
    modes) plus ``lifecycle-fallback`` (the lifecycle guard hooks + skills,
    copied only with --no-plugin; in plugin mode they ship as the separate
    ``project-init-lifecycle`` plugin). Then the per-agent overlays (PI-137)
    and the opt-in ``multi_model`` (ADR-016, #351), ``governance`` (ADR-018,
    #410), and ``observability`` (ADR-019, #404) overlays. One source for both
    the scaffolder and the ``upgrade`` re-render, so they can never derive a
    different layer set (PI-189).

    ``memory_stack`` defaults to ``"none"`` and ``lifecycle`` to ``False`` so
    overlay-agnostic callers (e.g. ``agent_layers()``) are unaffected; full
    scaffold/upgrade pass the resolved values explicitly. Note ``lifecycle`` is
    an opt-OUT in the CLI (default ON) — it is the resolved boolean here, so a
    declined lifecycle (``--lifecycle none``) passes ``False``.
    """
    chosen = {a.strip() for a in (agents.split(",") if isinstance(agents, str) else agents)}
    extra = memory_layers(memory_stack)
    if no_plugin:
        extra = [*extra, "fallback"]
    if lifecycle:
        extra = [*extra, "lifecycle"]
        if no_plugin:
            extra = [*extra, "lifecycle-fallback"]
    extra = [*extra, *(a for a in _AGENT_LAYERS if a in chosen)]
    if multi_model:
        extra = [*extra, "multi-model"]
    if governance:
        extra = [*extra, "governance"]
    if observability:
        extra = [*extra, "observability"]
    return extra


def marketplace_source_vars(repo_url: str) -> dict[str, str]:
    """Host-aware plugin-marketplace source fields for settings.json (ADR-013, #248).

    Claude Code's ``source: github`` shorthand resolves only on public github.com;
    other hosts (GHES, GHE.com) need a full git URL. Returns the template flags +
    values so the scaffolded marketplace points at the fork's actual host instead
    of assuming github.com — which the old ``removeprefix("https://github.com/")``
    silently broke (left a full URL in an ``owner/repo`` field).
    """
    host = re.sub(r"^[a-zA-Z][\w+.-]*://", "", repo_url)  # strip scheme
    host = re.sub(r"^[^@/]*@", "", host)  # strip userinfo (e.g. git@)
    host = re.split(r"[/:]", host, maxsplit=1)[0]
    slug = re.sub(r"\.git$", "", repo_url.rstrip("/"))
    slug = re.sub(r"^.*[/:]([^/]+/[^/]+)$", r"\1", slug)
    is_github = host == "github.com"
    # rstrip("/") first so a trailing-slash input doesn't yield "…/repo/.git"
    # (2026-07 review).
    clean = repo_url.rstrip("/")
    url = clean if clean.endswith(".git") else f"{clean}.git"
    return {
        "project_init_repo": slug,  # owner/repo — github source + display
        "project_init_repo_url": url,  # full clone URL — git source (non-github hosts)
        "project_init_host": host or "github.com",  # observability record (#259)
        "project_init_github": "true" if is_github else "",
        "project_init_enterprise": "" if is_github else "true",
    }


def _render(text: str, variables: dict[str, str]) -> str:
    """Replace {{var}} placeholders and process {{#if var}}...{{/if var}} blocks.

    Conditional blocks may nest; each pass substitutes the innermost blocks,
    looping until no block remains (unclosed markers survive for strict mode
    to flag).
    """
    text = _process_blocks(text, variables)
    # Then simple variable substitution.
    return _VAR_RE.sub(lambda m: variables.get(m.group(1), m.group(0)), text)


def _process_blocks(text: str, variables: dict[str, str]) -> str:
    """Resolve {{#if var}}...{{/if var}} blocks, innermost-first, to a fixpoint."""

    def _replace_block(m: re.Match[str]) -> str:
        key = m.group(1)
        return m.group(2) if variables.get(key) else ""

    while True:
        replaced = _BLOCK_RE.sub(_replace_block, text)
        if replaced == text:
            break
        text = replaced
    return text


def _unrendered_markers(text: str, variables: dict[str, str]) -> list[str]:
    """Markers in template *source* that variable substitution will not resolve.

    Scans after block processing but before substitution, so ``{{...}}`` text
    arriving through a variable VALUE (e.g. a project description containing
    literal handlebars) is data, not a template defect, and is never flagged.
    """
    blocked = _process_blocks(text, variables)
    offenders: list[str] = []
    for match in _ANY_PLACEHOLDER_RE.finditer(blocked):
        var = _VAR_RE.fullmatch(match.group())
        if var and var.group(1) in variables:
            continue  # will be substituted
        offenders.append(match.group())
    return offenders


def slugify(name: str) -> str:
    """Kebab-case *name* for identifier-ish template slots (deploy app names).

    Lowercase, non-alphanumerics collapse to single hyphens; a name with no
    ASCII alphanumerics at all yields "" — callers pick their own fallback.
    """
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def _dot_rename(name: str) -> str:
    """Rename 'dot_foo' to '.foo'."""
    if name.startswith(_DOT_PREFIX):
        return "." + name[len(_DOT_PREFIX) :]
    return name


def read_preserve_globs(target: Path) -> list[str]:
    """User-declared extra preserve globs from ``.agents/config.yaml`` (#243).

    Reads a single-line ``preserve: ["a", "b/*"]`` JSON array (a valid YAML flow
    sequence, parseable with stdlib — consistent with the scaffold record's
    single-line JSON values). Returns ``[]`` when the file or key is absent or
    malformed; the built-in ``memory``/``vault`` defaults always apply on top.
    """
    config = target / ".agents" / "config.yaml"
    try:
        # errors="ignore" so a pre-existing non-UTF-8 config.yaml degrades to
        # "no extra globs" instead of crashing the first scaffold (PI-535) —
        # consistent with _has_scaffold_record's tolerance of undecodable bytes.
        text = config.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return []
    # raw_decode parses the first complete JSON array and ignores whatever
    # follows, so globs with fnmatch character classes (``file[0-9].txt``,
    # PR #295 review) survive, and a trailing comment that itself ends in
    # ``]`` no longer breaks the parse and silently drops every glob
    # (2026-07 review).
    m = re.search(r"^[ \t]*preserve:[ \t]*(\[.*)$", text, re.MULTILINE)
    if not m:
        return []
    try:
        value, _ = json.JSONDecoder().raw_decode(m.group(1))
    except json.JSONDecodeError:
        return []
    return [str(p) for p in value] if isinstance(value, list) else []


def _matches_preserve_glob(rel: Path, globs: list[str]) -> bool:
    """True if *rel* matches any user preserve glob (#243).

    Tests the full posix path, the bare filename, and a directory prefix, so
    ``ci.yml`` also catches a nested ``.github/workflows/ci.yml``, ``docs/*.md``
    is a path glob, and ``build`` preserves the whole ``build/`` subtree.
    """
    posix = rel.as_posix()
    for raw in globs:
        pat = raw.strip()
        if pat and (
            fnmatch.fnmatch(posix, pat)
            or fnmatch.fnmatch(rel.name, pat)
            or posix.startswith(pat.rstrip("/") + "/")
        ):
            return True
    return False


def _should_preserve(rel_path: Path, target: Path, preserve_globs: list[str] | None = None) -> bool:
    """Return True if this file should be skipped on re-run.

    Built-in ``memory``/``vault`` dirs plus any user-declared *preserve_globs*
    (#243) are protected; READMEs are refreshed unless explicitly preserved.
    An explicit user glob outranks the README refresh rule — otherwise
    ``preserve: ["README.md"]`` would be silently ineffective while ``upgrade``
    honors the same glob (2026-07 review).

    KEEP IN SYNC with ``upgrade._is_preserved``, which encodes the same
    governance/glob/README/preserve-dir policy at manifest-recording time. If
    the two disagree about what is "managed", scaffold and upgrade drift apart.
    """
    dest = target / rel_path
    if not dest.exists():
        return False
    if _matches_preserve_glob(rel_path, preserve_globs or []):
        return True
    if rel_path.name in _ALWAYS_OVERWRITE:
        return False
    if rel_path.as_posix() in _GOVERNANCE_USER_FILES | SEED_ONCE_FILES:
        return True
    # A re-scaffold must not clobber a hand-edited config.yaml that already
    # carries a scaffold record (#296); write_scaffold_record updates the record
    # block in place afterwards. A first scaffold (no record) still renders it.
    if rel_path == _CONFIG_REL and _has_scaffold_record(dest):
        return True
    return any(part in _PRESERVE_DIRS for part in rel_path.parts)


def hash_bytes(data: bytes) -> str:
    """Content hash used by the scaffold-record manifest (shared with upgrade)."""
    return hashlib.sha256(data).hexdigest()


def _edited_since_record(dest: Path, rel_path: Path, manifest: dict[str, str]) -> bool:
    """True when *dest* exists but is not the unedited content this tool recorded.

    On a re-run over a recorded project the manifest hash is the only way to
    tell a still-pristine managed file from one the user edited (or created
    themselves): a missing entry means the file is not ours, a hash mismatch
    means it was edited. Either way overwriting would destroy user work, so
    ``.new``-sibling protection must engage exactly as on a first scaffold.
    An empty/legacy manifest therefore conservatively protects every existing
    file (2026-07 review, C1).
    """
    if not dest.exists():
        return False
    if not dest.is_file():
        # A directory (or other non-file) sits where the template renders a
        # file. It is not our pristine managed file, so it is "owned" — the
        # caller then parks the render as a `.new` sibling instead of crashing
        # on IsADirectoryError (2026-07 review, Copilot).
        return True
    recorded = manifest.get(rel_path.as_posix())
    return recorded is None or hash_bytes(dest.read_bytes()) != recorded


def _recorded_manifest(target: Path) -> dict[str, str]:
    """Recorded content hashes for *target*, ``{}`` when absent or unreadable."""
    # Lazy import: upgrade imports scaffold at module level, so the reverse
    # dependency must stay function-local to avoid a cycle.
    from project_init.upgrade import read_recorded_manifest

    return read_recorded_manifest(target)


def _rendered_bytes(src: Path, variables: dict[str, str], is_template: bool) -> bytes | None:
    """Return the bytes scaffolding would write for *src*, or None if skipped.

    Mirrors :func:`_emit_file`'s content rules without touching the filesystem,
    so callers can compare against an existing file before deciding to write.
    """
    if is_template:
        rendered = _render(src.read_text(encoding="utf-8"), variables)
        if not rendered.strip():
            return None
        return rendered.encode("utf-8")
    return src.read_bytes()


def _write_bytes(dest: Path, content: bytes, src: Path) -> None:
    """Write *content* to *dest*, preserving *src*'s executable bit."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(content)
    if src.stat().st_mode & 0o111:
        dest.chmod(dest.stat().st_mode | 0o111)


def _new_sibling(dest: Path, content: bytes) -> Path:
    """Pick a ``.new`` sibling path for a file we must not overwrite (PI-179).

    Mirrors the upgrade conflict convention: an existing ``.new`` may hold a
    user's in-progress merge, so reuse it only when its content already equals
    the fresh render; otherwise take ``.new.1``, ``.new.2``, …
    """
    candidate = dest.parent / (dest.name + ".new")
    counter = 0
    while candidate.exists() and candidate.read_bytes() != content:
        counter += 1
        candidate = dest.parent / (dest.name + f".new.{counter}")
    return candidate


def _has_pending_sibling(dest: Path) -> bool:
    """True if an unresolved ``.new``/``.new.N`` sibling already exists for *dest*.

    A pending sibling means a prior scaffold preserved this file and the user
    has not merged it yet, so a re-run must keep protecting it (PI-179).
    """
    base = dest.name + ".new"
    if (dest.parent / base).exists():
        return True
    # Only numeric suffixes are ours (`.new.1`, `.new.2`, … from _new_sibling);
    # a user's `foo.new.backup` must not permanently re-engage protection.
    return any(p.name[len(base) + 1 :].isdigit() for p in dest.parent.glob(base + ".*"))


def _protected_as_sibling(
    src: Path, dest: Path, variables: dict[str, str], is_template: bool, *, owned: bool
) -> Path | None:
    """Write the fresh render beside *dest* instead of overwriting it (PI-179).

    Returns the ``.new`` sibling path written when *dest* is a user-owned file
    that must be protected — it exists with content differing from the render
    and the caller determined ownership (first scaffold, a pending unresolved
    sibling, or a manifest-hash mismatch on a re-run). Returns None when the
    normal write should proceed.
    """
    if not owned or not dest.exists():
        return None
    content = _rendered_bytes(src, variables, is_template)
    if content is None:
        return None
    # A directory sits where the template renders a file: we can neither read it
    # as bytes nor overwrite it, so always park the render as a `.new` sibling
    # rather than crashing on IsADirectoryError (2026-07 review, Copilot).
    if dest.is_file() and dest.read_bytes() == content:
        return None
    sibling = _new_sibling(dest, content)
    _write_bytes(sibling, content, src)
    return sibling


@dataclass
class _ProtectionGuard:
    """Per-run overwrite-protection state for the non-strict scaffold loop.

    Decides, per file, whether the loop must skip it: preservation checks
    against the actual target (strict mode writes to temp and gates at commit
    time in _commit_staged instead), and overwrite protection (PI-179) never
    clobbers a user-owned file — the render is parked as a ``.new`` sibling.
    A file is user-owned on the first scaffold, while an unresolved sibling is
    pending, or when a re-run finds it edited/unrecorded per the manifest
    hashes (2026-07 review, C1). A path an earlier layer of THIS run already
    wrote or parked never re-fires: later layers legitimately overwrite
    earlier ones, and byte-identical cross-layer copies (.agents/skills/*)
    must not emit duplicate conflict entries per layer.
    """

    target: Path
    variables: dict[str, str]
    preserve_globs: list[str]
    first_scaffold: bool
    manifest: dict[str, str]
    conflicts: list[tuple[Path, Path]] | None
    written: set[Path]
    protected: set[Path] = field(default_factory=set)

    def preserved_or_parked(self, src: Path, dest: Path, rel_path: Path, is_template: bool) -> bool:
        """True when the loop must skip this file (preserved or parked)."""
        if _should_preserve(rel_path, self.target, self.preserve_globs):
            return True
        if self.conflicts is None or rel_path in self.written:
            return False
        if rel_path in self.protected:
            return True
        owned = (
            self.first_scaffold
            or _has_pending_sibling(dest)
            or _edited_since_record(dest, rel_path, self.manifest)
        )
        sibling = _protected_as_sibling(src, dest, self.variables, is_template, owned=owned)
        if sibling is None:
            return False
        self.conflicts.append((rel_path, rel_path.parent / sibling.name))
        self.protected.add(rel_path)
        return True


def _output_rel_path(src: Path, layer_dir: Path) -> tuple[Path, bool]:
    """Map a template source file to its output-relative path.

    Renames ``dot_`` segments to dotfiles and strips the ``.tmpl`` suffix.
    Returns the relative path and whether the file is a render template.
    """
    rel_parts = [_dot_rename(p) for p in src.relative_to(layer_dir).parts]
    is_template = rel_parts[-1].endswith(".tmpl")
    if is_template:
        rel_parts[-1] = rel_parts[-1][: -len(".tmpl")]
    return Path(*rel_parts), is_template


def _emit_file(
    src: Path,
    dest: Path,
    variables: dict[str, str],
    is_template: bool,
) -> str | None:
    """Write one template file to *dest*; return rendered text for .tmpl files.

    Returns None when the file was skipped: a template whose rendered output
    is empty or whitespace-only is not created at all. Wrapping an entire
    .tmpl file in ``{{#if lang}}...{{/if}}`` therefore makes the file itself
    conditional on that variable.
    """
    if is_template:
        rendered = _render(_read_template_text(src), variables)
        if not rendered.strip():
            return None
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(rendered, encoding="utf-8", newline="\n")  # LF on all hosts (PI-362)
    else:
        rendered = ""
        dest.parent.mkdir(parents=True, exist_ok=True)
        _copy_template_file(src, dest)

    # Preserve executable bit.
    if _template_stat(src).st_mode & 0o111:
        dest.chmod(dest.stat().st_mode | 0o111)
    return rendered


def _retry_template_io(fn: Callable[[], _T]) -> _T:
    """Retry a source-template read that races with an editable checkout."""
    for attempt in range(3):
        try:
            return fn()
        except FileNotFoundError:
            if attempt == 2:
                raise
            time.sleep(0.01)
    raise AssertionError("unreachable")


def _read_template_text(src: Path) -> str:
    return _retry_template_io(lambda: src.read_text(encoding="utf-8"))


def _copy_template_file(src: Path, dest: Path) -> None:
    _retry_template_io(lambda: shutil.copy2(src, dest))


def _template_stat(src: Path) -> os.stat_result:
    return _retry_template_io(src.stat)


def _validate_no_placeholders(offenders: list[str]) -> None:
    """Raise TemplateRenderError if any template kept an unresolvable ``{{...}}`` marker."""
    if offenders:
        msg = "strict mode: unrendered placeholders survived scaffolding:\n  " + "\n  ".join(
            offenders
        )
        raise TemplateRenderError(msg)


def _iter_layer_files(layers: list[str]) -> Iterator[tuple[Path, Path]]:
    """Yield (src, layer_dir) for every file across the preset's template layers.

    Python bytecode caches are skipped: a developer's local templates/ tree
    accumulates ``__pycache__/*.pyc`` next to the hook/script sources (after the
    test suite or any import compiles them), and copying those into scaffolds
    pollutes the project with stale bytecode that also trips ``upgrade``'s drift
    report. Never a real template file, on any host (#470 e2e).
    """
    for layer_name in layers:
        layer_dir = _TEMPLATES_DIR / layer_name
        if not layer_dir.exists():
            msg = f"Template layer {layer_name!r} not found at {layer_dir}"
            raise FileNotFoundError(msg)
        for src in sorted(layer_dir.rglob("*")):
            if src.is_dir():
                continue
            if "__pycache__" in src.parts or src.suffix in (".pyc", ".pyo"):
                continue
            yield src, layer_dir


def _commit_staged(
    work_dir: Path,
    target: Path,
    staged: list[Path],
    *,
    first: bool = False,
    conflicts: list[tuple[Path, Path]] | None = None,
) -> list[Path]:
    """Copy validated files from the strict-mode staging dir into *target*.

    Honors rerun idempotency: user-owned memory/vault files are not overwritten.
    When a *conflicts* list is passed (protection, PI-179), a user-owned file
    with different content is kept and the fresh render lands as a ``.new``
    sibling. A file is user-owned on the *first* scaffold, on any run while an
    unresolved sibling from an earlier run is still pending, or when a re-run
    finds it edited/unrecorded per the manifest hashes (2026-07 review, C1).
    Each protected file is recorded as ``(original_rel, sibling_rel)``.
    """
    created: list[Path] = []
    target.mkdir(parents=True, exist_ok=True)
    preserve_globs = read_preserve_globs(target)
    manifest = {} if first else _recorded_manifest(target)
    for rel_path in staged:
        if _should_preserve(rel_path, target, preserve_globs):
            continue
        src = work_dir / rel_path
        dest = target / rel_path
        dest.parent.mkdir(parents=True, exist_ok=True)
        protect = conflicts is not None and (
            first or _has_pending_sibling(dest) or _edited_since_record(dest, rel_path, manifest)
        )
        # A directory sitting where a file belongs can't be read or overwritten;
        # under protection it becomes a `.new` sibling, matching the non-strict
        # path rather than crashing on IsADirectoryError (2026-07 review, Copilot).
        collision = dest.exists() and not dest.is_file()
        if protect and dest.exists() and (collision or dest.read_bytes() != src.read_bytes()):
            sibling = _new_sibling(dest, src.read_bytes())
            shutil.copy2(src, sibling)
            # `protect` is only True when `conflicts is not None`; assert so the
            # type checker sees the narrowing the boolean already guarantees.
            assert conflicts is not None
            conflicts.append((rel_path, sibling.relative_to(target)))
            continue
        shutil.copy2(src, dest)
        created.append(rel_path)
    return created


def _has_scaffold_record(config_file: Path) -> bool:
    """Return True if .agents/config.yaml carries the scaffold record marker.

    A read failure (permissions, or the file removed between the check and the
    read) is treated as "no record" so overwrite protection stays on and user
    files are preserved rather than aborting the scaffold (PI-196 review).
    """
    try:
        return config_file.exists() and (
            _RECORD_MARKER in config_file.read_text(encoding="utf-8", errors="ignore")
        )
    except OSError:
        return False


def _coerce_preset_var(value: object) -> str:
    """Coerce a TOML ``[vars]`` value to the string convention templates expect.

    Gate variables follow the ``"true"``/``""`` convention that ``{{#if x}}``
    reads via a non-empty check, so a TOML boolean must map onto it: ``true`` →
    ``"true"``, ``false`` → ``""`` (OFF). A naive ``str(False)`` yields the
    non-empty ``"False"``, which reads as truthy and would ENABLE a gate a preset
    set to false — the opposite of intent. Everything else stringifies directly.
    """
    if isinstance(value, bool):
        return "true" if value else ""
    return str(value)


# Preset [vars] keys consumed by CLI/upgrade resolution (tier/flag selection),
# not template variables — see the skip inside _apply_preset_vars. `observability`
# is flag-only (no preset var in v1) yet HAS a base-template gate
# ({{#if observability}} in config.yaml.tmpl); its layer is wired from the CLI
# flag alone, so copying a preset var here would turn the descriptor gate ON while
# the .agents/observability/ layer stays absent — config.yaml would advertise a
# retrieval surface the project never scaffolded. (multi_model deliberately stays
# out: it has no base-template gate and its preset-var flow is intended, #252.)
_PRESET_CONTROL_KEYS = frozenset({"memory_stack", "lifecycle", "governance", "observability"})


def owner_handle(owner: str) -> str:
    """*owner* as CODEOWNERS accepts it: each bare GitHub login gains its "@" (yard#1105).

    "@user", "@org/team" and an email already hold an "@" and are kept as given.
    Several owners, split by whitespace or commas, come out space-separated:
    CODEOWNERS rejects a comma.
    """
    return " ".join(t if "@" in t else f"@{t}" for t in owner.replace(",", " ").split())


def normalized_variables(variables: dict[str, str]) -> dict[str, str]:
    """The render context with each value in the form its templates need (yard#1105)."""
    return {**variables, "project_owner": owner_handle(variables.get("project_owner", ""))}


def _apply_preset_vars(variables: dict[str, str], preset: dict[str, Any]) -> dict[str, str]:
    """Merge preset ``[vars]`` (#252) into the render variables.

    The single chokepoint every engine (scaffold/upgrade/add/remove) funnels
    through. A company preset uses ``[vars]`` for house defaults (project_owner,
    license_holder, …) and to add custom template variables its own layers
    reference. Each fills a variable the resolved inputs left empty and adds
    preset-only keys; an explicit value (e.g. from ``--owner``) is non-empty and
    always wins, so ``--owner`` overrides a preset's project_owner. Values are
    coerced to the template string convention (see :func:`_coerce_preset_var`).

    ``license_holder`` is derived from the owner upstream, so it is non-empty
    before this runs and the fill guard would leave it out of step with a
    preset-supplied ``project_owner``; re-derive it here so CODEOWNERS and the
    LICENSE copyright agree (PI review 2026-07).
    """
    preset_vars = preset.get("vars") or {}
    if not preset_vars:
        return variables
    merged = dict(variables)
    owner_was_unset = not merged.get("project_owner")
    for key, value in preset_vars.items():
        # Control keys (memory_stack/lifecycle/governance) configure the
        # CLI/upgrade resolution itself and are already folded into the render
        # variables upstream with the right precedence. Merging them here
        # collides with the same-named gate variables: a `governed` preset's
        # `governance = true` would refill the gate an explicit
        # `remove governance` set to "" (never converging), and a preset's
        # `lifecycle = "none"` — a tier name, not a gate — is a TRUTHY string
        # that would turn every {{#if lifecycle}} block ON (2026-07 review).
        if key in _PRESET_CONTROL_KEYS:
            continue
        if not merged.get(key):
            merged[key] = _coerce_preset_var(value)
    # If the preset supplied the owner into an empty slot (no --owner) and did
    # not itself pin license_holder, keep the LICENSE copyright in step with the
    # now-set project_owner — matching _build_variables' derivation (strip "@").
    if owner_was_unset and merged.get("project_owner") and "license_holder" not in preset_vars:
        merged["license_holder"] = merged["project_owner"].removeprefix("@")
    return merged


# Harness directory each non-Claude surface gets (surfaces.SURFACES / the
# per-agent overlays). antigravity lives in `.agents/`, which always exists, and
# ollama, amp and vscode generate no directory of their own, so none is listed.
_SURFACE_DIRS = {
    "codex": ".codex/",
    "cursor": ".cursor/",
    "junie": ".junie/",
}


def _presence_flags(root: Path, variables: dict[str, str]) -> dict[str, str]:
    """Gate flags for what the rendered instructions may name (harbor#967).

    AGENTS.md used to name `just`, `code-map.md` and every harness directory
    whatever the repo held. A path an agent is told to open that is not there is
    a defect nobody sees until an agent trips on it, so the names the file uses
    are decided here from the project, not from the template's assumptions.
    *root* is the real project (``detect_root`` on upgrade, which renders into a
    staging dir).
    """
    # The justfile recipes only exist where a justfile does: one already in the
    # project, or the one this run writes for a language that has a template.
    has_just = bool(
        variables.get("lint_command")
        and (variables.get("justfile") or (root / "justfile").is_file())
    )
    # The map is generated on demand (`just code-map`), never written by a
    # scaffold, so the path is named only once it exists.
    # An upgrade renders before it renames CODE_MAP.md, so the old name counts too (yard#1169).
    docs = root / ".agents" / "docs"
    has_code_map = any((docs / name).is_file() for name in ("code-map.md", "CODE_MAP.md"))
    can_make_code_map = bool(has_just and variables.get("python"))
    agents = [a.strip() for a in variables.get("agents", "").split(",")]
    dirs = ", ".join(f"`{_SURFACE_DIRS[a]}`" for a in agents if a in _SURFACE_DIRS)
    # A project with no language template runs its own recorded commands in CI (yard#1162 #27).
    own = not any(variables.get(lang) for lang in ("python", "node", "go", "rust"))
    lint = variables.get("lint_command", "") if own else ""
    test = variables.get("test_command", "") if own else ""
    # A repo's own 0001-* record keeps its number: no second D-1 (yard#1168). An upgrade renders
    # before it moves the older homes into docs/decisions/, so they count too.
    taken = any(
        p.name != "0001-record-decisions.md"
        for home in (
            "docs/decisions",
            ".agents/docs/decisions",
            ".agents/docs/adr",
            ".claude/docs/adr",
        )
        for p in root.glob(f"{home}/0001-*.md")
    )
    return {
        "first_decision_free": "" if taken else "true",
        "ci_own_commands": "true" if lint or test else "",
        "ci_lint_command": lint,
        "ci_test_command": test,
        "ci_needs_just": "true" if any(c.split()[:1] == ["just"] for c in (lint, test)) else "",
        "has_just": "true" if has_just else "",
        "no_just": "" if has_just else "true",
        "has_code_map": "true" if has_code_map else "",
        "code_map_makeable": "true" if can_make_code_map and not has_code_map else "",
        "surface_dirs": dirs,
    }


def scaffold(  # noqa: PLR0913 — orthogonal engine knobs, all keyword-only
    target: Path,
    preset: dict[str, Any],
    variables: dict[str, str],
    *,
    strict: bool = False,
    conflicts: list[tuple[Path, Path]] | None = None,
    detect_root: Path | None = None,
) -> list[Path]:
    """Copy + render template layers into *target*. Return created file paths.

    *detect_root* is where generated inventories read the project's live state
    (e.g. the AIBOM's CCR route detection); defaults to *target*. Upgrade/
    add/remove render into a staging dir, whose freshly-copied template configs
    would otherwise shadow the real project's — they pass the real project root
    here.

    A .tmpl file whose rendered output is empty or whitespace-only is skipped
    entirely (see :func:`_emit_file`) — this is how language-specific config
    files are made conditional.

    When *strict* is True, raise :class:`TemplateRenderError` if any
    ``{{...}}`` placeholder or unclosed conditional survives rendering.

    In strict mode, all output is written to a temporary directory first.
    Only on successful validation are rendered files committed to target.

    Passing a *conflicts* list turns on overwrite protection (PI-179): a
    user-owned file whose content differs from the fresh render is never
    overwritten — the render is written as a ``<file>.new`` sibling and the pair
    ``(original_rel, sibling_rel)`` is appended to *conflicts*. A file counts as
    user-owned on the first scaffold (no recorded ``config.yaml``); on any later
    run while an unresolved sibling from an earlier run is still pending; or on
    a re-run when the recorded manifest hash shows it was edited (or never
    recorded) since the last scaffold (2026-07 review, C1) — so neither a first
    run nor a re-run clobbers a file the user owns. memory/vault preservation is
    unchanged either way.
    """
    import uuid

    # A pre-existing .agents/config.yaml only proves a prior project-init run
    # when it carries the scaffold record marker; a hand-written or third-party
    # config.yaml must still count as a first scaffold so existing user files are
    # protected as `.new` siblings rather than silently overwritten (PI-196).
    _config_file = target / ".agents" / "config.yaml"
    first_scaffold = not _has_scaffold_record(_config_file)
    preserve_globs = read_preserve_globs(target)
    # On a re-run the recorded manifest hashes tell user-edited files apart from
    # pristine managed ones, so protection can engage for exactly the edited
    # set instead of silently clobbering it (2026-07 review, C1).
    manifest = {} if first_scaffold else _recorded_manifest(target)

    layers: list[str] = preset["layers"]
    variables = normalized_variables(_apply_preset_vars(variables, preset))
    variables = {**variables, **_presence_flags(detect_root or target, variables)}
    created: list[Path] = []
    staged: list[Path] = []
    written: set[Path] = set()  # paths this run has emitted (later layers may overwrite)
    placeholder_offenders: list[str] = []  # for strict-mode scan

    # For strict mode: write to temp, validate, then copy into target.
    # Non-strict: write directly to target (best-effort behavior acceptable per PI-21).
    if strict:
        # Use a temp directory under target.parent so staged files are close to
        # the final target. UUID suffix prevents collisions.
        temp_suffix = f".partial-{uuid.uuid4().hex[:8]}"
        work_dir = target.parent / (target.name + temp_suffix)
    else:
        work_dir = target
    work_dir.mkdir(parents=True, exist_ok=True)

    guard = _ProtectionGuard(
        target=target,
        variables=variables,
        preserve_globs=preserve_globs,
        first_scaffold=first_scaffold,
        manifest=manifest,
        conflicts=conflicts,
        written=written,
    )

    try:
        for src, layer_dir in _iter_layer_files(layers):
            rel_path, is_template = _output_rel_path(src, layer_dir)

            # work_dir == target in non-strict mode, so dest is the real file.
            if not strict and guard.preserved_or_parked(
                src, work_dir / rel_path, rel_path, is_template
            ):
                continue

            rendered = _emit_file(src, work_dir / rel_path, variables, is_template)
            if rendered is None:
                continue
            if is_template and strict:
                # Scan the template SOURCE, not the rendered output: literal
                # {{...}} inside a variable value (user data) is not a defect.
                placeholder_offenders += [
                    f"{rel_path}: {marker}"
                    for marker in _unrendered_markers(src.read_text(encoding="utf-8"), variables)
                ]
            # Later layers legitimately re-write the same path; report it once.
            if rel_path not in written:
                (staged if strict else created).append(rel_path)
                written.add(rel_path)

        if strict:
            _validate_no_placeholders(placeholder_offenders)
            created = _commit_staged(
                work_dir, target, staged, first=first_scaffold, conflicts=conflicts
            )
            shutil.rmtree(work_dir)

    except Exception:
        # On any error (validation or I/O), clean up temp directory in strict mode.
        if strict and work_dir.exists():
            shutil.rmtree(work_dir)
        raise

    # Per-surface config generation (ADR-017 / PI-366): emit hooks for the
    # selected GUI surfaces from the canonical surface table. Runs
    # against the committed target (after _commit_staged in strict mode).
    created += _emit_generated_files(
        target, variables, conflicts, first_scaffold=first_scaffold, detect_root=detect_root
    )

    return created


def _emit_generated_files(
    target: Path,
    variables: dict[str, str],
    conflicts: list[tuple[Path, Path]] | None,
    *,
    first_scaffold: bool = True,
    detect_root: Path | None = None,
) -> list[Path]:
    """Post-copy generated files.

    Derived from the canonical sources, never hand-edited, regenerated each
    scaffold/upgrade so they cannot drift.
    """
    from project_init import capabilities, surfaces

    agents = [a.strip() for a in variables.get("agents", "").split(",") if a.strip()]
    # Per-surface hooks for the selected GUI surfaces (ADR-017 / PI-366).
    created = surfaces.emit(target, agents=agents, conflicts=conflicts)
    # Surface-independent capabilities inventory (PI-374).
    created += capabilities.emit(
        target, variables, first_scaffold=first_scaffold, conflicts=conflicts
    )
    # Governance AIBOM (ADR-018, #412): detected CCR routes. The
    # user-owned ai-declarations.md (seeded by the overlay copy, preserved via
    # config.yaml globs) is never touched here.
    if variables.get("governance"):
        from project_init import governance

        created += governance.emit(
            target,
            variables,
            first_scaffold=first_scaffold,
            conflicts=conflicts,
            detect_root=detect_root,
        )

    _generate_claude_projection(
        target,
        first_scaffold=first_scaffold,
        conflicts=conflicts,
        plugin_mode=bool(variables.get("plugin_mode")),
    )
    return created


# Top-level `.agents/` entries Claude Code never reads, kept OUT of the `.claude/`
# projection (#627). State/descriptors (`memory/`, `vault/`, `docs/`,
# `governance/`, `config.yaml`) must live in exactly one place — duplicating them
# split-brains a memory write or an ADR against what Claude actually loads.
# Lifecycle machinery (`hooks/`, `scripts/`) is referenced by absolute
# `.agents/…` paths (settings.json points hooks at `.agents/hooks/`; scaffolded
# skills call `.agents/scripts/…`), so its copy is dead weight. Everything else —
# `settings.json`, `skills/`, `commands/`, `agents/`, `rules/`, and any future
# config dir Claude adds — is projected, so config is never silently omitted.
_PROJECTION_EXCLUDE = frozenset(
    {"memory", "vault", "docs", "governance", "config.yaml", "hooks", "scripts"}
)
# Runtime state that must never enter the projection, at any depth.
_PROJECTION_JUNK = frozenset({"__pycache__", "logs", ".local", ".cache"})

# Skills the two project-init plugins provide (ADR-010). In plugin mode Claude
# Code loads these from the enabled plugins, so projecting the on-disk
# `.agents/skills/` twins into `.claude/skills/` registered every one of them
# TWICE per session (~2.4k wasted tokens + doubled picker entries, #843). The
# on-disk copies stay — surfaces that cannot read Claude plugins (Codex,
# Antigravity, Amp, Junie) consume `.agents/skills/` directly via their
# overlays; only the Claude projection skips them. A contract test pins this
# list to the actual plugins/*/skills payloads.
PLUGIN_PROVIDED_SKILLS = frozenset(
    {
        "add-decision-record",
        "add-command",
        "add-hook",
        "audit",
        "checkpoint",
        "create-issue",
        "diagram",
        "github-workflow",
        "local-ci",
        "report-upstream-issue",
        "request-review",
        "review",
        "save-memory",
        "session-summary",
        "start-task",
        "status",
        "token-efficiency",
        "verify-test-strength",
    }
)


def _unique_backup_dir(claude_dir: Path) -> Path:
    """A non-colliding ``.claude.pre-project-init`` sibling to park adopted config."""
    base = claude_dir.with_name(".claude.pre-project-init")
    candidate = base
    n = 1
    while candidate.exists():
        candidate = base.with_name(f"{base.name}.{n}")
        n += 1
    return candidate


PROJECTION_MANIFEST = ".projection.json"
#: Paths inside `.claude/` that are ours regardless of any manifest — state we
#: write ourselves, which must never be mistaken for user content.
_PROJECTION_OWN_STATE = frozenset({PROJECTION_MANIFEST, ".upgrade-base.json"})


def _read_projection_manifest(claude_dir: Path) -> set[str] | None:
    """The relative paths the last projection wrote, or ``None`` if unrecorded.

    ``None`` and ``set()`` are different answers: no manifest means an older
    version built this tree and we must not guess, while an empty manifest means
    the last projection wrote nothing.
    """
    record = claude_dir / PROJECTION_MANIFEST
    try:
        data = json.loads(record.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    paths = data.get("paths") if isinstance(data, dict) else None
    if not isinstance(paths, list) or not all(isinstance(x, str) for x in paths):
        return None
    return set(paths)


def _write_projection_manifest(claude_dir: Path, projected: list[str]) -> None:
    """Record the paths THIS projection wrote — nothing else.

    An earlier version of this recorded everything present under `.claude/` after
    the copy, which quietly re-created the bug it was added to fix: a
    repo-authored file sitting beside the projection was listed as ours, so the
    NEXT run deleted it as ours. That deferred the data loss by one cycle instead
    of preventing it, and it was caught only because the cycle came round.
    Measured: `inject.d/10-deliverables-name-the-proof-tier.md` appeared in a
    15-entry manifest it had no business being in, and was gone one run later.

    So the list comes from the staged render — the files copytree actually
    produced — and never from the destination directory.
    """
    paths = sorted(x for x in projected if x not in _PROJECTION_OWN_STATE)
    (claude_dir / PROJECTION_MANIFEST).write_text(
        json.dumps({"paths": paths}, indent=2) + "\n", encoding="utf-8"
    )


def _clear_prior_projection(claude_dir: Path, agents_dir: Path) -> None:
    """Remove only what the previous projection wrote; keep everything else.

    A blanket ``rmtree`` here deleted repo-authored files that live alongside the
    projection (#951). The manifest makes the distinction exact. Without one, fall
    back to "has an `.agents/` counterpart today" — which still clears the
    plugin-mode twins (their counterpart exists, the projection skips them) while
    keeping anything unrecognised.
    """
    recorded = _read_projection_manifest(claude_dir)
    for path in sorted(claude_dir.rglob("*"), key=lambda p: len(p.parts), reverse=True):
        rel = path.relative_to(claude_dir).as_posix()
        if path.is_dir():
            with contextlib.suppress(OSError):
                path.rmdir()  # only succeeds once emptied, so survivors keep theirs
            continue
        if rel in _PROJECTION_OWN_STATE:
            continue
        ours = rel in recorded if recorded is not None else (agents_dir / rel).exists()
        if ours:
            with contextlib.suppress(OSError):
                path.unlink()


# RULE SCOPING IS AUTHORED FOR CURSOR AND TRANSLATED FOR CLAUDE CODE (#997).
#
# `.agents/rules/` is the single source (#641), written in the frontmatter Cursor
# reads: `globs:` says which files attach a rule, `alwaysApply:` overrides it.
# Claude Code reads neither. It scopes a rule only by `paths:`, and a rule with no
# `paths:` loads at session start and again after every compaction. So a verbatim
# copy put every rule in every Claude session, whatever the session touched.
# Measured with Claude Code 2.1.274: an `InstructionsLoaded` hook logged the
# projected `python.md` with `load_reason: session_start` in a scaffold with no
# Python source.
#
# The mapping follows Cursor's rule types. `alwaysApply: true` ignores globs, so
# the rule projects unscoped; globs without it become `paths:`; no globs projects
# unscoped, the only form Claude has for a rule that names no files. Cursor's
# keys are dropped from the projection so a rule carries one scoping, not two.
_FRONTMATTER_KEY = re.compile(r"([A-Za-z_][\w-]*)[ \t]*:(.*)")


def _strip_yaml_comment(value: str) -> str:
    """*value* stripped, without a trailing ``# comment`` outside quotes."""
    quote = ""
    i = 0
    while i < len(value):
        ch = value[i]
        if quote:
            if quote == '"' and ch == "\\":
                i += 1  # the escaped character cannot close the quote
            elif ch == quote:
                quote = ""
        elif ch in "\"'":
            quote = ch
        elif ch == "#" and (i == 0 or value[i - 1] in " \t"):
            return value[:i].strip()
        i += 1
    return value.strip()


def _split_items(value: str, *, quoted: bool) -> list[str] | None:
    """Split *value* on commas outside ``{a,b}`` groups, and outside quotes if *quoted*.

    ``None`` when a quote or a brace group is left open: a value that cannot be
    split with confidence is not guessed at.
    """
    items: list[str] = []
    start = depth = i = 0
    quote = ""
    while i < len(value):
        ch = value[i]
        if quote:
            if quote == '"' and ch == "\\":
                i += 1
            elif ch == quote:
                quote = ""
        elif quoted and ch in "\"'":
            quote = ch
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        elif ch == "," and depth == 0:
            items.append(value[start:i])
            start = i + 1
        i += 1
    if quote or depth:
        return None
    items.append(value[start:])
    return items


def _unquote(item: str) -> str | None:
    """The string a YAML scalar spells — double-quoted, single-quoted or plain."""
    item = item.strip()
    if item.startswith('"'):
        try:
            value = json.loads(item)
        except json.JSONDecodeError:
            return None
        return value if isinstance(value, str) else None
    if item.startswith("'"):
        if len(item) < 2 or not item.endswith("'"):
            return None
        return item[1:-1].replace("''", "'")
    return item


def _parse_globs(inline: str, continuation: list[str]) -> list[str] | None:
    """The patterns a ``globs:`` entry lists, or ``None`` when it cannot be read.

    Three spellings are read: a flow list (``["a", "b"]``, what the templates
    ship), a block list of ``- a`` lines, and the form Cursor documents, one
    comma-separated string (``"a, b"``). A comma inside a brace group
    (``*.{ts,tsx}``) never splits a pattern.
    """
    value = _strip_yaml_comment(inline)
    lines = [entry for entry in map(_strip_yaml_comment, continuation) if entry]
    items: list[str | None]
    if not value:
        if not all(entry.startswith("-") for entry in lines):
            return None
        items = [_unquote(entry[1:]) for entry in lines]
    else:
        # A flow list or a string may run on over several lines (`globs: [` and
        # one pattern per line). YAML folds those lines into one value, so fold
        # them here too. Reading the first line alone left a multi-line list
        # untranslated and cut a multi-line string short (PR #1001 review).
        value = " ".join([value, *lines])
        if value.startswith("["):
            raw = _split_items(value[1:-1], quoted=True) if value.endswith("]") else None
            if raw is None:
                return None
            items = [_unquote(r) for r in raw]
        else:
            whole = _unquote(value)
            raw = None if whole is None else _split_items(whole, quoted=False)
            if raw is None:
                return None
            items = [r.strip() for r in raw]
    if any(item is None for item in items):
        return None
    return [item for item in items if item]


#: One frontmatter entry: its key, the text after the colon, and every line it spans.
_FrontmatterEntry = tuple[str, str, list[str]]


def _frontmatter_entries(front: list[str]) -> list[_FrontmatterEntry]:
    """Group frontmatter lines by top-level key; indented lines join the key above."""
    entries: list[_FrontmatterEntry] = []
    for line in front:
        key = None if line[:1].isspace() else _FRONTMATTER_KEY.fullmatch(line.rstrip("\r\n"))
        if key:
            entries.append((key.group(1), key.group(2), [line]))
        elif entries:
            entries[-1][2].append(line)
        else:
            entries.append(("", "", [line]))
    return entries


def _paths_frontmatter(entries: list[_FrontmatterEntry], newline: str) -> list[str] | None:
    """The frontmatter lines Claude Code reads, or ``None`` if ``globs:`` is unreadable."""
    globs: list[str] | None = None
    always = False
    for name, inline, block in entries:
        if name == "globs":
            globs = _parse_globs(inline, block[1:])
        elif name == "alwaysApply":
            always = _strip_yaml_comment(inline) in {"true", "True", "TRUE"}
    if globs is None:
        return None
    kept: list[str] = []
    for name, _, block in entries:
        if name == "globs" and globs and not always:
            kept.append(f"paths:{newline}")
            kept.extend(f"  - {json.dumps(g, ensure_ascii=False)}{newline}" for g in globs)
            globs = []  # a repeated key must not emit a second list
        elif name not in ("globs", "alwaysApply"):
            kept.extend(block)
    return kept


def _claude_rule_text(text: str) -> str:
    """*text* with Cursor's rule scoping rewritten as Claude Code's ``paths:`` (#997).

    Returned unchanged when there is nothing to translate (no frontmatter, no
    ``globs:``, or a ``paths:`` already there) and when the ``globs:`` value cannot
    be read. A rule left as authored loads unscoped, which is what it did before;
    a guessed ``paths:`` could scope it to files that never match, which is worse.
    Every other frontmatter key and the whole body are kept byte for byte.
    """
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].rstrip("\r\n") != "---":
        return text
    close = next((i for i in range(1, len(lines)) if lines[i].rstrip("\r\n") == "---"), None)
    if close is None:
        return text
    entries = _frontmatter_entries(lines[1:close])
    names = {name for name, _, _ in entries}
    if "paths" in names or "globs" not in names:
        return text
    kept = _paths_frontmatter(entries, newline=lines[0][3:])
    if kept is None:
        return text
    # A frontmatter left with no keys is dropped rather than emitted empty.
    head = [lines[0], *kept, lines[close]] if kept else []
    return "".join(head + lines[close + 1 :])


def _scope_projected_rules(rules_dir: Path) -> None:
    """Rewrite every staged ``rules/**/*.md`` into the scoping Claude Code reads."""
    if not rules_dir.is_dir():
        return
    for rule in sorted(rules_dir.rglob("*.md")):
        if not rule.is_file():
            continue
        try:
            text = rule.read_bytes().decode("utf-8")
        except UnicodeDecodeError:
            continue  # not text this reader can scope; project it as authored
        scoped = _claude_rule_text(text)
        if scoped != text:
            rule.write_bytes(scoped.encode("utf-8"))


def _generate_claude_projection(
    target: Path,
    *,
    first_scaffold: bool = True,
    conflicts: list[tuple[Path, Path]] | None = None,
    plugin_mode: bool = False,
) -> None:
    """Project the Claude-read subset of `.agents/` into `.claude/` (PI-627).

    Claude Code reads its config (settings.json — including hook *wiring* — plus
    skills, commands, subagents) from `.claude/` only; it does NOT read a
    top-level `.agents/` natively (verified empirically against the CLI: a hook
    defined only in `.agents/settings.json` never fires; the same hook under
    `.claude/settings.json` does). The hook *scripts* stay canonical — the
    projected settings.json points hook commands at `.agents/hooks/…`, so
    `.claude/hooks/` is never needed (and is excluded below). Every other surface
    reads `.agents/` directly.

    Only the config surface Claude discovers is projected; project state,
    descriptors, and lifecycle machinery are excluded (see `_PROJECTION_EXCLUDE`)
    so the canonical `.agents/` tree stays the single home for memory, ADRs, and
    hooks/scripts — no split-brain, no dead-weight duplication (#627).

    The projection is DELETE-AWARE: the previous `.claude/` is removed first, then
    the subset is copied in fresh, so a file deleted from `.agents/`
    (``remove <concern>``, ``upgrade``) can never linger — the two cannot diverge.
    (The pre-PI-627 code used ``copytree(dirs_exist_ok=True)`` over the whole tree,
    which both duplicated state and never deleted.)

    Adoption safety (PI-179 spirit): the delete-aware rebuild only ever clears a
    projection *we* generated. On the **first** scaffold, a non-empty `.claude/`
    that already exists is the user's own hand-written Claude config (custom
    commands/skills/settings), not our projection — so it is parked as a
    ``.claude.pre-project-init`` sibling and reported via *conflicts* instead of
    being deleted.

    ON A LATER RUN THE DIRECTORY IS NOT PURELY OURS, and assuming it was cost
    real files (#951). `rmtree` on the whole tree deleted everything without an
    `.agents/` counterpart — repo-authored `.claude/inject.d/` rules, and a
    project-scoped skill that a tool had installed there (`graphify install
    --project`). Neither appears in any manifest, so nothing flagged the loss; it
    was found by reading `git status` afterwards and recognising the filenames.
    Measured three times on the same fleet — every re-render ate them again.

    So the projection now records WHAT IT WROTE, in ``.claude/.projection.json``,
    and on the next run deletes exactly those paths. Delete-awareness is
    preserved — a file removed from `.agents/` was in the previous manifest, so it
    is still cleaned — while anything we did not write is left alone. With no
    manifest yet (a tree projected by an older version), the fallback is
    conservative: clear only paths whose `.agents/` counterpart exists today, and
    keep the rest. That is the migration case, and erring toward keeping is the
    whole point.

    We COPY rather than symlink. A committed symlink is not portable: under git's
    default ``core.symlinks=false`` — the default on BOTH Windows (no symlink
    privilege without Developer Mode/admin) AND macOS (set false as a security
    measure) — a checked-out symlink is materialized as a plain text file holding
    the link target, so Claude Code sees `.claude` as a *file*, loads nothing, and
    says nothing. Only Linux restores it reliably. Plain files store as ordinary
    blobs (git mode 100644) and restore identically on every platform, so the
    projection never silently fails. Any stale symlink (or git-materialized
    symlink file) from an earlier version is detected and replaced here.

    One surface is translated rather than copied: `rules/`. Its source scopes each
    rule with Cursor's `globs:`, which Claude Code ignores, so the projected copy
    carries the same patterns as `paths:` (#997, see `_claude_rule_text`).
    """
    agents_dir = target / ".agents"
    claude_dir = target / ".claude"
    if not agents_dir.exists():
        return

    # Clear any prior projection before rebuilding. On the first scaffold, ANY
    # pre-existing `.claude/` — a non-empty directory, a custom symlink, or a
    # plain file — is user-authored Claude config being adopted, so it is parked
    # as a sibling and reported, never deleted. On a later run (or an empty dir)
    # it is our own generated projection: a real dir is rebuilt, and a stale
    # symlink / git-materialized symlink-file is removed with unlink().
    real_dir = claude_dir.is_dir() and not claude_dir.is_symlink()
    user_config = (
        claude_dir.is_symlink() or claude_dir.is_file() or (real_dir and any(claude_dir.iterdir()))
    )
    if first_scaffold and user_config:
        backup = _unique_backup_dir(claude_dir)
        claude_dir.rename(backup)  # rename moves a dir, symlink, or file alike
        if conflicts is not None:
            conflicts.append((claude_dir.relative_to(target), backup.relative_to(target)))
    elif claude_dir.is_symlink() or claude_dir.is_file():
        claude_dir.unlink()
    elif real_dir:
        _clear_prior_projection(claude_dir, agents_dir)

    agents_resolved = agents_dir.resolve()

    def _ignore(dirpath: str, names: list[str]) -> set[str]:
        skip = {n for n in names if n in _PROJECTION_JUNK or n.endswith(".pyc")}
        # State/machinery names are excluded only at the `.agents/` root, so a
        # nested dir that happens to share a name is unaffected.
        if Path(dirpath).resolve() == agents_resolved:
            skip |= {n for n in names if n in _PROJECTION_EXCLUDE}
            # A register kept beside the config (e.g. ship-protected.tsv) is repo data
            # Claude never reads; its copy was an undeclared register (yard#1162 #2).
            skip |= {n for n in names if n.endswith(".tsv")}
        # #843: in plugin mode the enabled plugins already provide these skills
        # to Claude — projecting the on-disk twins double-registers every one.
        if plugin_mode and Path(dirpath).resolve() == agents_resolved / "skills":
            skip |= {n for n in names if n in PLUGIN_PROVIDED_SKILLS}
        return skip

    # STAGED, so the set of projected paths is a fact rather than an inference.
    # Rendering straight into `.claude/` leaves no way to tell what we just wrote
    # from what was already beside it, and guessing is what broke this before.
    #
    # A FIXED STAGING NAME HAD TWO FAULTS, both raised in review of PR #953 and
    # both reproduced. The first cut used `<claude_dir>.projection-staging` and
    # cleared it with `rmtree(..., ignore_errors=True)`:
    #
    #   1. `rmtree` does not remove a FILE, so a plain file sitting at that path
    #      left it in place and `copytree` died on an unhandled FileExistsError,
    #      taking the whole upgrade with it (measured: rc=1, traceback).
    #   2. It deleted whatever directory already stood there, which is right for
    #      our own leftovers and wrong for anything else that picked the name.
    #
    # `mkdtemp` retires both rather than handling each: the name is unique, so
    # there is nothing to collide with and nothing pre-existing to delete. It is
    # created inside the project directory on purpose — a staging dir on another
    # filesystem would turn the second copytree into a cross-device copy.
    staging_parent = Path(tempfile.mkdtemp(prefix=".projection-staging-", dir=claude_dir.parent))
    staging = staging_parent / "render"
    try:
        shutil.copytree(agents_dir, staging, ignore=_ignore)
        # Rules are the one surface projected in a different dialect (#997): the
        # source keeps Cursor's `globs:`, the copy Claude reads gets `paths:`.
        _scope_projected_rules(staging / "rules")
        projected = [f.relative_to(staging).as_posix() for f in staging.rglob("*") if f.is_file()]
        shutil.copytree(staging, claude_dir, dirs_exist_ok=True)
    finally:
        shutil.rmtree(staging_parent, ignore_errors=True)
    _write_projection_manifest(claude_dir, projected)


def _emit_generated(
    dest: Path,
    content: str,
    *,
    first_scaffold: bool,
    conflicts: list[tuple[Path, Path]] | None,
    rel: Path,
) -> list[Path]:
    """Write an always-regenerated generated file, never-clobbering on first scaffold.

    Generated inventories (CAPABILITIES.md, the AIBOM) are project-init-owned and
    overwritten on every re-run/upgrade. But on the *first* scaffold — or any later
    run while an unmerged ``.new`` sibling from an earlier run is still pending — a
    pre-existing user file at that path must not be clobbered: write a ``.new``
    sibling and record the conflict, mirroring the template-file protection in
    :func:`scaffold` (PI-535). The pending-sibling check closes the run-2 data-loss
    path a plain ``first_scaffold`` guard would leave open (Codex review). Protection
    only engages when a *conflicts* list is passed (so the clean-staging render in
    ``upgrade`` keeps overwriting).
    """
    encoded = content.encode("utf-8")
    dest.parent.mkdir(parents=True, exist_ok=True)
    protect = first_scaffold or _has_pending_sibling(dest)
    if protect and conflicts is not None and dest.exists() and dest.read_bytes() != encoded:
        sibling = _new_sibling(dest, encoded)
        sibling.write_text(content, encoding="utf-8", newline="\n")
        rec = rel.parent / sibling.name
        conflicts.append((rel, rec))
        return [rec]
    dest.write_text(content, encoding="utf-8", newline="\n")
    return [rel]
