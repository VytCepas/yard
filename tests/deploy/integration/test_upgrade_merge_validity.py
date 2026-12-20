"""yard#1154: an upgrade never writes a merged file its tool rejects, and leaves no shim stubs.

A line merge is blind to structure, so these drive the same classifier ``upgrade`` uses.
"""

from __future__ import annotations

from pathlib import Path

from project_init.upgrade import (
    DriftReport,
    _classify_conflict,
    _move_renamed,
    stale_rename_references,
)


def _classify(rel: str, base: str, ours: str, theirs: str) -> DriftReport:
    report = DriftReport()
    _classify_conflict(report, Path(rel), {rel: base}, ours.encode(), theirs.encode())
    return report


def test_a_toml_table_added_on_both_sides_is_a_conflict_not_a_duplicate() -> None:
    report = _classify(
        "bunfig.toml",
        "a = 1\n",
        "a = 1\n\n[install]\nb = 2\n",
        "[install]\nc = 3\n\na = 1\n",
    )
    assert Path("bunfig.toml") in report.conflicts and not report.merged
    assert "TOML" in report.conflict_reasons[Path("bunfig.toml")]


def test_a_clean_toml_merge_still_merges() -> None:
    report = _classify("bunfig.toml", "a = 1\n", "a = 1\nb = 2\n", "c = 3\na = 1\n")
    assert Path("bunfig.toml") in report.merged


def test_a_recipe_added_on_both_sides_is_a_conflict_not_a_duplicate() -> None:
    base = "set shell := ['sh']\n\nlint:\n\techo\n"
    report = _classify(
        "justfile",
        base,
        base + "\nnaming:\n\tsh x\n",
        "naming:\n\tsh y\n\n" + base,
    )
    assert Path("justfile") in report.conflicts and not report.merged
    assert "naming" in report.conflict_reasons[Path("justfile")]


def test_a_clean_justfile_merge_still_merges() -> None:
    base = "lint:\n\techo\n"
    report = _classify("justfile", base, base + "\nmine:\n\tx\n", "theirs:\n\ty\n\n" + base)
    assert Path("justfile") in report.merged


def test_a_retired_shim_is_dropped_not_parked_as_a_new_sibling(tmp_path: Path) -> None:
    hooks = tmp_path / ".agents" / "hooks"
    hooks.mkdir(parents=True)
    (hooks / "_py.sh").write_text(
        "#!/usr/bin/env bash\n# _py.sh: the old name of python-resolve.sh.\n"
        'exec "$(dirname "$0")/python-resolve.sh" "$@"\n'
    )
    (hooks / "python-resolve.sh").write_text("#!/usr/bin/env bash\necho real\n")
    _move_renamed(tmp_path, ".agents/hooks/_py.sh", ".agents/hooks/python-resolve.sh")
    assert sorted(p.name for p in hooks.iterdir()) == ["python-resolve.sh"]


def test_a_real_old_file_still_gets_a_sibling_not_a_deletion(tmp_path: Path) -> None:
    hooks = tmp_path / ".agents" / "hooks"
    hooks.mkdir(parents=True)
    (hooks / "_py.sh").write_text("#!/bin/sh\necho my own edits\n" * 30)
    (hooks / "python-resolve.sh").write_text("#!/bin/sh\necho real\n")
    _move_renamed(tmp_path, ".agents/hooks/_py.sh", ".agents/hooks/python-resolve.sh")
    assert len(list(hooks.iterdir())) == 2


def test_a_workflow_naming_a_renamed_script_is_reported(tmp_path: Path) -> None:
    """The upgrade cannot edit an owner-protected workflow, so it must say CI will break."""
    wf = tmp_path / ".github" / "workflows"
    wf.mkdir(parents=True)
    (wf / "ci.yml").write_text("run: sh .agents/scripts/push_branch.sh\n")
    (wf / "ok.yml").write_text("run: sh .agents/scripts/push-branch.sh\n")
    assert stale_rename_references(tmp_path) == [".github/workflows/ci.yml"]


def test_a_user_file_that_merely_mentions_the_new_name_is_kept(tmp_path: Path) -> None:
    hooks = tmp_path / ".agents" / "hooks"
    hooks.mkdir(parents=True)
    (hooks / "_py.sh").write_text("# to execute a release run python-resolve.sh first\n")
    (hooks / "python-resolve.sh").write_text("#!/usr/bin/env bash\necho real\n")
    _move_renamed(tmp_path, ".agents/hooks/_py.sh", ".agents/hooks/python-resolve.sh")
    assert len(list(hooks.iterdir())) == 2
