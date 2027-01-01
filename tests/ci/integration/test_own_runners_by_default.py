"""#1226: a private repo's checks run on its own runners, before the merge only."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from project_init.upgrade import run_upgrade
from tests.workflow import job, load_workflow, steps

REPO_ROOT = Path(__file__).resolve().parents[3]
DAG = REPO_ROOT / "templates/lifecycle/dot_agents/hooks/dag_workflow.py"
SHA, HEAD, BEFORE = "a" * 40, "b" * 40, "c" * 40


def _scaffold(target: Path, *extra: str) -> Path:
    argv = [sys.executable, "-m", "project_init", str(target), "--non-interactive"]
    argv += ["--preset", "core", "--name", "p", "--description", "t", "--language", "python"]
    subprocess.run([*argv, "--no-plugin", "--strict", *extra], check=True, capture_output=True)
    return target


@pytest.fixture(scope="module")
def project(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _scaffold(tmp_path_factory.mktemp("own") / "p")


@pytest.fixture(scope="module")
def hosted_project(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _scaffold(tmp_path_factory.mktemp("hosted") / "p", "--ci-runner", "hosted")


def _runner(expression: str, *, private: bool, variable: str = "") -> str:
    """Evaluate a runs-on expression the way Actions does (&&, || return an operand)."""
    code = expression.removeprefix("${{").removesuffix("}}").strip()
    code = code.replace("github.event.repository.private", "private")
    code = code.replace("vars.CI_RUNS_ON", "variable").replace("&&", "and").replace("||", "or")
    assert re.fullmatch(r"[\w\s()'.-]+", code), code
    return eval(code, {"__builtins__": {}}, {"private": private, "variable": variable})  # noqa: S307


def _routed(target: Path) -> dict[str, str]:
    found = {}
    for path in sorted((target / ".github/workflows").glob("*.yml")):
        for name, spec in yaml.safe_load(path.read_text())["jobs"].items():
            if "CI_RUNS_ON" in str(spec.get("runs-on")):
                found[f"{path.name}:{name}"] = spec["runs-on"]
    return found


def test_a_private_repo_uses_its_own_runners_and_a_public_one_never_does(project: Path):
    routed = _routed(project)
    assert {"ci.yml:ci-gate", "ci.yml:lint-and-test", "ci.yml:merged-check"} <= set(routed)
    for name, expression in routed.items():
        assert _runner(expression, private=True) == "self-hosted", name
        assert _runner(expression, private=True, variable="mine") == "mine", name
        assert _runner(expression, private=False, variable="mine") == "ubuntu-24.04", name


def test_hosted_is_recorded_and_the_variable_still_moves_the_checks(hosted_project: Path):
    assert re.search(r"^  ci_runner: hosted\b", _config(hosted_project), re.M)
    for name, expression in _routed(hosted_project).items():
        assert _runner(expression, private=True) == "ubuntu-24.04", name
        assert _runner(expression, private=True, variable="self-hosted") == "self-hosted", name


def _config(target: Path) -> str:
    return (target / ".agents/config.yaml").read_text()


def test_the_docker_jobs_stay_on_githubs_machines_by_default(tmp_path: Path):
    """A runner without Docker would fail them, and the gate needs them."""
    jobs = load_workflow(_scaffold(tmp_path / "p", "--delivery", "service"))["jobs"]
    for name in ("build-image", "dockerfile-lint"):
        assert _runner(jobs[name]["runs-on"], private=True) == "ubuntu-24.04", name
        assert _runner(jobs[name]["runs-on"], private=True, variable="mine") == "mine", name
    assert _runner(jobs["ci-gate"]["runs-on"], private=True) == "self-hosted"


_NOT_ON_PUSH = "github.event_name != 'push'"


@pytest.mark.parametrize("extra", [(), ("--governance",), ("--delivery", "service")])
def test_a_merge_runs_only_the_check_for_tested_code(tmp_path: Path, extra: tuple[str, ...]):
    """Every other job is off on a push, itself or through a job it needs."""
    jobs = load_workflow(_scaffold(tmp_path / "p", *extra))["jobs"]

    def runs_on_push(name: str) -> bool:
        condition = str(jobs[name].get("if", ""))
        needs = jobs[name].get("needs", [])
        needs = [needs] if isinstance(needs, str) else needs
        if _NOT_ON_PUSH in condition or "event_name == 'schedule'" in condition:
            return False
        return "always()" in condition or all(runs_on_push(n) for n in needs)

    assert [name for name in jobs if runs_on_push(name)] == ["merged-check"]


GH = """#!/usr/bin/env python3
import json, os, subprocess, sys
args = sys.argv[1:]
with open(os.environ["GH_LOG"], "a") as log:
    log.write(" ".join(args) + "\\n")
if args[0] == "api":
    answer = json.loads(os.environ["GH_ANSWERS"]).get(args[1].split("?")[0].split("/", 3)[3])
    if answer is None:
        sys.exit(1)
    jq = subprocess.run(["jq", "-r", args[args.index("--jq") + 1]], input=json.dumps(answer), text=True)
    sys.exit(jq.returncode)
"""


def _note(title: str, message: str) -> dict[str, str]:
    return {"title": title, "message": message}


def _gate(app: str = "github-actions", conclusion: str = "success") -> dict[str, object]:
    """A check run whose record is readable, so only its app or its result can rule it out."""
    return {"id": 5, "app": {"slug": app}, "conclusion": conclusion}


def _answers(**over: object) -> dict[str, object]:
    pull = {"merged_at": "2026-01-01", "merge_commit_sha": SHA, "head": {"sha": HEAD}}
    base: dict[str, object] = {
        f"commits/{SHA}/pulls": [pull],
        f"commits/{HEAD}/check-runs": {"check_runs": [_gate()]},
        f"git/commits/{SHA}": {"tree": {"sha": "tree"}},
        f"git/commits/{HEAD}": {"tree": {"sha": "head-tree"}},
        "check-runs/5/annotations": [_note("other", "older"), _note("Tested code", "tree")],
    }
    names = {"pulls": f"commits/{SHA}/pulls", "gate": f"commits/{HEAD}/check-runs"}
    names["head_tree"] = f"git/commits/{HEAD}"
    names["notes"] = "check-runs/5/annotations"
    return {**base, **{names[key]: value for key, value in over.items()}}


@pytest.mark.skipif(shutil.which("jq") is None, reason="needs jq, as gh --jq does")
@pytest.mark.parametrize(
    ("over", "starts"),
    [
        ({}, False),
        ({"pulls": []}, True),
        ({"pulls": [{"merged_at": None, "merge_commit_sha": SHA, "head": {"sha": HEAD}}]}, True),
        ({"gate": {"check_runs": []}}, True),
        ({"gate": {"check_runs": [_gate(conclusion="failure")]}}, True),
        ({"gate": {"check_runs": [_gate(app="other")]}}, True),
        ({"notes": [_note("Tested code", "older")]}, True),
        # #1228: CI tested the head merged into its base, so the head's own tree proves nothing.
        ({"notes": [_note("Tested code", "older")], "head_tree": {"tree": {"sha": "tree"}}}, True),
        ({"notes": []}, True),
        ({"notes": None}, True),
        ({"pulls": None}, True),
    ],
    ids=[
        "tested",
        "no-pr",
        "unmerged",
        "no-gate",
        "red",
        "forged",
        "moved",
        "only-the-head-matches",
        "no-record",
        "record-not-readable",
        "api-down",
    ],
)
def test_ci_starts_after_a_merge_only_for_untested_code(
    project: Path, tmp_path: Path, over: dict, starts: bool
):
    check = job(load_workflow(project), "merged-check")
    assert check["permissions"].get("checks") == "read", "else every merge runs CI again"
    script = steps(check)[0]["run"]
    done = _run(script, tmp_path, _answers(**over), BEFORE=BEFORE, BRANCH="main")
    assert done.returncode == 0, done.stderr
    started = f"workflow run ci.yml --ref main -f base={BEFORE}" in (tmp_path / "log").read_text()
    assert started is starts, done.stdout


def _run(script: str, tmp_path: Path, answers: dict, **extra: str):
    stub = tmp_path / "gh"
    stub.write_text(GH)
    stub.chmod(0o755)
    env = {"PATH": f"{tmp_path}:{os.environ['PATH']}", "GH_LOG": str(tmp_path / "log")}
    env |= {"GH_ANSWERS": json.dumps(answers), "GH_REPO": "o/r", "SHA": SHA, **extra}
    # -e, as Actions runs a step: a failed command must not end it unless that is meant.
    return subprocess.run(
        ["bash", "-e", "-c", script], env=env, capture_output=True, text=True, timeout=60
    )


@pytest.mark.skipif(shutil.which("jq") is None, reason="needs jq, as gh --jq does")
@pytest.mark.parametrize("readable", [True, False])
def test_the_gate_records_the_code_it_tested(project: Path, tmp_path: Path, readable: bool):
    """`merged-check` reads this record (#1228); without one the gate stays green and CI reruns."""
    gate = steps(job(load_workflow(project), "ci-gate"))
    assert "needs.*.result" in gate[0]["env"]["RESULTS"], "a red run must stop before the record"
    assert gate[1]["env"]["SHA"] == "${{ github.sha }}", "the commit that the jobs checked out"
    tree = {"tree": {"sha": "tree"}} if readable else None
    done = _run(gate[1]["run"], tmp_path, {f"git/commits/{SHA}": tree})
    assert done.returncode == 0, done.stderr
    assert ("::notice title=Tested code::tree\n" in done.stdout) is readable


@pytest.fixture
def dag(monkeypatch: pytest.MonkeyPatch):
    spec = importlib.util.spec_from_file_location("dag_own_runners", DAG)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "_has_gate", lambda: True)
    monkeypatch.setattr(module, "_uses_own_runners", lambda: True)
    monkeypatch.setattr(module.time, "sleep", lambda _s: None)
    monkeypatch.delenv("PI_CI_TIMEOUT", raising=False)
    return module


def _view(status: str, conclusion: str = "", oid: str = HEAD) -> str:
    # A check that GitHub's machines already ran must not hide a missing runner.
    other = {"name": "board-sync", "status": "COMPLETED", "conclusion": "SUCCESS"}
    gate = {"name": "CI gate", "status": status, "conclusion": conclusion}
    return json.dumps({"headRefOid": oid, "statusCheckRollup": [other, gate]})


def _fake_gh(
    module, monkeypatch, views: list[str], runners: dict[str, tuple[int, str]] | None = None
):
    calls: list[list[str]] = []
    repo = {"isPrivate": True, "isInOrganization": True, "nameWithOwner": "o/r"}

    def gh(args: list[str]) -> tuple[int, str]:
        calls.append(args)
        if "isDraft" in args:
            return 0, "true"
        if "headRefOid,statusCheckRollup" in args:
            return 0, views.pop(0) if len(views) > 1 else views[0]
        if args[0] == "repo":
            return 0, json.dumps(repo)
        if args[0] == "api":
            assert "--paginate" in args, "GitHub lists 30 runners a page"
            answer = (runners or {}).get(args[2], (1, ""))
            return answer.pop(0) if isinstance(answer, list) else answer
        return 0, ""

    monkeypatch.setattr(module, "_gh", gh)
    return calls


@pytest.mark.parametrize(
    ("view", "code"),
    [
        (_view("COMPLETED", "SUCCESS"), 0),
        (_view("COMPLETED", "FAILURE"), 1),
        (_view("COMPLETED", "SKIPPED"), 1),
        (_view("QUEUED"), 1),
        (json.dumps({"headRefOid": HEAD, "statusCheckRollup": []}), 1),
    ],
    ids=["green", "red", "skipped", "queued", "absent"],
)
def test_a_pull_request_leaves_draft_only_when_the_gate_is_green(dag, monkeypatch, view, code):
    calls = _fake_gh(dag, monkeypatch, [view])
    assert dag.cmd_promote(7) == code
    assert (["pr", "ready", "7"] in calls) is (code == 0)


def test_a_project_without_the_gate_still_leaves_draft(dag, monkeypatch):
    monkeypatch.setattr(dag, "_has_gate", lambda: False)
    calls = _fake_gh(dag, monkeypatch, [_view("QUEUED")])
    assert dag.cmd_promote(7) == 0
    assert ["pr", "ready", "7"] in calls


def test_the_wait_ignores_the_previous_commits_green(dag, monkeypatch):
    stale = _view("COMPLETED", "SUCCESS", oid=SHA)
    _fake_gh(dag, monkeypatch, [stale, stale, _view("COMPLETED", "FAILURE")])
    assert dag._wait_for_gate(7, HEAD) == 1


NONE_ONLINE = {"repos/o/r/actions/runners": (0, ""), "orgs/o/actions/runners": (0, "")}


def test_the_wait_ends_early_when_no_runner_is_online(dag, monkeypatch, capsys):
    calls = _fake_gh(dag, monkeypatch, [_view("QUEUED")], NONE_ONLINE)
    assert dag._wait_for_gate(7, HEAD) == 1
    assert "no runner is online" in capsys.readouterr().err
    assert sum("headRefOid,statusCheckRollup" in c for c in calls) < 10


@pytest.mark.parametrize(
    "runners",
    [
        {**NONE_ONLINE, "orgs/o/actions/runners": (0, "mac\n")},
        {"repos/o/r/actions/runners": (0, "")},
    ],
    ids=["one-online", "list-not-readable"],
)
def test_the_wait_goes_on_when_a_runner_may_exist(dag, monkeypatch, capsys, runners):
    _fake_gh(dag, monkeypatch, [_view("QUEUED")] * 20 + [_view("COMPLETED", "SUCCESS")], runners)
    assert dag._wait_for_gate(7, HEAD) == 0
    assert "no runner is online" not in capsys.readouterr().err


def test_a_runner_gone_for_a_moment_does_not_end_the_wait(dag, monkeypatch, capsys):
    gone, back = (0, ""), (0, "mac\n")
    runners = {**NONE_ONLINE, "orgs/o/actions/runners": [gone, gone, back, gone, gone, back]}
    _fake_gh(dag, monkeypatch, [_view("QUEUED")] * 12 + [_view("COMPLETED", "SUCCESS")], runners)
    assert dag._wait_for_gate(7, HEAD) == 0
    assert "no runner is online" not in capsys.readouterr().err


@pytest.mark.parametrize(
    ("variable", "recorded", "own"),
    [
        ("", "self-hosted", True),
        ("", "hosted", False),
        ("", None, False),
        ("mine", "hosted", True),
        ("ubuntu-24.04", "self-hosted", False),
    ],
)
def test_the_runners_matter_only_when_the_checks_use_them(
    monkeypatch, tmp_path: Path, variable: str, recorded: str | None, own: bool
):
    hook = tmp_path / ".agents/hooks/dag_workflow.py"
    hook.parent.mkdir(parents=True)
    shutil.copy(DAG, hook)
    line = f"  ci_runner: {recorded}  # self-hosted | hosted\n" if recorded else ""
    (tmp_path / ".agents/config.yaml").write_text(f"project:\n{line}")
    spec = importlib.util.spec_from_file_location("dag_route", hook)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "_gh", lambda _a: (0, variable) if variable else (1, ""))
    assert module._uses_own_runners() is own


def _forget_the_choice(target: Path) -> None:
    """Make *target* look scaffolded before #1226: no recorded runner."""
    config = target / ".agents/config.yaml"
    text = re.sub(r"^  ci_runner:.*\n", "", config.read_text(), flags=re.M)
    config.write_text(re.sub(r'"ci_runner(_label)?": "[^"]*",?\s*', "", text))


def test_an_upgrade_keeps_an_older_project_on_githubs_machines_until_told(tmp_path: Path):
    target = _scaffold(tmp_path / "p")
    _forget_the_choice(target)
    assert "ci_runner" not in _config(target)

    run_upgrade(target, apply=True)
    assert re.search(r"^  ci_runner: hosted\b", _config(target), re.M)
    assert _runner(_routed(target)["ci.yml:ci-gate"], private=True) == "ubuntu-24.04"

    run_upgrade(target, apply=True, ci_runner="self-hosted")
    assert re.search(r"^  ci_runner: self-hosted\b", _config(target), re.M)
    assert _runner(_routed(target)["ci.yml:ci-gate"], private=True) == "self-hosted"

    run_upgrade(target, apply=True)
    assert re.search(r"^  ci_runner: self-hosted\b", _config(target), re.M)
