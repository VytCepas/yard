"""yard#1162 #27 and #5: a repo's own tooling commands reach the render an upgrade writes.

The record kept the commands from scaffold time (empty for a repo with no language
template), so the upgraded CI job had no lint or test step and AGENTS.md dropped the
`just` line, while the owner's `.agents/config.yaml` said `lint_command: 'just lint'`.
No test here scaffolds: they read a hand-written record and render template text.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from project_init.scaffold import _RECORD_MARKER, _presence_flags, _render
from project_init.upgrade import read_scaffold_record
from tests.helpers import make_variables

_ROOT = Path(__file__).resolve().parents[3]
_CI = _ROOT / "templates/base/dot_github/workflows/ci.yml.tmpl"
_NO_LANGUAGE = {
    "language": "none",
    "python": "",
    "justfile": "",
    "lint_command": "",
    "format_command": "",
    "test_command": "",
}


def _repo(tmp_path: Path, tooling: str) -> Path:
    config = tmp_path / ".agents" / "config.yaml"
    config.parent.mkdir(parents=True)
    (tmp_path / "justfile").write_text("lint:\n\techo lint\n\ntest:\n\techo test\n")
    config.write_text(
        f"project:\n  name: p\n\ntooling:\n{tooling}\n"
        f"{_RECORD_MARKER}\nscaffold:\n  preset: core\n"
        f"  variables: {json.dumps(make_variables(**_NO_LANGUAGE))}\n  manifest: {{}}\n"
    )
    return tmp_path


def test_the_owners_visible_commands_win_over_the_stale_record(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        '  lint_command: \'just lint\'\n  format_command: ""\n  test_command: "just test"  # mine\n',
    )
    variables = read_scaffold_record(repo)[1]
    assert (variables["lint_command"], variables["test_command"]) == ("just lint", "just test")
    assert variables["format_command"] == ""  # the owner's explicit "" stands
    # #5: with the command known, AGENTS.md names `just` again
    assert _presence_flags(repo, variables)["has_just"] == "true"


def _ci(variables: dict[str, str], root: Path) -> str:
    return _render(_CI.read_text(), {**variables, **_presence_flags(root, variables)})


def test_ci_runs_the_own_commands_of_a_repo_with_no_language_template(tmp_path: Path) -> None:
    variables = make_variables(
        **{**_NO_LANGUAGE, "lint_command": "just lint", "test_command": "just test"}
    )
    text = _ci(variables, tmp_path)
    assert "        run: |\n          just lint\n" in text
    assert "        run: |\n          just test\n" in text
    bare = _ci(make_variables(**_NO_LANGUAGE), tmp_path)
    assert text.count("extractions/setup-just@") == bare.count("extractions/setup-just@") + 1


def test_ci_with_a_language_template_is_unchanged(tmp_path: Path) -> None:
    text = _ci(make_variables(), tmp_path)
    assert "own commands from .agents/config.yaml" not in text
    assert not re.search(r"run: \|\n\s+uv run ruff check \.\n", text)


@pytest.mark.skipif(shutil.which("actionlint") is None, reason="actionlint not on PATH")
def test_the_own_command_ci_loads(tmp_path: Path) -> None:
    variables = make_variables(
        **{**_NO_LANGUAGE, "lint_command": "make lint", "test_command": "make test"}
    )
    wf = tmp_path / ".github" / "workflows" / "ci.yml"
    wf.parent.mkdir(parents=True)
    wf.write_text(_ci(variables, tmp_path))
    result = subprocess.run(
        ["actionlint", "-shellcheck=", "-pyflakes=", str(wf)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    bare = _ci(make_variables(**_NO_LANGUAGE), tmp_path)
    assert "make lint" in wf.read_text()
    assert wf.read_text().count("setup-just@") == bare.count("setup-just@")


_TRICKY = [
    ("uv run pytest -k 'not slow'", "test_command: uv run pytest -k 'not slow'"),
    ("echo a#b", "lint_command: echo a#b"),
    ("just lint", "lint_command: 'just lint'  # mine"),
    ('say "hi"', "lint_command: 'say \"hi\"'"),
    ("it's", "lint_command: 'it''s'"),
    ("a\tb", 'lint_command: "a\\tb"'),
    ("", 'format_command: ""'),
    ("", "lint_command: null"),
    ("", "lint_command: ~"),
    ("", "lint_command: NULL  # none"),
    ("", "lint_command:"),
]


@pytest.mark.parametrize(("expected", "line"), _TRICKY)
def test_tooling_values_read_as_yaml_reads_them(tmp_path: Path, expected: str, line: str) -> None:
    yaml = pytest.importorskip("yaml")
    block = f"tooling:  # the owner's commands\n  {line}\n"
    key = line.split(":", 1)[0]
    assert (yaml.safe_load(block)["tooling"][key] or "") == expected  # the oracle agrees
    recorded = {**_NO_LANGUAGE, key: "recorded value"}
    config = tmp_path / ".agents" / "config.yaml"
    config.parent.mkdir(parents=True)
    config.write_text(
        f"project:\n  name: p\n\n{block}\n{_RECORD_MARKER}\nscaffold:\n  preset: core\n"
        f"  variables: {json.dumps(make_variables(**recorded))}\n  manifest: {{}}\n"
    )
    # An explicit "" clears: the owner's visible line is the decision, the record only a copy.
    assert read_scaffold_record(tmp_path)[1][key] == expected
