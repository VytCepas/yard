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


def _repo(
    root: Path,
    *,
    tests: bool = True,
    lockfile: bool = True,
    ci_gate: bool = True,
    lint_ok: bool = True,
) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "justfile").write_text(f"lint:\n    @{'true' if lint_ok else 'false'}\n")
    if tests:
        (root / "tests").mkdir()
        (root / "tests" / "test_a.py").write_text("def test_a():\n    pass\n")
    if lockfile:
        (root / "uv.lock").write_text("")
        (root / "mise.toml").write_text("[tools]\n")
    if ci_gate:
        wf = root / ".github" / "workflows"
        wf.mkdir(parents=True)
        (wf / "ci.yml").write_text("jobs:\n  ci-gate:\n    runs-on: x\n")
    _git_init(root, "https://github.com/acme/widget.git")
    return root


@pytest.fixture
def protected(monkeypatch: pytest.MonkeyPatch):
    def _set(contexts: list[str] | None) -> None:
        monkeypatch.setattr(readiness, "read_required_checks", lambda repo, root: contexts)

    return _set


def test_l0_without_tests(tmp_path: Path, protected) -> None:
    protected(["ci-gate"])
    r = readiness.assess(_repo(tmp_path / "r", tests=False))
    assert r.level == 0


def test_l1_tests_but_lint_red(tmp_path: Path, protected) -> None:
    protected(["ci-gate"])
    if not shutil.which("just"):
        pytest.skip("just is not on PATH")
    r = readiness.assess(_repo(tmp_path / "r", lint_ok=False))
    assert r.level == 1


def test_l2_lint_green_without_lockfile(tmp_path: Path, protected) -> None:
    protected(["ci-gate"])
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
    protected(["ci-gate"])
    assert readiness.assess(_repo(tmp_path / "r")).level == 4


def test_no_run_marks_lint_not_checked_and_caps_level(tmp_path: Path, protected) -> None:
    protected(["ci-gate"])
    r = readiness.assess(_repo(tmp_path / "r"), run_lint=False)
    assert {c.name: c.status for c in r.criteria}["lint green"] == "not checked"
    assert r.level == 1


def test_cli_readiness_prints_level(tmp_path: Path, protected, capsys) -> None:
    protected(["ci-gate"])
    repo = _repo(tmp_path / "r")
    assert main(["doctor", "--readiness", str(repo)]) == 0
    assert "L4" in capsys.readouterr().out


def test_cli_fleet_lists_every_repo(tmp_path: Path, protected, capsys) -> None:
    protected(["ci-gate"])
    a = _repo(tmp_path / "a")
    b = _repo(tmp_path / "b", tests=False)
    assert main(["doctor", "--fleet", "--json", str(a), str(b)]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert {Path(r["repo"]).name: r["level"] for r in rows} == {"a": 4, "b": 0}


def test_read_required_checks_reads_classic_and_rulesets(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[str] = []

    def fake(args: list[str]) -> str | None:
        calls.append(" ".join(args))
        if args[0] == "repos/acme/widget":
            return "main"
        if "protection/required_status_checks" in args[0]:
            return "lint\n"
        return "ci-gate\n"

    monkeypatch.setattr(readiness, "_gh", fake)
    assert readiness.read_required_checks("acme/widget", tmp_path) == ["lint", "ci-gate"]


def test_read_required_checks_unreadable_is_none(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(readiness, "_gh", lambda args: None)
    assert readiness.read_required_checks("acme/widget", tmp_path) is None


def test_doctor_asserts_ci_gate_is_required_where_readable(tmp_path: Path, protected) -> None:
    from project_init import doctor

    repo = _repo(tmp_path / "r")
    protected(["lint"])
    assert doctor.check_branch_protection(repo).level == "FAIL"
    protected(["ci-gate"])
    assert doctor.check_branch_protection(repo).level == "PASS"
    protected(None)
    c = doctor.check_branch_protection(repo)
    assert c.level == "SKIP" and "not checked" in c.message


def test_doctor_branch_protection_skips_without_a_github_origin(tmp_path: Path) -> None:
    from project_init import doctor

    c = doctor.check_branch_protection(tmp_path)
    assert c.level == "SKIP" and "not checked" in c.message


def test_a_missing_target_is_a_usage_error(tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["doctor", "--readiness", str(tmp_path / "nope")])
    assert exc.value.code == 2
