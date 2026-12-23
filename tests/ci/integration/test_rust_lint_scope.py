"""PI-725: the scaffolded rust lint gate must see test code.

Contract tests assert the *text* of the justfile. That is the weak class this
repo keeps getting burned by (#732: every TS test asserted config text while the
toolchain crashed). So this module runs the real thing.

Measured against clippy 0.1.97, a `tests/*.rs` containing an outright type error:

    cargo clippy                 -- ...   -> exit 0   (never sees tests/)
    cargo clippy --all-targets   -- ...   -> exit 101

The commands under test are read from the rendered justfile template, so a
recipe that loses a flag fails here.

And `-D missing_docs` cannot be combined with `--all-targets`: it then demands a
crate-level `//!` in every integration test file, which would make a clean
project red. Hence the two-pass recipe.

Honest limitation: skips where cargo is absent — including this repo's CI, which
installs no rust toolchain. A skipped test is not a gate; see #733 for the same
problem with bun, and the PR for the captured local output.
"""

from __future__ import annotations

import re
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest

from project_init.scaffold import _render, templates_dir
from tests.helpers import make_variables


def _has_clippy() -> bool:
    """cargo alone is not enough — clippy is a separate rustup component, and it
    is commonly absent on distro-packaged toolchains (PR #734 review).
    """
    if shutil.which("cargo") is None:
        return False
    try:
        # Bounded: this runs during pytest COLLECTION via skipif, so a hung or
        # misconfigured toolchain would stall the whole run (PR #734 review).
        result = subprocess.run(
            ["cargo", "clippy", "--version"],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
    except (subprocess.TimeoutExpired, OSError):
        return False
    return result.returncode == 0


pytestmark = [
    pytest.mark.skipif(not _has_clippy(), reason="no cargo+clippy (CI ships none)"),
    pytest.mark.slow,
]

_CLEAN_LIB = "//! Probe.\n\n/// Adds two numbers.\n#[must_use]\npub fn add(a: i32, b: i32) -> i32 {\n    a + b\n}\n"
_CLEAN_TEST = "#[test]\nfn t() {\n    assert_eq!(probe::add(1, 2), 3);\n}\n"
# A type error, not a style nit: `&str` where `i32` is required.
_BROKEN_TEST = '#[test]\nfn t() {\n    let x: i32 = "not an integer";\n    assert_eq!(probe::add(1, 2), x);\n}\n'

_GATES = ["-D", "warnings", "-D", "clippy::pedantic", "-D", "clippy::cognitive_complexity"]
_DOCS = ["-D", "missing_docs"]

# What the scaffold ran before #725 — kept to prove the bug was real.
_OLD_RECIPE = ["cargo", "clippy", "--", *_GATES, *_DOCS]


def _recipe(justfile: str, name: str) -> list[list[str]]:
    """The cargo commands of one recipe, out of their `if [ -f Cargo.toml ]` guards."""
    block = re.search(rf"^{name}:\n((?:[ \t]+.*\n)+)", justfile, re.MULTILINE)
    assert block, f"no `{name}` recipe in the rendered rust justfile"
    commands = [shlex.split(c) for c in re.findall(r"then (cargo [^;]+);", block.group(1))]
    assert commands, f"the `{name}` recipe runs no cargo command"
    return commands


@pytest.fixture(scope="module")
def recipes() -> dict[str, list[list[str]]]:
    text = (templates_dir() / "base" / "justfile.tmpl").read_text(encoding="utf-8")
    variables = make_variables(language="rust", python="", node="", go="", rust="true")
    justfile = _render(text, variables)
    return {name: _recipe(justfile, name) for name in ("lint", "typecheck")}


def _clippy(recipes: dict[str, list[list[str]]]) -> list[list[str]]:
    return [c for c in recipes["lint"] if c[1] == "clippy"]


@pytest.fixture(scope="module")
def crate(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("crate")
    subprocess.run(["cargo", "init", "--name", "probe", "--lib", "-q"], cwd=root, check=True)
    (root / "src" / "lib.rs").write_text(_CLEAN_LIB, encoding="utf-8")
    (root / "tests").mkdir(exist_ok=True)
    return root


def _run(argv: list[str], crate: Path) -> int:
    return subprocess.run(argv, cwd=crate, capture_output=True, text=True, timeout=900).returncode


def test_old_recipe_never_saw_a_broken_test(crate: Path):
    """The bug: exit 0 on a test that does not even type-check."""
    (crate / "tests" / "probe.rs").write_text(_BROKEN_TEST, encoding="utf-8")
    assert _run(_OLD_RECIPE, crate) == 0, "expected the old recipe to miss it — has clippy changed?"


def test_lint_recipe_catches_a_broken_test(crate: Path, recipes: dict):
    (crate / "tests" / "probe.rs").write_text(_BROKEN_TEST, encoding="utf-8")
    assert any(_run(c, crate) != 0 for c in _clippy(recipes)), (
        "`just lint` passes a test file that does not type-check"
    )


def test_clean_crate_passes_the_lint_recipe(crate: Path, recipes: dict):
    """A clean project must not be born red."""
    (crate / "tests" / "probe.rs").write_text(_CLEAN_TEST, encoding="utf-8")
    for command in recipes["lint"]:
        assert _run(command, crate) == 0, shlex.join(command)


def test_missing_docs_with_all_targets_would_break_a_clean_crate(crate: Path, recipes: dict):
    """Why the recipe is two passes: `-D missing_docs` + `--all-targets` demands
    a crate-level `//!` in every tests/*.rs.
    """
    (crate / "tests" / "probe.rs").write_text(_CLEAN_TEST, encoding="utf-8")
    all_targets = [c for c in _clippy(recipes) if "--all-targets" in c]
    assert all_targets, "no clippy pass of `just lint` covers --all-targets"
    combined = [*all_targets[0], "-D", "missing_docs"]
    assert _run(combined, crate) != 0, "if this passes, the two-pass split is no longer needed"


def test_typecheck_recipe_catches_a_broken_test(crate: Path, recipes: dict):
    (crate / "tests" / "probe.rs").write_text(_BROKEN_TEST, encoding="utf-8")
    assert any(_run(c, crate) != 0 for c in recipes["typecheck"])
    (crate / "tests" / "probe.rs").write_text(_CLEAN_TEST, encoding="utf-8")
    for command in recipes["typecheck"]:
        assert _run(command, crate) == 0, shlex.join(command)
