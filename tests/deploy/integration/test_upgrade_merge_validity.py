"""yard#1154: an upgrade never writes a merged file its tool rejects, and leaves no shim stubs.

A line merge is blind to structure, so these drive the same classifier ``upgrade`` uses.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

from project_init.scaffold import _render
from project_init.upgrade import (
    DriftReport,
    _Callers,
    _classify_conflict,
    _move_renamed,
    _print_report,
)


def _classify(
    rel: str, base: str, ours: str, theirs: str, target: Path = Path("/nonexistent")
) -> DriftReport:
    report = DriftReport()
    _classify_conflict(report, Path(rel), {rel: base}, ours.encode(), theirs.encode(), target)
    return report


def test_a_toml_table_both_sides_add_is_folded_not_duplicated() -> None:
    """yard#1162 #1: the repo's own [install] meets the template's; the repo's keys win."""
    base = "# bunfig\n\n[test]\ncoverage = true\n"
    report = _classify(
        "bunfig.toml",
        base,
        "[install]\nminimumReleaseAge = 1\nregistry = 'x'\n\n" + base,
        base + "\n# supply chain\n[install]\nminimumReleaseAge = 604800\nexact = true\n",
    )
    assert Path("bunfig.toml") in report.merged and not report.conflicts
    merged = tomllib.loads(report.merge_results[Path("bunfig.toml")])
    assert merged == {
        "test": {"coverage": True},
        "install": {"minimumReleaseAge": 1, "registry": "x", "exact": True},
    }


def test_a_toml_that_cannot_be_folded_is_still_a_conflict() -> None:
    base = "a = 1\nm = 1\nn = 1\n"
    report = _classify("bunfig.toml", base, "b = 2\n" + base, base + "b = 3\n")
    assert Path("bunfig.toml") in report.conflicts and not report.merged
    assert "TOML" in report.conflict_reasons[Path("bunfig.toml")]


def test_the_report_names_the_new_file_that_holds_markers(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """yard#1212: three `.new` files were copied over workflows with the markers in them."""
    marked = _classify("a.sh", "1\n", "2\n", "3\n")
    unmarked = DriftReport(conflicts=[Path("b.sh")])
    for report, is_named in ((marked, True), (unmarked, False)):
        assert len(report.conflicts) == 1
        _print_report(report, applied=True)
        assert ("holds <<<<<<< markers" in " ".join(capsys.readouterr().out.split())) is is_named


def test_a_clean_toml_merge_still_merges() -> None:
    report = _classify("bunfig.toml", "a = 1\n", "a = 1\nb = 2\n", "c = 3\na = 1\n")
    assert Path("bunfig.toml") in report.merged


def test_a_recipe_both_sides_add_keeps_the_repos_own() -> None:
    """yard#1162 #7: a repo's own `naming:` stays; the template's same-named recipe is not added."""
    base = "set shell := ['sh']\n\nlint:\n\techo\n"
    report = _classify(
        "justfile",
        base,
        base + "\nnaming:\n\tsh x\n",
        "# the naming ratchet\nnaming:\n\tsh y\n\n" + base,
    )
    assert Path("justfile") in report.merged and not report.conflicts
    merged = report.merge_results[Path("justfile")]
    assert merged.count("naming:") == 1 and "sh x" in merged and "sh y" not in merged
    assert "lint:" in merged


def test_two_template_recipes_of_one_name_are_still_a_conflict() -> None:
    base = "lint:\n\techo\n"
    report = _classify(
        "justfile", base, base + "\nmine:\n\tx\n", "naming:\n\ty\n\nnaming:\n\tz\n\n" + base
    )
    assert Path("justfile") in report.conflicts and not report.merged


def test_a_live_negation_survives_the_render_that_dropped_it(tmp_path: Path) -> None:
    """yard#1162 #6: the project still has .vscode/mcp.json, so it stays un-ignored."""
    (tmp_path / ".vscode").mkdir()
    (tmp_path / ".vscode" / "mcp.json").write_text("{}\n")
    base = "# .vscode is personal, except MCP.\n.vscode/*\n!.vscode/mcp.json\n.idea/\n"
    theirs = "# .vscode is personal.\n.vscode/*\n.idea/\n"
    report = _classify(".gitignore", base, base + "my-dir/\n", theirs, tmp_path)
    merged = report.merge_results[Path(".gitignore")].splitlines()
    assert Path(".gitignore") in report.merged
    assert merged.index("!.vscode/mcp.json") == merged.index(".vscode/*") + 1
    assert "my-dir/" in merged


def test_a_negation_whose_path_is_gone_is_dropped_as_the_render_says(tmp_path: Path) -> None:
    base = ".vscode/*\n!.vscode/mcp.json\n"
    report = _classify(".gitignore", base, "x/\n" + base, ".vscode/*\n", tmp_path)
    assert "!.vscode/mcp.json" not in report.merge_results[Path(".gitignore")]


def test_an_unedited_gitignore_keeps_a_live_negation(tmp_path: Path) -> None:
    from project_init.upgrade import compute_drift, hash_bytes

    (tmp_path / "repo" / ".vscode").mkdir(parents=True)
    (tmp_path / "repo" / ".vscode" / "mcp.json").write_text("{}\n")
    old = ".vscode/*\n!.vscode/mcp.json\n"
    (tmp_path / "repo" / ".gitignore").write_text(old)
    (tmp_path / "staging").mkdir()
    (tmp_path / "staging" / ".gitignore").write_text(".vscode/*\n")
    report = compute_drift(
        tmp_path / "repo",
        tmp_path / "staging",
        [Path(".gitignore")],
        {".gitignore": hash_bytes(old.encode())},
        {".gitignore": old},
    )
    assert report.merge_results[Path(".gitignore")] == old


@pytest.mark.parametrize("edited", [False, True], ids=["unedited", "edited"])
def test_what_a_removed_option_left_stays_ignored(tmp_path: Path, edited: bool) -> None:
    """ADR-035: the files stay on disk, so a `git add -A` must not start committing them."""
    from project_init.upgrade import compute_drift, hash_bytes

    repo, staging = tmp_path / "repo", tmp_path / "staging"
    for rel in (
        "graphify-out/graph.json",
        "graphify-out/GRAPH_REPORT.md",
        "graphify-out/mine.md",
        ".cocoindex_code/x.db",
    ):
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text("x\n")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    gone = (
        "graphify-out/*\n!graphify-out/GRAPH_REPORT.md\n.cocoindex_code/\n.agents/vault/.trash/\n"
    )
    old, new = f"build/\n{gone}.idea/\n", "build/\n.idea/\n"
    own = "!graphify-out/mine.md\n" if edited else ""
    (repo / ".gitignore").write_text(old + own)
    staging.mkdir()
    (staging / ".gitignore").write_text(new)
    rel = Path(".gitignore")
    record = {".gitignore": hash_bytes(old.encode())}
    report = compute_drift(repo, staging, [rel], record, {".gitignore": old})
    text = report.merge_results.get(rel, new)
    (repo / ".gitignore").write_text(text)
    assert _ignored(repo, "graphify-out/graph.json")
    assert _ignored(repo, ".cocoindex_code/x.db")
    assert not _ignored(repo, "graphify-out/GRAPH_REPORT.md")
    assert _ignored(repo, "graphify-out/mine.md") is not edited, "the project's own exception wins"
    assert ".agents/vault/.trash/" not in text, "a rule with nothing left to ignore goes"


@pytest.mark.parametrize("own", ["graphify-out/GRAPH_REPORT.md", "*.md"])
def test_an_exception_the_project_overrode_is_not_brought_back(tmp_path: Path, own: str) -> None:
    """The project ignores the report the template un-ignored; its later line wins, before and after."""
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "graphify-out").mkdir()
    (tmp_path / "graphify-out" / "GRAPH_REPORT.md").write_text("x\n")
    gone = "graphify-out/*\n!graphify-out/GRAPH_REPORT.md\n"
    base, theirs = f"build/\n{gone}.idea/\n", "build/\n.idea/\n"
    ours = f"{base}\n# ours\n{own}\n"
    (tmp_path / ".gitignore").write_text(ours)
    assert _ignored(tmp_path, "graphify-out/GRAPH_REPORT.md")
    report = _classify(".gitignore", base, ours, theirs, tmp_path)
    (tmp_path / ".gitignore").write_text(report.merge_results[Path(".gitignore")])
    assert _ignored(tmp_path, "graphify-out/GRAPH_REPORT.md")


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
    scripts = tmp_path / ".agents" / "scripts"
    scripts.mkdir(parents=True)
    (scripts / "push-branch.sh").write_text("#!/bin/sh\n")
    stale = _Callers(tmp_path, set(), tmp_path / "staging", {}).scan("report")
    assert stale == [".github/workflows/ci.yml:1: push_branch.sh"]


def test_a_user_file_that_merely_mentions_the_new_name_is_kept(tmp_path: Path) -> None:
    hooks = tmp_path / ".agents" / "hooks"
    hooks.mkdir(parents=True)
    (hooks / "_py.sh").write_text("# to execute a release run python-resolve.sh first\n")
    (hooks / "python-resolve.sh").write_text("#!/usr/bin/env bash\necho real\n")
    _move_renamed(tmp_path, ".agents/hooks/_py.sh", ".agents/hooks/python-resolve.sh")
    assert len(list(hooks.iterdir())) == 2


def test_a_register_beside_the_config_is_not_mirrored_into_claude(tmp_path: Path) -> None:
    """yard#1162 #2: `.claude/x.tsv` is a register nobody declared, and Claude reads none."""
    from project_init.scaffold import _generate_claude_projection

    agents = tmp_path / ".agents"
    (agents / "rules").mkdir(parents=True)
    (agents / "settings.json").write_text("{}\n")
    (agents / "rules" / "r.md").write_text("rule\n")
    (agents / "ship-protected.tsv").write_text("glob\tclass\treason\n")
    _generate_claude_projection(tmp_path, first_scaffold=False)
    claude = tmp_path / ".claude"
    assert (claude / "settings.json").is_file() and (claude / "rules" / "r.md").is_file()
    assert not (claude / "ship-protected.tsv").exists()


def test_a_workflow_is_pointed_at_the_renamed_script(tmp_path: Path) -> None:
    """yard#1162 #3: the rename moved the script, so the workflow's old path was dead and CI red."""
    from project_init.upgrade import _migrate_moved_paths

    wf = tmp_path / ".github" / "workflows"
    wf.mkdir(parents=True)
    (wf / "ci.yml").write_text(
        "run: uv run python .agents/scripts/gen_code_map.py --check\n"
        "run: sh .agents/hooks/_py.sh x\n"
        "run: sh tools/create_issue.sh\n"
    )
    for rel in (".agents/scripts/generate-code-map.py", ".agents/hooks/python-resolve.sh"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("#\n")
    remeasured: list[bool] = []
    _migrate_moved_paths(
        tmp_path,
        False,
        DriftReport(),
        lambda: remeasured.append(True) or DriftReport(),
        lambda: _Callers(tmp_path, set(), tmp_path / "staging", {}).scan("write"),
    )
    assert (wf / "ci.yml").read_text() == (
        "run: uv run python .agents/scripts/generate-code-map.py --check\n"
        "run: sh .agents/hooks/python-resolve.sh x\n"
        "run: sh tools/create_issue.sh\n"
    )
    assert remeasured == [True]  # drift is measured again against the rewritten file


def test_the_memory_rules_file_follows_the_link_the_refreshed_readme_makes(tmp_path: Path) -> None:
    """yard#1162 #4: README.md is refreshed and links schema.md; the old SCHEMA.md must move too."""
    from project_init.upgrade import _migrate_renamed_paths

    memory = tmp_path / ".agents" / "memory"
    memory.mkdir(parents=True)
    (memory / "SCHEMA.md").write_text("# rules, as the owner edited them\n")
    (memory / "a-note.md").write_text("note\n")
    _migrate_renamed_paths(tmp_path)
    assert sorted(os.listdir(memory)) == ["a-note.md", "schema.md"]
    assert (memory / "schema.md").read_text() == "# rules, as the owner edited them\n"


@pytest.mark.parametrize(
    "own_head",
    ['readiness level="4":', "readiness level='a:b':", "readiness +args:", "@readiness: lint"],
)
def test_an_own_recipe_with_parameters_is_seen_as_the_same_recipe(own_head: str) -> None:
    """A defaulted or variadic parameter is still the recipe's head (just rejects a redefinition)."""
    base = "lint:\n    echo lint\n"
    report = _classify(
        "justfile",
        base,
        base + f"\n{own_head}\n    echo mine\n",
        "readiness:\n    echo template\n\n" + base,
    )
    merged = report.merge_results[Path("justfile")]
    assert Path("justfile") in report.merged, report.conflict_reasons
    assert "echo mine" in merged and "echo template" not in merged
    just = shutil.which("just")
    if just:
        rc = subprocess.run(
            [just, "--justfile", "/dev/stdin", "--summary"],
            input=merged,
            capture_output=True,
            text=True,
            check=False,
        )
        assert rc.returncode == 0, rc.stderr


def _ignored(repo: Path, rel: str) -> bool:
    return (
        subprocess.run(["git", "-C", str(repo), "check-ignore", "-q", rel], check=False).returncode
        == 0
    )


def test_a_restored_negation_lands_after_the_pattern_it_negates(tmp_path: Path) -> None:
    """The anchor in the project's file is a blank line; the first blank is above `.vscode/*`."""
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / ".vscode").mkdir()
    (tmp_path / ".vscode" / "mcp.json").write_text("{}\n")
    base = "build/\n\n# editor\n.vscode/*\n\n!.vscode/mcp.json\n.idea/\n"
    theirs = "build/\n\n# editor\n.vscode/*\n\n.idea/\n"
    report = _classify(".gitignore", base, "dist/\n" + base, theirs, tmp_path)
    (tmp_path / ".gitignore").write_text(report.merge_results[Path(".gitignore")])
    assert not _ignored(tmp_path, ".vscode/mcp.json")
    assert _ignored(tmp_path, ".vscode/other.json")


def test_a_negation_under_an_excluded_directory_is_reported(tmp_path: Path, capsys) -> None:
    """git never looks inside an excluded directory, so `!.vscode/mcp.json` there is dead."""
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / ".vscode").mkdir()
    (tmp_path / ".vscode" / "mcp.json").write_text("{}\n")
    base = ".vscode/\n!.vscode/mcp.json\n.idea/\n"
    report = _classify(".gitignore", base, "dist/\n" + base, ".vscode/\n.idea/\n", tmp_path)
    assert Path(".gitignore") in report.merged
    err = capsys.readouterr().err
    assert "!.vscode/mcp.json" in err and ".vscode/" in err


@pytest.mark.parametrize("edited", [False, True], ids=["unedited", "own-setting"])
def test_an_existing_settings_json_gets_the_shell_lint_matcher(edited: bool) -> None:
    """Upgrade's classifier on the rendered settings: the matcher widens, an own key stays."""
    template = Path(__file__).resolve().parents[3] / "templates/base/dot_agents/settings.json.tmpl"
    new = _render(template.read_text(), {"no_plugin": "true", "lifecycle": "true"})
    head, post = new.split('"PostToolUse"')
    old = head + '"PostToolUse"' + post.replace("MultiEdit|Bash", "MultiEdit")
    ours = old.replace("{\n", '{\n  "cleanupPeriodDays": 7,\n', 1) if edited else old
    rel = ".agents/settings.json"
    report = _classify(rel, old, ours, new)
    assert not report.conflicts
    merged = report.merge_results[Path(rel)] if edited else new
    assert Path(rel) in (report.merged if edited else report.changed + report.merged)
    groups = json.loads(merged)["hooks"]["PostToolUse"]
    lint = [g["matcher"] for g in groups if "post-edit-lint" in json.dumps(g)]
    assert lint == ["Edit|Write|MultiEdit|Bash"]
    assert json.loads(merged).get("cleanupPeriodDays") == (7 if edited else None)
