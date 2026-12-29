"""yard#1168, item 15: a scaffold keeps its decision records in one place, `docs/decisions/`.

The guides named `.agents/docs/decisions/` while the scaffold started its series in
`docs/decisions/`. These cover the text, the shipped records and the upgrade of a repo that
has files in the old place, without a full scaffold.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from project_init.renames import renamed
from project_init.scaffold import _presence_flags, _render
from project_init.upgrade import _carry_baselines, _migrate_renamed_paths, _rekey_renamed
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


@pytest.mark.parametrize("old", [_OLD, ".agents/docs/adr", ".claude/docs/adr"])
def test_a_repos_own_number_one_in_the_old_place_keeps_its_number(tmp_path: Path, old: str) -> None:
    """The render runs before the move, so the seed record must see the old place too."""
    (tmp_path / old).mkdir(parents=True)
    (tmp_path / old / "0001-our-database.md").write_text("x\n")
    assert _presence_flags(tmp_path, make_variables())["first_decision_free"] == ""


def _gated(root: Path) -> None:
    """Give *root* both shipped ratchet gates, with empty baselines, in a git repository."""
    for gate in ("doc", "naming"):
        for rel in (f"gates/{gate}-check.sh", f"gates/{gate}.baseline"):
            (root / rel).parent.mkdir(exist_ok=True)
            (root / rel).write_bytes((_TEMPLATES / "base" / rel).read_bytes())
    matcher = "gates/baseline-match.sh"
    (root / matcher).write_bytes((_TEMPLATES / "base" / matcher).read_bytes())
    (root / "vendor").mkdir()
    (root / "vendor/naming").symlink_to(_TEMPLATES / "base/vendor/naming")
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)


def _rows(root: Path, gate: str) -> list[str]:
    lines = (root / f"gates/{gate}.baseline").read_text(encoding="utf-8").splitlines()
    return [ln for ln in lines if f"{_NEW}/" in ln]


def _both(root: Path) -> tuple[Path, Path]:
    for home in (_OLD, _NEW):
        (root / home).mkdir(parents=True)
    return root / _OLD, root / _NEW


def test_both_gates_carry_the_moved_records_and_nothing_else(tmp_path: Path) -> None:
    """The doc gate judges `docs/` only, so a moved record is judged there for the first time.

    A file that was already in `docs/decisions/` keeps its finding: hiding it is not the upgrade's call.
    """
    old, new = _both(tmp_path)
    _gated(tmp_path)
    (old / "Our_Queue.md").write_text("# ADR-009: our queue\n")
    (new / "Bad_Name.md").write_text("# Bad\n")
    _carry_baselines(tmp_path, _migrate_renamed_paths(tmp_path))
    assert _rows(tmp_path, "doc") == [f"doc.frontmatter-fields\t{_NEW}/Our_Queue.md"]
    names = _rows(tmp_path, "naming")
    assert names and all(row.endswith(f"\t{_NEW}/Our_Queue.md") for row in names), names


def test_a_parked_clash_is_named_and_not_baselined(tmp_path: Path, capsys) -> None:
    old, new = _both(tmp_path)
    _gated(tmp_path)
    (old / "both.md").write_text("old place\n")
    (new / "both.md").write_text("new place\n")
    moves = _migrate_renamed_paths(tmp_path)
    out = capsys.readouterr().out
    assert f"{_OLD}/both.md" in out and f"{_NEW}/both.md.new" in out and "delete" in out
    _carry_baselines(tmp_path, moves)
    assert not [r for gate in ("doc", "naming") for r in _rows(tmp_path, gate) if ".new" in r]


def test_a_link_to_the_record_itself_never_replaces_it(tmp_path: Path) -> None:
    old, new = _both(tmp_path)
    (new / "0002-real.md").write_text("real\n")
    (old / "0002-real.md").symlink_to("../../../docs/decisions/0002-real.md")
    _migrate_renamed_paths(tmp_path)
    assert not (new / "0002-real.md").is_symlink()
    assert (new / "0002-real.md").read_text() == "real\n"
    assert not os.path.lexists(old), "the redundant link and its empty directory go"


def test_a_link_at_the_new_place_to_the_old_file_gives_way_to_the_file(tmp_path: Path) -> None:
    old, new = _both(tmp_path)
    (old / "0002-real.md").write_text("real\n")
    (new / "0002-real.md").symlink_to("../../.agents/docs/decisions/0002-real.md")
    _migrate_renamed_paths(tmp_path)
    assert not (new / "0002-real.md").is_symlink()
    assert (new / "0002-real.md").read_text() == "real\n"
    assert [p.name for p in new.iterdir()] == ["0002-real.md"]


@pytest.mark.parametrize("real", [_OLD, _NEW])
def test_one_place_that_links_to_the_other_ends_as_one_real_place(
    tmp_path: Path, real: str
) -> None:
    link = _NEW if real == _OLD else _OLD
    (tmp_path / real).mkdir(parents=True)
    (tmp_path / link).parent.mkdir(parents=True)
    (tmp_path / link).symlink_to(tmp_path / real, target_is_directory=True)
    (tmp_path / real / "our-queue.md").write_text("ours\n")
    _migrate_renamed_paths(tmp_path)
    assert not (tmp_path / _NEW).is_symlink()
    assert (tmp_path / _NEW / "our-queue.md").read_text() == "ours\n"
    assert not os.path.lexists(tmp_path / _OLD)


def test_a_subdirectory_linked_back_to_the_old_one_loses_nothing(tmp_path: Path, capsys) -> None:
    """Both names are one directory entry, so removing "the other" would remove the file."""
    old, new = _both(tmp_path)
    (old / "sub").mkdir()
    (old / "sub/a.md").write_text("only copy\n")
    (new / "sub").symlink_to(old / "sub", target_is_directory=True)
    for _run in range(2):  # what stays is met again by the next upgrade
        _migrate_renamed_paths(tmp_path)
        assert (new / "sub/a.md").read_text() == "only copy\n"
        assert f"left in place: {_OLD}/sub/a.md" in capsys.readouterr().out


def test_a_hard_link_to_the_record_is_dropped_once(tmp_path: Path) -> None:
    old, new = _both(tmp_path)
    (new / "a.md").write_text("one\n")
    os.link(new / "a.md", old / "a.md")
    _migrate_renamed_paths(tmp_path)
    assert [(p.name, p.read_text()) for p in new.iterdir()] == [("a.md", "one\n")]
    assert not old.exists()


def test_a_move_overwrites_neither_a_dangling_link_nor_a_parked_name(tmp_path: Path) -> None:
    old, new = _both(tmp_path)
    (old / "a.md").write_text("old\n")
    (new / "a.md").symlink_to("nowhere.md")
    (new / "a.md.new").symlink_to("elsewhere.md")
    _migrate_renamed_paths(tmp_path)
    assert os.readlink(new / "a.md") == "nowhere.md"
    assert os.readlink(new / "a.md.new") == "elsewhere.md"
    assert (new / "a.md.new.1").read_text() == "old\n"


def test_a_symlink_moves_with_its_target_intact_or_stays_and_is_named(
    tmp_path: Path, capsys
) -> None:
    old, new = _both(tmp_path)
    (tmp_path / ".agents/docs/guides").mkdir()
    (old / "real.md").write_text("real\n")
    (old / "sibling.md").symlink_to("real.md")
    left = {"sub": "../guides", "gone.md": "nowhere.md", "out.md": "../guides"}
    for name, target in left.items():
        (old / name).symlink_to(target)
    _migrate_renamed_paths(tmp_path)
    out = capsys.readouterr().out
    assert (new / "sibling.md").is_symlink() and (new / "sibling.md").read_text() == "real\n"
    for name, target in left.items():
        assert os.readlink(old / name) == target
        assert not os.path.lexists(new / name)
        assert f"{_OLD}/{name}" in out
    assert "sibling.md" not in out


def test_links_the_move_broke_are_named_and_no_text_is_rewritten(tmp_path: Path, capsys) -> None:
    from project_init.upgrade import _print_dead_links

    old, _new = _both(tmp_path)
    (tmp_path / ".agents/docs/guides").mkdir()
    (tmp_path / ".agents/docs/guides/secrets.md").write_text("s\n")
    (old / "a.md").write_text("a\n")
    record = "[g](../guides/secrets.md#top) [a](a.md) [w](https://example.com/x.md) [t](#t)\n"
    page = "[q](../.agents/docs/decisions/our-queue.md)\n[never](never.md)\n"
    page += "\n[ref]: <../.agents/docs/decisions/a.md>\n"
    (old / "our-queue.md").write_text(record)
    (tmp_path / "docs/notes.md").write_text(page)
    (tmp_path / "README.md").write_text("[records](.agents/docs/decisions/)\n")
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    moves = _migrate_renamed_paths(tmp_path)
    (tmp_path / "README.md").write_text("[records](docs/decisions/)\n")  # the upgrade refreshed it
    capsys.readouterr()
    _print_dead_links(tmp_path, moves)
    named = [ln.strip() for ln in capsys.readouterr().out.splitlines() if " -> " in ln]
    assert named == [
        "docs/decisions/our-queue.md -> ../guides/secrets.md",
        "docs/notes.md -> ../.agents/docs/decisions/a.md",
        "docs/notes.md -> ../.agents/docs/decisions/our-queue.md",
    ]
    assert (tmp_path / _NEW / "our-queue.md").read_text() == record
    assert (tmp_path / "docs/notes.md").read_text() == page


def test_links_outside_a_git_repository_are_said_to_be_unchecked(tmp_path: Path, capsys) -> None:
    from project_init.upgrade import _print_dead_links

    old, _new = _both(tmp_path)
    (old / "a.md").write_text("a\n")
    _print_dead_links(tmp_path, _migrate_renamed_paths(tmp_path))
    assert "links not checked" in capsys.readouterr().out
