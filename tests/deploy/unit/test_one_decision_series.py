"""yard#1168, item 15: a scaffold keeps its decision records in one place, `docs/decisions/`.

The guides named `.agents/docs/decisions/` while the scaffold started its series in
`docs/decisions/`. These cover the text, the shipped records and the upgrade of a repo that
has files in the old place, without a full scaffold.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from project_init import naming_gate
from project_init.renames import renamed
from project_init.scaffold import _presence_flags, _render
from project_init.upgrade import _migrate_renamed_paths, _rekey_renamed
from tests.helpers import make_variables

_REPO = Path(__file__).resolve().parents[3]
_TEMPLATES = _REPO / "templates"
_OLD = ".agents/docs/decisions"
_NEW = "docs/decisions"


def test_nothing_a_scaffold_ships_names_the_old_place() -> None:
    hits = [
        path.relative_to(_REPO).as_posix()
        for root in (_TEMPLATES, _REPO / "plugins")
        for path in sorted(root.rglob("*"))
        if path.is_file() and _OLD in path.read_text(encoding="utf-8", errors="replace")
    ]
    assert not hits, hits
    assert not list(_TEMPLATES.glob("*/dot_agents/docs/decisions/*"))


def _ship(root: Path) -> list[Path]:
    """Render every decision file the templates ship into *root*, the way a scaffold names them."""
    variables = make_variables(want_docs="true", obsidian="true", project_owner="@octocat")
    variables |= _presence_flags(root, variables)
    out = []
    for src in sorted(_TEMPLATES.glob("*/docs/decisions/*")):
        dest = root / _NEW / src.name.removesuffix(".tmpl")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(_render(src.read_text(encoding="utf-8"), variables), encoding="utf-8")
        out.append(dest)
    return out


def test_every_shipped_record_passes_the_doc_gate(tmp_path: Path) -> None:
    shipped = {p.name for p in _ship(tmp_path)}
    assert shipped == {
        "0001-record-decisions.md",
        "mcp-choices.md",
        "memory-stack.md",
        "template.md",
    }
    judge = _TEMPLATES / "base/vendor/naming"
    done = subprocess.run(
        ["sh", str(judge / "doc-shape.sh"), "--docs", "--strict", "--root", str(tmp_path)]
        + ["--registry", str(judge / "registry")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stdout + done.stderr


def test_the_shipped_records_carry_no_second_numbering(tmp_path: Path) -> None:
    """`0001-*` is D-1; a shipped `ADR-001` title beside it is a second series."""
    for path in _ship(tmp_path):
        titles = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln[:2] == "# "]
        assert titles and "ADR-" not in titles[0], path.name


@pytest.mark.parametrize("old", [_OLD, ".agents/docs/adr"])
def test_an_upgrade_moves_a_repos_own_records_and_loses_none(tmp_path: Path, old: str) -> None:
    (tmp_path / old).mkdir(parents=True)
    (tmp_path / _NEW).mkdir(parents=True)
    (tmp_path / old / "our-queue.md").write_text("# ADR-009: our queue\n")
    (tmp_path / old / "both.md").write_text("old place\n")
    (tmp_path / _NEW / "both.md").write_text("new place\n")
    _migrate_renamed_paths(tmp_path)
    assert not (tmp_path / old).exists()
    assert (tmp_path / _NEW / "our-queue.md").read_text() == "# ADR-009: our queue\n"
    assert (tmp_path / _NEW / "both.md").read_text() == "new place\n"
    parked = [p for p in (tmp_path / _NEW).iterdir() if ".new" in p.name]
    assert [p.read_text() for p in parked] == ["old place\n"]


def test_a_shipped_record_is_the_same_managed_file_at_its_new_path() -> None:
    assert renamed(".agents/docs/adr/adr-template.md") == f"{_NEW}/template.md"
    recorded = {f"{_OLD}/template.md": "a", ".agents/docs/adr/adr-002-mcp-choices.md": "b"}
    assert _rekey_renamed(recorded) == {f"{_NEW}/template.md": "a", f"{_NEW}/mcp-choices.md": "b"}


@pytest.mark.parametrize("old", [_OLD, ".agents/docs/adr"])
def test_a_repos_own_number_one_in_the_old_place_keeps_its_number(tmp_path: Path, old: str) -> None:
    """The render runs before the move, so the seed record must see the old place too."""
    (tmp_path / old).mkdir(parents=True)
    (tmp_path / old / "0001-our-database.md").write_text("x\n")
    assert _presence_flags(tmp_path, make_variables())["first_decision_free"] == ""


def test_the_doc_gate_stays_green_for_records_the_upgrade_moved(tmp_path: Path) -> None:
    """The gate judges `docs/` only, so a moved record is judged for the first time."""
    for rel in ("gates/doc-check.sh", "gates/doc.baseline"):
        (tmp_path / rel).parent.mkdir(exist_ok=True)
        (tmp_path / rel).write_bytes((_TEMPLATES / "base" / rel).read_bytes())
    (tmp_path / "vendor").mkdir()
    (tmp_path / "vendor/naming").symlink_to(_TEMPLATES / "base/vendor/naming")
    (tmp_path / "docs/how-to").mkdir(parents=True)
    (tmp_path / "docs/how-to/bare.md").write_text("# Bare\n")
    (tmp_path / _OLD).mkdir(parents=True)
    (tmp_path / _OLD / "our-queue.md").write_text("# ADR-009: our queue\n")
    renames = _migrate_renamed_paths(tmp_path)
    script, baseline = Path("gates/doc-check.sh"), Path("gates/doc.baseline")
    ok, message = naming_gate.carry_renames(tmp_path, renames, script, baseline)
    assert ok, message
    rows = [ln for ln in (tmp_path / baseline).read_text().splitlines() if ln[:1] != "#"]
    assert rows == [f"doc.frontmatter-fields\t{_NEW}/our-queue.md"], (
        "only the moved file is carried"
    )
