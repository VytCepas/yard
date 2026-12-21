"""#1163: `project-init doctor --readiness` (L0-L4) and `--fleet`; branch protection is read, never assumed."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from project_init import readiness
from project_init.__main__ import main


def _git_init(root: Path, remote: str | None = None) -> None:
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    if remote:
        subprocess.run(["git", "remote", "add", "origin", remote], cwd=root, check=True)


def _repo(  # noqa: PLR0913 — one keyword argument per repo shape the fixture models
    root: Path,
    *,
    tests: bool = True,
    ecosystem: bool = True,
    lockfile: bool = True,
    pin: bool = True,
    ci_gate: bool = True,
    lint_ok: bool = True,
) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "justfile").write_text(f"lint:\n    @{'true' if lint_ok else 'false'}\n")
    if tests:
        (root / "tests").mkdir()
        (root / "tests" / "test_a.py").write_text("def test_a():\n    pass\n")
    if ecosystem:
        (root / "pyproject.toml").write_text("[project]\nname = 'a'\n")
    if lockfile:
        (root / "uv.lock").write_text("")
    if pin:
        (root / "mise.toml").write_text("[tools]\n")
    if ci_gate:
        wf = root / ".github" / "workflows"
        wf.mkdir(parents=True)
        (wf / "ci.yml").write_text("jobs:\n  ci-gate:\n    name: CI gate\n    runs-on: x\n")
    _git_init(root, "https://github.com/acme/widget.git")
    return root


def _answer_gh(monkeypatch: pytest.MonkeyPatch, *, branch: str | None, rules: str | None) -> None:
    """Fake `gh api`: *branch* answers the branch endpoint, *rules* the rulesets one; None is unreadable."""

    def fake(args: list[str]) -> str | None:
        if args[0] == "repos/acme/widget":
            return "main\n"
        if args[0] == "repos/acme/widget/branches/main":
            return branch
        if "repos/acme/widget/rules/branches/main" in args:
            return rules
        return None

    monkeypatch.setattr(readiness, "_gh", fake)


@pytest.fixture
def protected(monkeypatch: pytest.MonkeyPatch):
    def _set(contexts: list[str] | None) -> None:
        listed = None if contexts is None else "".join(f"{c}\n" for c in contexts)
        _answer_gh(monkeypatch, branch=listed, rules=None if contexts is None else "")

    return _set


def test_l0_without_tests(tmp_path: Path, protected) -> None:
    protected(["CI gate"])
    r = readiness.assess(_repo(tmp_path / "r", tests=False))
    assert r.level == 0


def test_l1_tests_but_lint_red(tmp_path: Path, protected) -> None:
    protected(["CI gate"])
    if not shutil.which("just"):
        pytest.skip("just is not on PATH")
    r = readiness.assess(_repo(tmp_path / "r", lint_ok=False))
    assert r.level == 1


def test_l2_lint_green_without_lockfile(tmp_path: Path, protected) -> None:
    protected(["CI gate"])
    r = readiness.assess(_repo(tmp_path / "r", lockfile=False))
    assert r.level == 2


def test_l3_when_protection_is_not_readable_and_says_so(tmp_path: Path, protected) -> None:
    protected(None)
    r = readiness.assess(_repo(tmp_path / "r"))
    assert r.level == 3
    rows = {c.name: c.status for c in r.criteria}
    assert rows["required checks on default branch"] == "not checked"


def test_l3_when_ci_gate_is_not_required(tmp_path: Path, protected) -> None:
    protected(["lint"])
    r = readiness.assess(_repo(tmp_path / "r"))
    assert r.level == 3
    assert {c.name: c.status for c in r.criteria}["required checks on default branch"] == "fail"


def test_l4(tmp_path: Path, protected) -> None:
    protected(["CI gate"])
    assert readiness.assess(_repo(tmp_path / "r")).level == 4


def test_no_run_marks_lint_not_checked_and_caps_level(tmp_path: Path, protected) -> None:
    protected(["CI gate"])
    r = readiness.assess(_repo(tmp_path / "r"), run_lint=False)
    assert {c.name: c.status for c in r.criteria}["lint green"] == "not checked"
    assert r.level == 1


def test_cli_readiness_prints_level(tmp_path: Path, protected, capsys) -> None:
    protected(["CI gate"])
    repo = _repo(tmp_path / "r")
    assert main(["doctor", "--readiness", str(repo)]) == 0
    assert "L4" in capsys.readouterr().out


def test_cli_fleet_lists_every_repo(tmp_path: Path, protected, capsys) -> None:
    protected(["CI gate"])
    a = _repo(tmp_path / "a")
    b = _repo(tmp_path / "b", tests=False)
    assert main(["doctor", "--fleet", "--json", str(a), str(b)]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert {Path(r["repo"]).name: r["level"] for r in rows} == {"a": 4, "b": 0}


def test_gate_is_required_when_the_branch_endpoint_lists_it(monkeypatch) -> None:
    _answer_gh(monkeypatch, branch="CI gate\n", rules=None)
    assert readiness.gate_is_required("acme/widget", "CI gate") is True


def test_gate_is_unknown_when_one_endpoint_fails_and_the_other_lacks_it(monkeypatch) -> None:
    _answer_gh(monkeypatch, branch=None, rules="")
    assert readiness.gate_is_required("acme/widget", "CI gate") is None


def test_l4_when_only_the_branch_endpoint_is_readable(tmp_path: Path, monkeypatch) -> None:
    _answer_gh(monkeypatch, branch="CI gate\n", rules=None)
    assert readiness.assess(_repo(tmp_path / "r")).level == 4


def test_unreadable_branch_endpoint_is_not_checked_in_readiness_or_doctor(
    tmp_path: Path, monkeypatch
) -> None:
    from project_init import doctor

    _answer_gh(monkeypatch, branch=None, rules="")
    repo = _repo(tmp_path / "r")
    rows = {c.name: c.status for c in readiness.assess(repo).criteria}
    assert rows["required checks on default branch"] == "not checked"
    assert doctor.check_branch_protection(repo).level == "SKIP"


def test_doctor_asserts_ci_gate_is_required_where_readable(tmp_path: Path, protected) -> None:
    from project_init import doctor

    repo = _repo(tmp_path / "r")
    protected(["lint"])
    assert doctor.check_branch_protection(repo).level == "FAIL"
    protected(["CI gate"])
    assert doctor.check_branch_protection(repo).level == "PASS"
    protected(None)
    c = doctor.check_branch_protection(repo)
    assert c.level == "SKIP" and "not checked" in c.message


def test_doctor_branch_protection_skips_without_a_github_origin(tmp_path: Path) -> None:
    from project_init import doctor

    c = doctor.check_branch_protection(tmp_path)
    assert c.level == "SKIP" and "not checked" in c.message


@pytest.mark.parametrize(
    ("jobs", "expected"),
    [
        ("  ci-gate:\n    name: CI gate\n", "CI gate"),
        ("  ci-gate:\n    runs-on: x\n    steps:\n      - name: CI gate\n", "ci-gate"),
        ("  lint:\n    name: lint\n", None),
        ("  ci-gate:  # note\n    name: CI gate  # note\n", "CI gate"),
        ('  ci-gate: \n    name: "CI gate" # x\n', "CI gate"),
        ("  ci-gate:\n# top comment\n  # indented comment\n    name: CI gate\n", "CI gate"),
        ("  ci-gate:\n    runs-on: x\n  lint:\n    name: lint\n", "ci-gate"),
    ],
)
def test_required_check_name_is_the_job_name_or_its_id(tmp_path: Path, jobs, expected) -> None:
    wf = tmp_path / ".github" / "workflows"
    wf.mkdir(parents=True)
    (wf / "ci.yml").write_text("jobs:\n" + jobs)
    assert readiness.required_check_name(tmp_path) == expected


def test_no_ci_gate_job_fails_level_4_with_a_reason(tmp_path: Path, protected) -> None:
    protected(["CI gate"])
    r = readiness.assess(_repo(tmp_path / "r", ci_gate=False))
    row = {c.name: c for c in r.criteria}["required checks on default branch"]
    assert r.level == 3
    assert row.status == "fail" and "no ci-gate job" in row.detail


@pytest.mark.parametrize("name", ["static.sh", "cases.bats", "queries.sql"])
def test_l1_shell_and_sql_tests_under_tests_dir_count(tmp_path: Path, protected, name) -> None:
    protected(["CI gate"])
    root = _repo(tmp_path / "r", tests=False)
    (root / "tests").mkdir()
    (root / "tests" / name).write_text("test\n")
    assert readiness.assess(root, run_lint=False).level == 1


def test_l4_when_only_the_rulesets_endpoint_lists_the_gate(tmp_path: Path, monkeypatch) -> None:
    _answer_gh(monkeypatch, branch="lint\n", rules="CI gate\n")
    assert readiness.assess(_repo(tmp_path / "r")).level == 4


def test_l2_without_a_toolchain_pin(tmp_path: Path, protected) -> None:
    protected(["CI gate"])
    assert readiness.assess(_repo(tmp_path / "r", pin=False)).level == 2


def test_l2_requirements_txt_needs_a_lockfile_even_with_a_pin(tmp_path: Path, protected) -> None:
    protected(["CI gate"])
    root = _repo(tmp_path / "r", ecosystem=False, lockfile=False)
    (root / "requirements.txt").write_text("pytest\n")
    assert readiness.assess(root).level == 2


def test_tests_dir_with_only_docs_and_conftest_stays_level_0(tmp_path: Path, protected) -> None:
    protected(["CI gate"])
    root = _repo(tmp_path / "r", tests=False)
    (root / "tests").mkdir()
    (root / "tests" / "README.md").write_text("notes\n")
    (root / "tests" / "conftest.py").write_text("")
    assert readiness.assess(root, run_lint=False).level == 0


def test_scaffolded_justfile_test_recipe_without_tests_stays_level_0(
    tmp_path: Path, protected
) -> None:
    protected(["CI gate"])
    root = _repo(tmp_path / "r", tests=False)
    (root / "justfile").write_text(
        "test:\n    sh -c 'echo \"No test files yet - nothing to test.\"'\n"
    )
    assert readiness.assess(root, run_lint=False).level == 0


def test_l3_pin_without_a_package_ecosystem_is_enough(tmp_path: Path, protected) -> None:
    protected(None)
    r = readiness.assess(_repo(tmp_path / "r", ecosystem=False, lockfile=False))
    assert r.level == 3


def test_a_missing_target_is_a_usage_error(tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["doctor", "--readiness", str(tmp_path / "nope")])
    assert exc.value.code == 2
