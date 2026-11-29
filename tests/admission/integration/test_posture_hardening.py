"""PR #1145 review findings: the strict posture must not have a silent way down.

Each test drives a rendered script (or the CLI) the way a user does — a stubbed
``gh`` records every call and can be told to fail one — so they assert what the
scripts do, not what their text says.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

import pytest

from project_init.__main__ import main

# Logs every call (and any --input body) to $CALLS. FAIL_MATCH (substring) or
# FAIL_EXACT (whole argv) makes that call fail with $FAIL_MSG on stderr.
# STUB_PROTECTION is what the --jq read of live branch protection prints (unset:
# 404, branch not protected); STUB_RULESET_ID is the existing baseline's id and
# STUB_RULESET_APPROVALS its live approval count; STUB_DEFAULT_BRANCH the repo's.
# STUB_-prefixed because the script's own variables are exported to gh when they
# share a name with an inherited env var (RULESET_ID="" would blank the stub's).
_GH_STUB = r"""#!/usr/bin/env bash
printf '%s\n' "$*" >> "$CALLS"
prev=""
for a in "$@"; do
  if [ "$prev" = "--input" ]; then printf 'INPUT %s\n' "$(tr -d '\n' < "$a")" >> "$CALLS"; fi
  prev="$a"
done
if [ -n "${FAIL_EXACT:-}" ] && [ "$*" = "$FAIL_EXACT" ]; then echo "$FAIL_MSG" >&2; exit 1; fi
if [ -n "${FAIL_MATCH:-}" ] && [[ "$*" == *"$FAIL_MATCH"* ]]; then echo "$FAIL_MSG" >&2; exit 1; fi
case "$*" in
  *defaultBranchRef*) echo "${STUB_DEFAULT_BRANCH:-main}" ;;
  *"repo view"*) echo "o/r" ;;
  *"/protection --jq"*)
    if [ -n "${STUB_PROTECTION:-}" ]; then printf '%b\n' "$STUB_PROTECTION"
    else echo "gh: Branch not protected (HTTP 404)" >&2; exit 1; fi ;;
  *"rulesets --jq"*) if [ -n "${STUB_RULESET_ID:-}" ]; then echo "$STUB_RULESET_ID"; fi ;;
  *"rulesets/"*"--jq"*) echo "${STUB_RULESET_APPROVALS:-1}" ;;
esac
exit 0
"""


def _scaffold(target: Path, *extra: str) -> None:
    rc = main(
        [
            str(target),
            "--non-interactive",
            "--preset",
            "core",
            "--name",
            "p",
            "--description",
            "d",
            "--language",
            "python",
            *extra,
        ]
    )
    assert rc == 0


@pytest.fixture
def project(tmp_path: Path) -> Path:
    target = tmp_path / "p"
    _scaffold(target)
    return target


@pytest.fixture
def advisory_project(tmp_path: Path) -> Path:
    target = tmp_path / "p"
    _scaffold(target, "--enforcement", "advisory")
    return target


def _setup(
    target: Path, tmp_path: Path, *args: str, **env: str
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    gh = bin_dir / "gh"
    gh.write_text(_GH_STUB)
    gh.chmod(0o755)
    calls = tmp_path / "calls.txt"
    calls.write_text("")
    proc = subprocess.run(
        ["bash", str(target / ".agents" / "scripts" / "setup-github.sh"), *args],
        capture_output=True,
        text=True,
        check=False,
        cwd=target,
        env={
            **os.environ,
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            "CALLS": str(calls),
            **env,
        },
    )
    return proc, calls.read_text().splitlines()


def _writes(calls: list[str], needle: str) -> list[dict[str, object]]:
    out: list[dict[str, object]] = []
    for i, line in enumerate(calls):
        if needle in line and "-X" in line and i + 1 < len(calls):
            nxt = calls[i + 1]
            if nxt.startswith("INPUT "):
                out.append(json.loads(nxt.removeprefix("INPUT ")))
    return out


# --- 1. a bare `enforcement: advisory` line is not a recorded lowering --------


def _set_bare_advisory(target: Path) -> None:
    cfg = target / ".agents" / "config.yaml"
    text = re.sub(
        r"(?m)^  enforcement:.*$", "  enforcement: advisory   # legacy default", cfg.read_text()
    )
    cfg.write_text(text)


def _gh_enforcement(target: Path) -> str:
    proc = subprocess.run(
        ["bash", "-c", ". .agents/scripts/gh-host.sh; gh_enforcement"],
        capture_output=True,
        text=True,
        check=True,
        cwd=target,
    )
    return proc.stdout.strip()


def test_a_bare_advisory_line_reads_as_hard(project: Path) -> None:
    _set_bare_advisory(project)
    assert _gh_enforcement(project) == "hard"


def test_advisory_needs_the_recorded_marker(advisory_project: Path) -> None:
    assert _gh_enforcement(advisory_project) == "advisory"


def test_setup_applies_the_ruleset_for_an_unmarked_advisory_line(
    project: Path, tmp_path: Path
) -> None:
    _set_bare_advisory(project)
    proc, calls = _setup(project, tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert _writes(calls, "rulesets"), "\n".join(calls)
    assert "lowered explicitly" not in proc.stdout


# --- 2. a refused admin-merge is the last word, and non-zero ------------------

_WATCH_STUB = r"""#!/usr/bin/env bash
case "$*" in
  "pr checks"*) echo '[{"name":"ci","state":"SUCCESS","bucket":"pass"}]' ;;
  *reviewDecision*) echo "REVIEW_REQUIRED" ;;
  *mergeStateStatus*) echo "${MERGE_STATE:-BLOCKED}" ;;
  "pr merge"*) echo "Merged PR #42" ;;
  *) : ;;
esac
exit 0
"""


def _watch(
    target: Path, tmp_path: Path, *args: str, **env: str
) -> subprocess.CompletedProcess[str]:
    bin_dir = tmp_path / "wbin"
    bin_dir.mkdir(exist_ok=True)
    gh = bin_dir / "gh"
    gh.write_text(_WATCH_STUB)
    gh.chmod(0o755)
    return subprocess.run(
        ["bash", str(target / ".agents" / "scripts" / "watch-pr.sh"), "42", "--merge", *args],
        capture_output=True,
        text=True,
        check=False,
        cwd=target,
        env={
            **os.environ,
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            "PI_MERGE_RETRY_DELAYS": "0",
            **env,
        },
        timeout=120,
    )


@pytest.mark.parametrize(
    ("args", "env"),
    [
        (("--no-review",), {}),
        (("--review-cycle", "2"), {}),  # max review cycles reached
        (("--admin",), {"PI_REVIEW_CYCLES": "0"}),  # BLOCKED after the review gate
    ],
    ids=["no-review", "max-cycles", "blocked-admin"],
)
def test_a_refused_admin_merge_exits_non_zero(
    project: Path, tmp_path: Path, args: tuple[str, ...], env: dict[str, str]
) -> None:
    proc = _watch(project, tmp_path, *args, **env)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "Merged PR #42" not in proc.stdout
    assert proc.stderr.rstrip().splitlines()[-1].strip().startswith("one human approves"), (
        proc.stderr
    )


# --- 3. a protection layer that was not applied fails the run ----------------


def test_a_failed_branch_protection_put_exits_non_zero_with_the_error(
    project: Path, tmp_path: Path
) -> None:
    proc, _ = _setup(
        project,
        tmp_path,
        FAIL_MATCH="branches/main/protection -X PUT",
        FAIL_MSG="gh: Resource not accessible by integration (HTTP 403)",
    )
    assert proc.returncode == 1, proc.stdout
    assert "HTTP 403" in proc.stderr


def test_a_failed_merge_policy_patch_exits_non_zero(project: Path, tmp_path: Path) -> None:
    proc, _ = _setup(
        project,
        tmp_path,
        FAIL_EXACT=(
            "api repos/o/r -X PATCH -F allow_squash_merge=true -F allow_merge_commit=false "
            "-F allow_rebase_merge=false -F delete_branch_on_merge=true"
        ),
        FAIL_MSG="gh: Must have admin rights to Repository. (HTTP 403)",
    )
    assert proc.returncode == 1, proc.stdout
    assert "Must have admin rights" in proc.stderr


def test_a_server_error_on_the_rulesets_probe_is_not_called_a_plan_limit(
    project: Path, tmp_path: Path
) -> None:
    proc, _ = _setup(
        project,
        tmp_path,
        FAIL_MATCH="rulesets --jq",
        FAIL_MSG="gh: Server Error (HTTP 502)",
    )
    assert proc.returncode == 1, proc.stdout
    assert "HTTP 502" in proc.stderr
    assert "unavailable on this host/plan" not in proc.stderr


def test_a_plan_without_rulesets_is_named_and_still_fails_hard(
    project: Path, tmp_path: Path
) -> None:
    proc, _ = _setup(
        project,
        tmp_path,
        FAIL_MATCH="rulesets --jq",
        FAIL_MSG=(
            "gh: Upgrade to GitHub Pro or make this repository public to enable this "
            "feature. (HTTP 403)"
        ),
    )
    assert proc.returncode == 1, proc.stdout
    assert "plan has no rulesets" in proc.stderr
    assert "Upgrade to GitHub Pro" in proc.stderr


def test_a_failed_ruleset_create_exits_non_zero(project: Path, tmp_path: Path) -> None:
    proc, _ = _setup(
        project,
        tmp_path,
        FAIL_MATCH="rulesets -X POST",
        FAIL_MSG="gh: Validation Failed (HTTP 422)",
    )
    assert proc.returncode == 1, proc.stdout
    assert "HTTP 422" in proc.stderr


def test_a_clean_run_still_exits_zero(project: Path, tmp_path: Path) -> None:
    proc, _ = _setup(project, tmp_path)
    assert proc.returncode == 0, proc.stderr


# --- 4. setup-github.sh never lowers live protection --------------------------


def test_advisory_config_refuses_to_lower_live_protection(
    advisory_project: Path, tmp_path: Path
) -> None:
    proc, calls = _setup(advisory_project, tmp_path, STUB_PROTECTION="true\t1")
    assert proc.returncode == 3, proc.stdout + proc.stderr
    assert "--allow-lowering" in proc.stderr
    assert not [c for c in calls if "-X" in c], "\n".join(calls)  # nothing written


def test_advisory_config_refuses_to_skip_an_existing_ruleset(
    advisory_project: Path, tmp_path: Path
) -> None:
    proc, calls = _setup(advisory_project, tmp_path, STUB_RULESET_ID="42")
    assert proc.returncode == 3, proc.stdout + proc.stderr
    assert not [c for c in calls if "-X" in c], "\n".join(calls)


def test_allow_lowering_lowers_only_with_the_recorded_marker(
    advisory_project: Path, tmp_path: Path
) -> None:
    proc, calls = _setup(advisory_project, tmp_path, "--allow-lowering", STUB_PROTECTION="true\t1")
    assert proc.returncode == 0, proc.stderr
    (protection,) = _writes(calls, "branches/main/protection")
    assert protection["enforce_admins"] is False
    assert not [c for c in calls if "rulesets" in c and "-X DELETE" in c]


def test_allow_lowering_without_the_marker_lowers_nothing(project: Path, tmp_path: Path) -> None:
    proc, calls = _setup(project, tmp_path, "--allow-lowering", STUB_PROTECTION="true\t1")
    assert proc.returncode == 0, proc.stderr
    (protection,) = _writes(calls, "branches/main/protection")
    assert protection["enforce_admins"] is True
    assert _writes(calls, "rulesets")


def test_hard_keeps_a_stricter_live_approval_count(project: Path, tmp_path: Path) -> None:
    proc, calls = _setup(project, tmp_path, STUB_PROTECTION="true\t2")
    assert proc.returncode == 0, proc.stderr
    (protection,) = _writes(calls, "branches/main/protection")
    reviews = protection["required_pull_request_reviews"]
    assert isinstance(reviews, dict)
    assert reviews["required_approving_review_count"] == 2


# --- 5. a nested marker of another language is named ---------------------------


def test_a_nested_marker_of_another_language_is_named(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = tmp_path / "app"
    (target / "frontend").mkdir(parents=True)
    (target / "pyproject.toml").write_text("[project]\nname = 'app'\nversion = '0'\n")
    (target / "frontend" / "package.json").write_text("{}\n")
    (target / "node_modules" / "x").mkdir(parents=True)
    (target / "node_modules" / "x" / "go.mod").write_text("module x\n")
    rc = main(
        [str(target), "--non-interactive", "--preset", "core", "--name", "p", "--description", "d"]
    )
    assert rc == 0
    err = capsys.readouterr().err
    assert "frontend/package.json" in err
    assert "go.mod" not in err  # dependency trees are not the project's own code


# --- A. a failed read of the live ruleset never writes a lower value -----------


def test_a_stricter_live_ruleset_count_is_kept(project: Path, tmp_path: Path) -> None:
    proc, calls = _setup(project, tmp_path, STUB_RULESET_ID="42", STUB_RULESET_APPROVALS="2")
    assert proc.returncode == 0, proc.stderr
    (ruleset,) = _writes(calls, "rulesets/42")
    rules = ruleset["rules"]
    assert isinstance(rules, list)
    (pull_request,) = [r for r in rules if r["type"] == "pull_request"]
    assert pull_request["parameters"]["required_approving_review_count"] == 2


def test_an_unreadable_live_ruleset_stops_the_run_before_any_write(
    project: Path, tmp_path: Path
) -> None:
    proc, calls = _setup(
        project,
        tmp_path,
        STUB_RULESET_ID="42",
        FAIL_MATCH="rulesets/42 --jq",
        FAIL_MSG="gh: Bad Gateway (HTTP 502)",
    )
    assert proc.returncode == 1, proc.stdout
    assert "HTTP 502" in proc.stderr
    assert not [c for c in calls if "-X" in c], "\n".join(calls)
    assert "updated" not in proc.stdout


# --- C. only GitHub's plan-limit wording is called a plan limit ---------------


def test_a_server_error_mentioning_a_plan_word_is_not_a_plan_limit(
    project: Path, tmp_path: Path
) -> None:
    proc, _ = _setup(
        project,
        tmp_path,
        FAIL_MATCH="rulesets --jq",
        FAIL_MSG="gh: Server Error, explanation unavailable (HTTP 500)",
    )
    assert proc.returncode == 1, proc.stdout
    assert "HTTP 500" in proc.stderr
    assert "plan has no rulesets" not in proc.stderr


# --- D. under hard, protection and ruleset bind the same (default) branch ------


def test_hard_refuses_a_non_default_branch(project: Path, tmp_path: Path) -> None:
    proc, calls = _setup(project, tmp_path, "develop")
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert "default branch (main)" in proc.stderr
    assert not [c for c in calls if "-X" in c], "\n".join(calls)


def test_protection_follows_the_repos_default_branch(project: Path, tmp_path: Path) -> None:
    proc, calls = _setup(project, tmp_path, STUB_DEFAULT_BRANCH="trunk")
    assert proc.returncode == 0, proc.stderr
    assert _writes(calls, "branches/trunk/protection")
    assert not _writes(calls, "branches/main/protection")


def test_advisory_may_protect_another_branch(advisory_project: Path, tmp_path: Path) -> None:
    # No ruleset under advisory, so there is no second layer to split from.
    proc, calls = _setup(advisory_project, tmp_path, "develop")
    assert proc.returncode == 0, proc.stderr
    assert _writes(calls, "branches/develop/protection")
