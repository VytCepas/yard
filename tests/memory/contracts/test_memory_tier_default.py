"""The memory choice on the command line: `auto` by default, `none` to decline it (ADR-033, ADR-035)."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

import pytest

from project_init.variables import _resolve_preset_memory

_BASE = ("--non-interactive", "--name", "t", "--description", "t", "--language", "python")


def _run(target: Path, *extra: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "project_init", str(target), *_BASE, *extra],
        capture_output=True,
        text=True,
        check=False,
    )


def test_default_scaffold_has_agent_memory(tmp_path: Path):
    assert _run(tmp_path, "--preset", "auto").returncode == 0
    assert (tmp_path / ".agents" / "memory" / "MEMORY.md").is_file()


def test_a_preset_naming_no_memory_stack_resolves_to_auto():
    assert _resolve_preset_memory({"name": "x", "vars": {}}, argparse.ArgumentParser()) == "auto"


@pytest.mark.parametrize("stack", ["obsidian", "obsidian-only", "obsidian-graphify-rag"])
def test_a_retired_stack_is_refused_and_writes_nothing(tmp_path: Path, stack: str):
    r = _run(tmp_path / "x", "--preset", "auto", "--memory", stack)
    assert r.returncode == 2
    assert "invalid choice" in r.stderr
    assert not (tmp_path / "x").exists()


@pytest.mark.parametrize("preset", ["obsidian-only", "obsidian-graphify", "governed"])
def test_a_retired_preset_is_refused_and_writes_nothing(tmp_path: Path, preset: str):
    r = _run(tmp_path / "x", "--preset", preset)
    assert r.returncode == 2
    assert preset in r.stderr
    assert not (tmp_path / "x").exists()
