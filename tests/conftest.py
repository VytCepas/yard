from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

import pytest

# BOX-1 hermeticity (harbor contracts/host-profile.md): a developer's real
# ~/.claude/box-profile.toml must never leak into the suite — point the loader
# at a guaranteed-absent path unless a test overrides it (subprocess runs
# inherit this env too).
os.environ.setdefault("PROJECT_INIT_BOX_PROFILE", "/nonexistent/box-profile.toml")

# Same for harbor's naming lint (harbor#967): a checkout of harbor beside the
# developer's repos must not decide whether a test name is accepted. Set but
# empty means "do not look"; a test that wants a verdict points it at a stub.
os.environ["PROJECT_INIT_LINT_NAME"] = ""

# Most scaffold tests pick an obsidian/graphify preset to test that overlay; the
# opt-in for unevaluated memory tiers (ADR-033) is on suite-wide, and
# tests/memory/contracts/test_memory_tier_default.py clears it to test the gate.
os.environ["PROJECT_INIT_UNEVALUATED_MEMORY_TIERS"] = "1"

_PATH_MARKERS = {
    "unit": "unit",
    "contracts": "contract",
    "integration": "integration",
    "smoke": "smoke",
}


@pytest.fixture(scope="session", autouse=True)
def _frozen_templates(tmp_path_factory: pytest.TempPathFactory):
    """Snapshot ``templates/`` once per session so tests read an immutable tree.

    #668: scaffold/upgrade read templates from the live repo checkout. The
    suite usually runs inside an active Claude Code session, and anything that
    writes the tree mid-run (an agent edit, a hook, `just sync-agents`) makes
    a scaffold and its upgrade re-render disagree — a one-off spurious drift
    failure in whichever upgrade round-trip or byte-identity test happened to
    straddle the write. Reproduced deliberately: toggling one template file
    while the suite runs fails exactly that test class.

    ``from project_init.scaffold import _TEMPLATES_DIR`` aliases (capabilities,
    some test modules) bind the object at import time, so patching scaffold
    alone would leave them on the live tree — sweep every loaded module whose
    ``_TEMPLATES_DIR`` is the same object (collection has imported all test
    modules by the time a session fixture runs; modules imported later
    from-import the already-patched global). Tests that monkeypatch
    ``scaffold._TEMPLATES_DIR`` themselves are unaffected (monkeypatch
    restores to the snapshot).
    """
    import project_init.scaffold as scaffold

    snap = tmp_path_factory.mktemp("frozen") / "templates"
    shutil.copytree(
        scaffold._TEMPLATES_DIR,
        snap,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    original = scaffold._TEMPLATES_DIR
    patched = [
        mod
        for mod in list(sys.modules.values())
        if mod is not None and getattr(mod, "_TEMPLATES_DIR", None) is original
    ]
    for mod in patched:
        mod._TEMPLATES_DIR = snap
    yield
    for mod in patched:
        mod._TEMPLATES_DIR = original


@pytest.fixture
def tmp_target(tmp_path: Path) -> Path:
    return tmp_path / "project"


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Apply suite-category markers based on the tests/<family>/<category>/ layout."""
    tests_root = Path(__file__).parent
    for item in items:
        try:
            rel_path = item.path.relative_to(tests_root)
        except ValueError:
            continue

        marker_name = _PATH_MARKERS.get(rel_path.parts[1] if len(rel_path.parts) > 2 else "")
        if marker_name:
            item.add_marker(getattr(pytest.mark, marker_name))
