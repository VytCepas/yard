"""N10: Harbor owns the schema of the shared contract registers, Yard owns its rows.

`tools/check_contract_schema.py` holds Yard's copies to the vendored `schemas.tsv`
row; each case breaks one thing in a copy of the tree and expects it red.
"""

from __future__ import annotations

import importlib.util
import shutil
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
_spec = importlib.util.spec_from_file_location(
    "check_contract_schema", REPO / "tools" / "check_contract_schema.py"
)
assert _spec and _spec.loader
checker = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(checker)


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    for rel in [*checker.FILES, checker.VENDORED]:
        dest = tmp_path / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REPO / rel, dest)
    return tmp_path


def _edit(tree: Path, rel: str, old: str, new: str) -> None:
    p = tree / rel
    text = p.read_text()
    assert old in text, f"{old!r} not in {rel}"
    p.write_text(text.replace(old, new, 1))


def test_this_repos_registers_match_the_vendored_schema():
    assert checker.check(REPO) == []


def test_a_renamed_header_column_is_red(tree: Path):
    _edit(tree, "contracts/doc-folders.tsv", "folder\tkind\tnote", "folder\ttype\tnote")
    assert any("header row" in e for e in checker.check(tree))


def test_a_row_with_too_many_columns_is_red(tree: Path):
    _edit(tree, "contracts/decision-reach.tsv", "context-rules/\t", "context-rules/\tx\ty\t")
    assert any("columns" in e for e in checker.check(tree))


def test_a_row_with_too_few_columns_is_red(tree: Path):
    _edit(tree, "contracts/doc-folders.tsv", "docs/guides/\thow-to\ttask guides", "docs/guides/")
    assert any("columns" in e for e in checker.check(tree))


def test_a_header_row_where_the_schema_declares_none_is_red(tree: Path):
    p = tree / "contracts/decision-reach.tsv"
    p.write_text(p.read_text() + "path\twhy\n")
    assert any("declares none" in e for e in checker.check(tree))


def test_a_missing_ownership_line_is_red(tree: Path):
    p = tree / "contracts/fresh-checks.tsv"
    p.write_text("\n".join(ln for ln in p.read_text().splitlines() if "schema:" not in ln))
    assert any("owns the columns" in e for e in checker.check(tree))


def test_a_register_the_vendored_schema_dropped_is_red(tree: Path):
    p = tree / checker.VENDORED
    p.write_text(
        "\n".join(
            ln
            for ln in p.read_text().splitlines()
            if not ln.startswith("contracts/doc-folders.tsv")
        )
    )
    assert any("no row" in e for e in checker.check(tree))
