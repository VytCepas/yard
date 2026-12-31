from __future__ import annotations

import shutil
from pathlib import Path


def find_uv() -> str | None:
    """Locate the `uv` binary. `uv run pytest` strips uv from PATH, so check
    common install locations as a fallback."""
    found = shutil.which("uv")
    if found:
        return found
    for candidate in [
        Path.home() / ".local" / "bin" / "uv",
        Path("/usr/local/bin/uv"),
    ]:
        if candidate.exists():
            return str(candidate)
    return None


def has_uv_and_can_build() -> bool:
    """True if `uv build` is plausibly available - gates the wheel smoke test."""
    return find_uv() is not None


def make_variables(**overrides: str) -> dict[str, str]:
    defaults = {
        "project_name": "my-project",
        "project_slug": "my-project",
        "package_name": "my_project",
        "project_description": "A test project",
        "created_date": "2026-01-01",
        "project_init_version": "0.1.0",
        "project_init_digest": "0123456789ab",
        "project_init_contract_version": "2",
        "project_init_url": "https://github.com/example/project-init",
        "project_init_repo": "example/project-init",
        "project_init_repo_url": "https://github.com/example/project-init.git",
        "project_init_host": "github.com",
        "project_init_github": "true",
        "project_init_enterprise": "",
        "project_init_plugin_version": "0.1.0",
        "project_init_version_prev": "",
        "python_floor": "3.11",
        "python_image_tag": "3.11",
        "python_version_pin": "",
        "review_cycles": "2",
        "language": "python",
        "delivery": "prototype",
        "delivery_library": "",
        "delivery_service": "",
        "not_delivery_service": "true",
        # Deploy identity (PI-899): the derivation defaults (slug/static).
        "deploy_app": "my-project",
        "deploy_region": "us-central1",
        "deploy_health_url": "",
        "deploy_target": "none",
        "deploy_enabled": "",
        "deploy_container": "",
        "deploy_registry": "",
        "deploy_cloud_run": "",
        "deploy_fly": "",
        "deploy_k8s": "",
        "iac": "none",
        "iac_enabled": "",
        "cloud_oidc": "",
        "want_devcontainer": "",
        "memory_stack": "obsidian-only",
        "lifecycle_tier": "github",
        "lifecycle": "true",
        "lifecycle_off": "",
        "want_docs": "true",
        "renovate": "true",
        "coauthor": "true",
        "coauthor_off": "",
        "installed_mcps": "none",
        "installed_mcps_yaml": "[]",
        "lint_command": "uv run ruff check .",
        "format_command": "uv run ruff format .",
        "test_command": "uv run pytest",
        "run_command": "uv run python -m my-project",
        "python": "true",
        "node": "",
        "go": "",
        "rust": "",
        "justfile": "true",
        "devcontainer": "",
        "mise": "",
        "vscode": "",
        "vscode_off": "true",
        "agents": "claude",
        "codex": "",
        "antigravity": "",
        "cursor": "",
        "amp": "",
        "junie": "",
        "ollama": "",
        "multi_agent": "",
        "other_agents": "",
        "multi_model": "",
        "governance": "",
        "observability": "",
        # Matches the CLI default: plugin-first (PI-165). Tests exercising
        # the copied payload use fallback_variables()/fallback_preset().
        "plugin_mode": "true",
        "no_plugin": "",
        "no_egress": "",
        "egress_ok": "true",
        "profile": "individual",
        "enforcement": "hard",
        "ci_runner": "self-hosted",
        "ci_runner_label": "self-hosted",
        "is_enforcement_lowered": "",
        "base_branch": "main",
        "graphify": "",
        "obsidian": "true",
        "rag": "",
        "project_owner": "",
        "license": "none",
        "license_holder": "my-project",
        "license_mit": "",
        "license_apache": "",
        "license_proprietary": "",
        "created_year": "2026",
    }
    defaults.update(overrides)
    # Mirror _build_variables: a service delivery (or an explicit devcontainer)
    # auto-enables the devcontainer (#319). Derived unless overridden explicitly.
    if "want_devcontainer" not in overrides:
        defaults["want_devcontainer"] = (
            "true"
            if (defaults.get("devcontainer") or defaults.get("delivery") == "service")
            else ""
        )
    # Mirror the memory variable contract (#466): obsidian/graphify/memory are
    # derived from memory_stack unless a test overrides them explicitly.
    stack = defaults["memory_stack"]
    if "obsidian" not in overrides:
        defaults["obsidian"] = "true" if stack in ("obsidian-only", "obsidian-graphify") else ""
    if "graphify" not in overrides:
        defaults["graphify"] = "true" if stack == "obsidian-graphify" else ""
    if "memory" not in overrides:
        defaults["memory"] = "" if stack == "none" else "true"
    if "memory_tier" not in overrides:
        from project_init.scaffold import memory_tier

        defaults["memory_tier"] = memory_tier(stack)
    # Mirror _build_variables (PI-954): the container base tag is the floor
    # unless the project pins an exact patch, so a test that moves the floor
    # moves the tag with it unless it says otherwise.
    if "python_image_tag" not in overrides:
        defaults["python_image_tag"] = defaults["python_floor"]
    # Mirror the lifecycle variable contract (#476): the `lifecycle` gate
    # derives from lifecycle_tier unless a test overrides it explicitly.
    if "lifecycle" not in overrides:
        defaults["lifecycle"] = "" if defaults["lifecycle_tier"] == "none" else "true"
    if "lifecycle_off" not in overrides:
        defaults["lifecycle_off"] = "true" if defaults["lifecycle_tier"] == "none" else ""
    return defaults


def fallback_variables(**overrides: str) -> dict[str, str]:
    """Variables for a --no-plugin scaffold (copied hooks/skills + wiring)."""
    return make_variables(plugin_mode="", no_plugin="true", **overrides)


def memory_preset(name: str = "obsidian-only") -> dict:
    """Preset with its memory overlays (obsidian/graphify) derived, as a
    plugin-mode scaffold does (#466).

    The memory backend is no longer hard-coded in preset `layers`; it is derived
    from `memory_stack` via overlay_layers() at the scaffold call site. Tests
    that scaffold a preset directly must mirror that, or the vault/memory content
    (now in the obsidian overlay) is missing.
    """
    from project_init.scaffold import load_preset, overlay_layers

    preset = load_preset(name)
    stack = preset.get("vars", {}).get("memory_stack", "obsidian-only")
    # Default to a full (lifecycle-ON) scaffold (#476) so tests using this
    # helper still find the lifecycle scripts/hooks/workflows, which now live in
    # the lifecycle overlay rather than base.
    extra = overlay_layers([], no_plugin=False, memory_stack=stack, lifecycle=True)
    return {**preset, "layers": [*preset["layers"], *extra]}


def fallback_preset(name: str = "obsidian-only") -> dict:
    """Preset dict with memory + fallback layers appended, as --no-plugin does.

    Mirrors the scaffold call site: memory overlays (obsidian/graphify) are
    derived from the preset's memory_stack via overlay_layers(), not listed in
    the preset's `layers` (#466).
    """
    from project_init.scaffold import load_preset, overlay_layers

    preset = load_preset(name)
    stack = preset.get("vars", {}).get("memory_stack", "obsidian-only")
    # Full (lifecycle-ON) --no-plugin scaffold (#476): include the lifecycle +
    # lifecycle-fallback overlays so the copied lifecycle hooks/skills are present.
    extra = overlay_layers([], no_plugin=True, memory_stack=stack, lifecycle=True)
    return {**preset, "layers": [*preset["layers"], *extra]}


def scaffold_recorded(target: Path, preset_name: str, variables: dict[str, str]) -> list[Path]:
    """Scaffold *target* and record what was delivered, as the CLI does; the shipped drift gate needs it (#1185)."""
    from project_init.scaffold import load_preset, scaffold
    from project_init.upgrade import write_scaffold_record

    preset = load_preset(preset_name)
    created = scaffold(target, preset, variables)
    write_scaffold_record(target, preset["name"], variables, created)
    return created


# Scaffolded paths that are POSIX `sh` by decision, not bash: the naming gate and the
# standard's vendored package (byte-identical to its source, pinned by MANIFEST.tsv). They
# must run under a bare /bin/sh with BSD userland, so they are held to an `env sh` shebang
# and `sh -n` instead of the bash denylist, and the vendored files are exempt from the
# prose scans (they name their own origin and owner, and editing them breaks the pin).
POSIX_SH_SCAFFOLD_PREFIXES = ("gates/", "vendor/naming/")
VENDORED_VERBATIM_PREFIX = "vendor/naming/"


def is_posix_sh_scaffold_path(rel: str) -> bool:
    """True for a scaffolded path (``gates/x.sh``) that is POSIX sh by decision."""
    return rel.startswith(POSIX_SH_SCAFFOLD_PREFIXES)


def naming_gate_paths() -> set[str]:
    """Every scaffolded path the naming and doc gates add (gates, the vendored package, contracts/)."""
    base = Path(__file__).resolve().parents[1] / "templates" / "base"
    return {
        p.relative_to(base).as_posix()
        for d in ("gates", "vendor/naming", "contracts")
        for p in (base / d).rglob("*")
        if p.is_file() and "__pycache__" not in p.parts
    }
