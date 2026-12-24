"""PI-1183: a fresh project passes the ruff configuration it ships, over every Python file it ships.

`just lint` runs `ruff check .` and `ruff format --check .` first, so one finding in a shipped file
refuses every commit of a new project. Python is the only preset that ships a ruff configuration;
the others run no lint of the Python hooks. The ruff here is Yard's locked one: a fresh project
resolves the newest, so an old lock can miss a finding a new project meets.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from project_init.__main__ import main

_TEMPLATES = Path(__file__).resolve().parents[3] / "templates"
# Every optional concern that adds files, so that no shipped Python file stays outside the run.
_EVERYTHING = [
    "--language",
    "python",
    "--memory",
    "obsidian-graphify-rag",
    "--governance",
    "--multi-model",
    "--observability",
    "--agents",
    "codex,antigravity,amp,junie",
]


@pytest.fixture(scope="module")
def scaffolds(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    """One full Python scaffold per hook delivery: plugin, and the vendored fallback."""
    targets = {}
    for name, extra in (("plugin", []), ("no-plugin", ["--no-plugin"])):
        target = tmp_path_factory.mktemp("lint") / name
        argv = [str(target), "--non-interactive", "--preset", "governed"]
        argv += ["--name", "lint-clean", "--description", "lint clean", *_EVERYTHING, *extra]
        assert main(argv) == 0
        targets[name] = target
    return targets


@pytest.mark.parametrize("delivery", ["plugin", "no-plugin"])
@pytest.mark.parametrize("command", [["check"], ["format", "--check"]], ids=["check", "format"])
def test_the_shipped_ruff_configuration_passes(
    scaffolds: dict[str, Path], delivery: str, command: list[str]
):
    result = subprocess.run(
        [sys.executable, "-m", "ruff", *command, "--no-cache", "."],
        cwd=scaffolds[delivery],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_the_scaffolds_hold_every_shipped_python_file(scaffolds: dict[str, Path]):
    shipped = {
        p.name.removesuffix(".tmpl") for p in _TEMPLATES.rglob("*.py*") if p.suffix != ".pyc"
    }
    scaffolded = {p.name for target in scaffolds.values() for p in target.rglob("*.py")}
    assert shipped - scaffolded == set()
