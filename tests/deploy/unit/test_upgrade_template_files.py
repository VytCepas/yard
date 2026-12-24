"""yard#1168: leftovers from the four-repo upgrade."""

from __future__ import annotations

import os
import posixpath
import re
import subprocess
from pathlib import Path

import pytest
import yaml

from project_init.scaffold import _presence_flags, _render, load_preset, overlay_layers, scaffold
from project_init.upgrade import write_base
from tests.helpers import make_variables

_BASE = Path(__file__).resolve().parents[3] / "templates/base"
_LIFECYCLE = _BASE.parent / "lifecycle"
_RECORD = _BASE / "docs/decisions/0001-record-decisions.md.tmpl"


def _record(root: Path) -> str:
    variables = make_variables(want_docs="true")
    return _render(_RECORD.read_text(), {**variables, **_presence_flags(root, variables)})


@pytest.mark.parametrize("existing", [(), ("0001-record-decisions.md",), ("0002-ours.md",)])
def test_the_seed_decision_renders_where_number_one_is_free(tmp_path: Path, existing) -> None:
    (tmp_path / "docs/decisions").mkdir(parents=True)
    for name in existing:
        (tmp_path / "docs/decisions" / name).write_text("x\n")
    assert "# Decisions are recorded here" in _record(tmp_path)


def test_the_seed_decision_yields_to_a_repos_own_number_one(tmp_path: Path) -> None:
    (tmp_path / "docs/decisions").mkdir(parents=True)
    (tmp_path / "docs/decisions/0001-our-database.md").write_text("x\n")
    assert _record(tmp_path).strip() == ""


def test_the_precedence_rule_names_the_older_config_key() -> None:
    text = _render((_BASE / "AGENTS.md.tmpl").read_text(), make_variables())
    line = next(ln for ln in text.splitlines() if "`scope: project`" in ln)
    assert "`context: repo`" in line


@pytest.mark.parametrize("flags", [{"memory": "true", "obsidian": "true", "lifecycle": "true"}])
def test_project_init_links_resolve_from_both_trees(flags: dict[str, str]) -> None:
    text = _render((_BASE / "dot_agents/project-init.md.tmpl").read_text(), make_variables(**flags))
    links = [link for link in re.findall(r"\]\(([^)]+)\)", text) if "://" not in link]
    assert links
    for link in links:
        agents, claude = (posixpath.normpath(f"{d}/{link}") for d in (".agents", ".claude"))
        assert agents == claude, link


def test_project_init_link_targets_exist_in_a_scaffold(tmp_path: Path) -> None:
    preset = load_preset("obsidian-only")
    layers = overlay_layers([], no_plugin=False, memory_stack="obsidian-only", lifecycle=True)
    variables = make_variables(memory="true", obsidian="true", lifecycle="true")
    scaffold(tmp_path, {**preset, "layers": [*preset["layers"], *layers]}, variables)
    text = (tmp_path / ".agents/project-init.md").read_text()
    links = [link for link in re.findall(r"\]\(([^)]+)\)", text) if "://" not in link]
    assert links
    missing = [link for link in links if not (tmp_path / ".agents" / link).exists()]
    assert not missing


def _recorded(root: Path) -> None:
    (root / ".agents").mkdir(exist_ok=True)
    (root / ".agents/config.yaml").write_text("project:\n  name: p\n")


def test_writing_the_merge_base_refreshes_the_claude_copy(tmp_path: Path) -> None:
    _recorded(tmp_path)
    for tree in (".agents", ".claude"):
        (tmp_path / tree).mkdir(exist_ok=True)
        (tmp_path / tree / ".upgrade-base.json").write_text("{}\n")
    write_base(tmp_path, {"AGENTS.md": "new\n"})
    agents, claude = (
        (tmp_path / tree / ".upgrade-base.json").read_text() for tree in (".agents", ".claude")
    )
    assert "AGENTS.md" in agents
    assert claude == agents


def test_writing_the_merge_base_creates_no_claude_copy(tmp_path: Path) -> None:
    _recorded(tmp_path)
    (tmp_path / ".claude").mkdir()
    write_base(tmp_path, {"AGENTS.md": "new\n"})
    assert not (tmp_path / ".claude/.upgrade-base.json").exists()


def test_writing_the_merge_base_leaves_a_symlinked_claude_alone(tmp_path: Path) -> None:
    repo, elsewhere = tmp_path / "repo", tmp_path / "elsewhere"
    repo.mkdir()
    elsewhere.mkdir()
    (elsewhere / ".upgrade-base.json").write_text("{}\n")
    _recorded(repo)
    (repo / ".claude").symlink_to(elsewhere, target_is_directory=True)
    write_base(repo, {"AGENTS.md": "new\n"})
    assert (elsewhere / ".upgrade-base.json").read_text() == "{}\n"


def _step(workflow: str, job: str, name: str) -> str:
    jobs = yaml.safe_load((_LIFECYCLE / "dot_github/workflows" / workflow).read_text())["jobs"]
    return next(s["run"] for s in jobs[job]["steps"] if s.get("name") == name)


def _sh(script: str, cwd: Path, **env: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", "-eo", "pipefail", "-c", script],
        cwd=cwd,
        env={**os.environ, **env},
        capture_output=True,
        text=True,
    )


@pytest.mark.parametrize(
    ("config", "source", "number"),
    [(None, "default", 1), ("  github_project_number: 7\n", ".agents/config.yaml", 7)],
)
def test_board_automation_names_where_the_number_came_from(
    tmp_path: Path, config: str | None, source: str, number: int
) -> None:
    if config:
        (tmp_path / ".agents").mkdir()
        (tmp_path / ".agents/config.yaml").write_text(config)
    script = _step("board-automation.yml", "board-sync", "Resolve PROJECT_NUMBER from config.yaml")
    done = _sh(script, tmp_path, GITHUB_ENV=str(tmp_path / "env"))
    assert done.returncode == 0, done.stderr
    assert f"({source}" in done.stdout
    assert (tmp_path / "env").read_text() == f"PROJECT_NUMBER={number}\n"


def test_setup_github_says_when_it_assumes_board_one(tmp_path: Path) -> None:
    text = (_LIFECYCLE / "dot_agents/scripts/setup-github.sh").read_text()
    block = text[text.index('if [ -z "${PROJECT_NUMBER:-}" ]') :]
    block = block[: block.index("\n\n")]
    done = _sh(f'SCRIPT_DIR="$PWD"\n{block}', tmp_path, PROJECT_NUMBER="")
    assert done.returncode == 0, done.stderr
    assert "using board #1" in done.stderr


@pytest.mark.parametrize(
    ("labels", "expected"), [("status:needs-info", 1), ("type:bug", 0)], ids=["held", "absent"]
)
def test_a_failed_label_removal_fails_the_check(tmp_path: Path, labels: str, expected: int) -> None:
    gh = tmp_path / "gh"
    gh.write_text(
        '#!/bin/sh\ncase "$*" in\n  *"issue view"*) echo "$LABELS" ;;\n'
        "  *--remove-label*) exit 1 ;;\nesac\n"
    )
    gh.chmod(0o755)
    text = (_LIFECYCLE / "dot_github/workflows/issue-validation.yml").read_text()
    tail = text.split("            exit 1\n          fi\n")[1]
    done = _sh(
        tail,
        tmp_path,
        PATH=f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
        ISSUE_NUMBER="1",
        LABELS=labels,
    )
    assert done.returncode == expected, done.stdout + done.stderr
