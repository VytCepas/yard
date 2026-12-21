"""I10: tier 0 is the default memory; an explicit higher tier is kept with a warning (ADR-033)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

_BASE = ("--non-interactive", "--name", "t", "--description", "t", "--language", "python")


def _run(target: Path, *extra: str) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k != "PROJECT_INIT_UNEVALUATED_MEMORY_TIERS"}
    return subprocess.run(
        [sys.executable, "-m", "project_init", str(target), *_BASE, *extra],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


def test_default_scaffold_is_tier_zero(tmp_path: Path):
    assert _run(tmp_path, "--preset", "auto").returncode == 0
    assert (tmp_path / ".agents" / "memory").is_dir()
    assert not (tmp_path / ".agents" / "vault").exists()


def test_a_preset_naming_no_memory_stack_resolves_to_tier_zero():
    import argparse

    from project_init.variables import _resolve_preset_memory

    assert _resolve_preset_memory({"name": "x", "vars": {}}, argparse.ArgumentParser()) == "auto"


@pytest.mark.parametrize(
    "extra",
    [
        ("--preset", "obsidian-only"),
        ("--preset", "obsidian-graphify"),
        ("--preset", "auto", "--memory", "obsidian-graphify-rag"),
        ("--preset", "auto", "--memory", "obsidian"),
    ],
)
def test_an_explicit_higher_tier_is_kept_with_a_warning(tmp_path: Path, extra):
    r = _run(tmp_path / "x", *extra)
    assert r.returncode == 0, r.stderr
    assert "unevaluated memory tier" in r.stderr
    assert (tmp_path / "x" / ".agents" / "vault").is_dir()


def test_the_flag_silences_the_warning(tmp_path: Path):
    r = _run(tmp_path, "--preset", "obsidian-only", "--unevaluated-memory-tiers")
    assert r.returncode == 0, r.stderr
    assert "unevaluated memory tier" not in r.stderr
    assert (tmp_path / ".agents" / "vault").is_dir()


def test_none_and_auto_need_no_flag(tmp_path: Path):
    assert _run(tmp_path / "a", "--preset", "core").returncode == 0
    assert _run(tmp_path / "b", "--preset", "auto", "--memory", "none").returncode == 0
