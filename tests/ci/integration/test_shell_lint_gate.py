"""The scaffolded shell scripts must pass the `just lint` shell gate on a fresh
project.

`just lint` (and the CI `Lint` step) runs `shellcheck -S error -x` and
`shfmt -d -i 2` over every `.agents/**/*.sh` a scaffold emits. Those tools are
installed unconditionally in CI, so a single un-formatted emitted script turns a
brand-new project red on its first push — regardless of language or whether the
user has added a pyproject yet.

The failure that motivated this guard: `setup-environment-protection.sh` and
`what-is-deployed.sh` (emitted only for a service + deploy-target scaffold, a combo
no other lint test exercised) shipped un-`shfmt`-formatted. Contract tests that
merely assert the justfile *contains* the `shfmt` string never ran the tool on
the emitted output. This one does.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from project_init.scaffold import _render, load_preset, overlay_layers, scaffold
from tests.helpers import make_variables

_HOOKS = Path(__file__).resolve().parents[3] / "templates/base/dot_github/hooks"
_SHFMT = shutil.which("shfmt")
_SHELLCHECK = shutil.which("shellcheck")


def _require(tool: str | None, name: str) -> str:
    """Return the tool path, or fail in CI / skip locally when it is absent.

    A plain ``skipif`` would let this guard silently no-op wherever the tool
    isn't installed — including CI if its install step is ever dropped, turning
    a green check into one that tested nothing (the exact failure mode this
    module exists to prevent). Under ``CI`` a missing tool is a hard error so
    the gap is loud; locally it degrades to a skip so `just test` still runs.
    """
    if tool:
        return tool
    msg = f"{name} not on PATH"
    if os.environ.get("CI"):
        pytest.fail(f"{msg} — required in CI so the {name} scaffold-lint gate can't silently skip")
    pytest.skip(msg)


@pytest.mark.parametrize("lifecycle", ["true", ""])
@pytest.mark.parametrize("hook", ["commit-msg", "pre-commit", "pre-push.tmpl"])
def test_the_git_hooks_are_shfmt_clean(hook: str, lifecycle: str) -> None:
    """yard#1212: they have no .sh name, so the recipe's `shfmt -d -i 2` never saw them."""
    shfmt = _require(_SHFMT, "shfmt")
    text = (_HOOKS / hook).read_text(encoding="utf-8")
    if hook.endswith(".tmpl"):
        flags = {"lifecycle": lifecycle, "lifecycle_off": "" if lifecycle else "true"}
        text = _render(text, make_variables(**flags))
    done = subprocess.run([shfmt, "-d", "-i", "2"], input=text, capture_output=True, text=True)
    assert done.returncode == 0, done.stdout + done.stderr


def _service_deploy_lifecycle(target: Path) -> Path:
    """A service + deploy + lifecycle scaffold — the widest emitted-script set.

    deploy!=none adds setup-environment-protection.sh + what-is-deployed.sh; the lifecycle
    overlay adds the DAG guard/workflow scripts. Together they cover the scripts
    the narrower per-feature tests each miss.
    """
    preset = load_preset("obsidian-only")
    stack = preset.get("vars", {}).get("memory_stack", "obsidian-only")
    extra = overlay_layers([], no_plugin=False, memory_stack=stack, lifecycle=True)
    preset = {**preset, "layers": [*preset["layers"], *extra]}
    scaffold(
        target,
        preset,
        make_variables(
            language="python",
            python="true",
            node="",
            go="",
            lifecycle="true",
            delivery="service",
            delivery_service="true",
            deploy_target="cloud-run",
            deploy_enabled="true",
            deploy_container="true",
            deploy_cloud_run="true",
        ),
    )
    return target


def _claude_scripts(target: Path) -> list[Path]:
    return sorted((target / ".agents").rglob("*.sh"))


def test_emitted_claude_scripts_are_shfmt_clean(tmp_target: Path):
    shfmt = _require(_SHFMT, "shfmt")
    _service_deploy_lifecycle(tmp_target)
    scripts = _claude_scripts(tmp_target)
    # Guard against the scaffold silently emitting nothing and the test passing
    # vacuously — the deploy-gated scripts must be present to be checked.
    names = {p.name for p in scripts}
    assert {"setup-environment-protection.sh", "what-is-deployed.sh"} <= names, names

    dirty = []
    for p in scripts:
        result = subprocess.run([shfmt, "-d", "-i", "2", str(p)], capture_output=True, text=True)
        if result.stdout.strip() or result.returncode != 0:
            dirty.append(f"{p.relative_to(tmp_target)}:\n{result.stdout}{result.stderr}")
    assert not dirty, "emitted .agents scripts fail `shfmt -d -i 2`:\n" + "\n".join(dirty)


def test_emitted_claude_scripts_pass_shellcheck(tmp_target: Path):
    shellcheck = _require(_SHELLCHECK, "shellcheck")
    _service_deploy_lifecycle(tmp_target)
    scripts = _claude_scripts(tmp_target)
    assert scripts, "no .agents/**/*.sh emitted — test guards nothing"

    failures = []
    for p in scripts:
        result = subprocess.run(
            [shellcheck, "-S", "error", "-x", str(p)], capture_output=True, text=True
        )
        if result.returncode != 0:
            failures.append(f"{p.relative_to(tmp_target)}:\n{result.stdout}{result.stderr}")
    assert not failures, "emitted .agents scripts fail `shellcheck -S error -x`:\n" + "\n".join(
        failures
    )
