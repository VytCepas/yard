"""yard#995: a scaffold records what it was rendered from, and the upgrade job runs a pinned project-init.

``project_init_version`` stayed 1.2.2 across every unreleased change, so a repo rendered
last week and one rendered today looked the same. The digest of the delivered templates
moves with every delivered byte; the upgrade writes the new one; the upgrade workflow
installs a named tag or commit, never a branch head. None of these tests scaffolds a
project: they render template text and call the record writers directly.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

import project_init.scaffold as sc
import project_init.upgrade as up
from project_init.__main__ import ScaffoldInputs, _build_variables
from project_init.scaffold import _RECORD_MARKER, _render, load_preset
from project_init.upgrade import DriftReport, apply_drift, read_scaffold_record
from tests.helpers import make_variables

_ROOT = Path(__file__).resolve().parents[3]
_WORKFLOW = _ROOT / "templates/lifecycle/dot_github/workflows/project-init-upgrade.yml.tmpl"


def _inputs() -> ScaffoldInputs:
    return ScaffoldInputs(
        project_name="p",
        project_description="d",
        language="python",
        owner="",
        license_choice="none",
        devcontainer=False,
        mise=False,
        vscode=False,
        agents=["claude"],
        no_plugin=False,
        profile="individual",
        memory="none",
        lifecycle="github",
        want_docs=True,
        renovate=True,
    )


def _recorded_digest(monkeypatch: pytest.MonkeyPatch, templates: Path) -> str:
    monkeypatch.setattr(sc, "_TEMPLATES_DIR", templates)
    return _build_variables(load_preset("core"), _inputs())["project_init_digest"]


def test_a_scaffold_records_a_digest_that_moves_with_delivered_content(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    templates = tmp_path / "templates"
    shutil.copytree(sc._TEMPLATES_DIR, templates)
    before = _recorded_digest(monkeypatch, templates)
    again = _recorded_digest(monkeypatch, templates)
    hook = templates / "base" / "dot_agents" / "templates" / "task.md"
    hook.write_text(hook.read_text() + "\n# one delivered byte more\n")
    after = _recorded_digest(monkeypatch, templates)
    assert re.fullmatch(r"[0-9a-f]{12}", before)
    assert before == again  # deterministic: the same templates give the same value
    assert after != before  # what an old and a new repo could not tell apart before


def _record(target: Path, variables: dict[str, str], visible_digest: str) -> None:
    config = target / ".agents" / "config.yaml"
    config.parent.mkdir(parents=True)
    config.write_text(
        "project:\n"
        "  name: p\n"
        "  project_init_version: 1.2.2\n"
        "  project_init_plugin_version: 0.9.37  # plugin payload version (ADR-010)\n"
        f'  project_init_digest: "{visible_digest}"  # templates by content\n'
        f"\n{_RECORD_MARKER}\nscaffold:\n  preset: core\n"
        f"  variables: {json.dumps(variables)}\n  manifest: {{}}\n"
    )


def test_an_upgrade_writes_the_new_digest(tmp_path: Path):
    target = tmp_path / "repo"
    old = make_variables(project_init_version="1.2.2", project_init_digest="000000000000")
    _record(target, old, "000000000000")
    staging = tmp_path / "staging"
    staging.mkdir()
    variables = up._stamp_versions(read_scaffold_record(target)[1])
    apply_drift(target, staging, DriftReport(rendered=[]), "core", variables)
    current = sc.payload_digest()
    assert current != "000000000000"
    assert read_scaffold_record(target)[1]["project_init_digest"] == current
    head = (target / ".agents" / "config.yaml").read_text().partition(_RECORD_MARKER)[0]
    assert f'  project_init_digest: "{current}"  # templates by content' in head


def _workflow() -> str:
    return _render(_WORKFLOW.read_text(), make_variables())


def test_the_upgrade_workflow_never_installs_a_branch_head():
    text = _workflow()
    installs = re.findall(r'uvx --from "([^"]+)"', text)
    assert installs == ["git+https://github.com/example/project-init.git@$REF"]


@pytest.mark.parametrize(
    ("ref", "ok"),
    [
        ("v1.2.3", True),
        ("0123456789abcdef0123456789abcdef01234567", True),
        ("main", False),
        ("", False),
        ("v1.2", False),
        ("0123456", False),
    ],
)
def test_the_upgrade_workflow_accepts_only_a_tag_or_full_sha(ref: str, ok: bool):
    assert _ref_check_accepts(ref) is ok


@pytest.mark.skipif(shutil.which("actionlint") is None, reason="actionlint not on PATH")
def test_the_upgrade_workflow_loads(tmp_path: Path):
    wf = tmp_path / ".github" / "workflows" / "project-init-upgrade.yml"
    wf.parent.mkdir(parents=True)
    wf.write_text(_workflow())
    result = subprocess.run(
        ["actionlint", "-shellcheck=", "-pyflakes=", str(wf)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_a_change_only_in_the_rendering_code_moves_the_digest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    package = tmp_path / "project_init"
    shutil.copytree(sc._PACKAGE_DIR, package, ignore=shutil.ignore_patterns("__pycache__"))
    monkeypatch.setattr(sc, "_PACKAGE_DIR", package)
    monkeypatch.setattr(sc, "_TEMPLATES_DIR", sc._TEMPLATES_DIR)
    before = sc.payload_digest()
    code = package / "scaffold.py"
    code.write_text(code.read_text() + "\n# a render-code change, no template touched\n")
    assert sc.payload_digest() != before


def _ref_check_accepts(ref: str) -> bool:
    """Run the workflow's own ref check, from `re=` to its `fi`, with REF set."""
    check = re.search(r"(?ms)^ *re='.*?^ *fi$", _workflow())
    assert check, "the ref check is gone from the workflow"
    script = "set -euo pipefail\n" + "\n".join(ln.strip() for ln in check.group(0).splitlines())
    done = subprocess.run(
        ["bash", "-c", script],
        env={"REF": ref, "PATH": "/usr/bin:/bin"},
        capture_output=True,
        check=False,
    )
    return done.returncode == 0


def test_the_ref_check_judges_the_whole_value_not_each_line():
    assert _ref_check_accepts("v1.2.3")
    assert not _ref_check_accepts("main\nv1.2.3")
    assert not _ref_check_accepts("v1.2.3\nmain")


@pytest.mark.parametrize(
    ("module", "moves"),
    [
        ("renames.py", True),
        ("naming_gate.py", True),
        ("doctor.py", False),
        ("cli_parser.py", False),
    ],
)
def test_the_digest_covers_the_code_a_scaffold_runs_and_no_other(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, module: str, moves: bool
):
    package = tmp_path / "project_init"
    shutil.copytree(sc._PACKAGE_DIR, package, ignore=shutil.ignore_patterns("__pycache__"))
    monkeypatch.setattr(sc, "_PACKAGE_DIR", package)
    before = sc.payload_digest()
    code = package / module
    code.write_text(code.read_text() + "\n# changed\n")
    assert (sc.payload_digest() != before) is moves
