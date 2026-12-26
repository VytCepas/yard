"""harbor#1427: a scaffolded repo's labels come from the vendored register.

Driven with a stubbed `gh` that keeps the repository's labels in a file, so this
asserts which labels exist after the script ran, not what its source says.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from project_init.scaffold import scaffold
from tests.helpers import make_variables, memory_preset

_GH_STUB = """#!/usr/bin/env bash
case "$*" in
  "label list"*)    cat "$LABELS" ;;
  "label create"*)  [ "$3" = "${REFUSED:-}" ] && exit 1; echo "$3" >> "$LABELS" ;;
  *defaultBranchRef*) echo "main" ;;
  *"repo view"*)    echo "o/r" ;;
  *) : ;;
esac
exit 0
"""


def _register_labels(root: Path) -> set[str]:
    """The `ok` label rows: the set the standard creates in every repo."""
    rows = (root / "vendor" / "naming" / "registry" / "label-axes.tsv").read_text()
    cells = [line.split("\t") for line in rows.splitlines() if not line.startswith("#")]
    return {c[0] for c in cells[1:] if c[2] != "-" and c[6] == "ok"}


def _run_setup(tmp_path: Path, refused: str = "") -> tuple[Path, Path, str]:
    """Scaffold a project, run its setup script, return it, its labels and the output."""
    target = tmp_path / "proj"
    scaffold(target, memory_preset("obsidian-only"), make_variables(), strict=True)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    gh = bin_dir / "gh"
    gh.write_text(_GH_STUB)
    gh.chmod(0o755)
    labels = tmp_path / "labels.txt"
    labels.write_text("Bug\n")  # GitHub label names ignore case
    run = subprocess.run(
        ["bash", str(target / ".agents" / "scripts" / "setup-github.sh")],
        capture_output=True,
        text=True,
        check=False,
        cwd=target,
        env={
            **os.environ,
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            "LABELS": str(labels),
            "REFUSED": refused,
        },
    )
    return target, labels, run.stdout + run.stderr


def test_setup_creates_exactly_the_missing_register_labels(tmp_path: Path):
    target, labels, out = _run_setup(tmp_path)

    expected = _register_labels(target)
    assert expected, "the scaffold carries no register rows"
    assert sorted(labels.read_text().splitlines()) == sorted(expected - {"bug"} | {"Bug"})
    assert "the register's set is present" in out


def test_a_refused_label_is_reported_and_the_set_is_not_called_present(tmp_path: Path):
    target, labels, out = _run_setup(tmp_path, refused="finding")

    assert "finding" in _register_labels(target)
    assert "finding" not in labels.read_text().splitlines()
    assert out.count("label 'finding' was not created") == 1
    assert "failed:" not in out, "a label is no protection layer"
    assert "the register's set is present" not in out
