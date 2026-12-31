"""Safe defaults every scaffolded workflow ships with (yard#1188).

The templates are rendered in memory for every language and deploy target, so a
rule holds for each variant a project can be born with, not one sample.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from functools import cache
from pathlib import Path

import pytest
import yaml

from project_init.scaffold import _render, normalized_variables
from tests.helpers import make_variables

_ROOT = Path(__file__).resolve().parents[3]
_TEMPLATES = sorted(_ROOT.glob("templates/*/dot_github/workflows/*"))
_PRIVATE_RUNNER = "${{ github.event.repository.private && vars.CI_RUNS_ON || 'ubuntu-24.04' }}"
# The same guard with the project's own default behind the variable (#1226).
_OWN_RUNNER = (
    "${{ github.event.repository.private && (vars.CI_RUNS_ON || '%s') || 'ubuntu-24.04' }}"
)
_SKIP_GUARD = "(vars.CI_RUNS_ON == '' || !github.event.repository.private)"
_PUBLISHING = {
    ("deploy.yml", "build-push"),
    ("registry-publish.yml", "publish"),
    ("release.yml", "release"),
    ("release.yml", "publish"),
}
_LANGUAGES = ("python", "node", "go", "rust")
_ZIZMOR_FLAGS = "--offline --strict-collection"


def _service(target: str) -> dict[str, str]:
    flags = {
        "delivery": "service",
        "delivery_service": "true",
        "not_delivery_service": "",
        "deploy_target": target,
        "deploy_enabled": "true",
        "deploy_registry": "true" if target == "registry" else "",
        "deploy_container": "" if target == "registry" else "true",
        "deploy_cloud_run": "true" if target == "cloud-run" else "",
        "deploy_fly": "true" if target == "fly" else "",
        "deploy_k8s": "true" if target == "k8s" else "",
    }
    if target == "cloud-run":
        flags |= {"iac": "opentofu", "iac_enabled": "true", "cloud_oidc": "true"}
    return flags


def _variants() -> dict[str, dict[str, str]]:
    out = {}
    for lang in _LANGUAGES:
        flags = {name: "true" if name == lang else "" for name in _LANGUAGES} | {"language": lang}
        out[f"{lang}-library"] = flags | {"delivery": "library", "delivery_library": "true"}
        for target in ("cloud-run", "fly", "k8s", "registry"):
            out[f"{lang}-{target}"] = flags | _service(target)
    out["governance"] = {"governance": "true"}
    # IaC without a GCP target: the login stays the project's own.
    out["iac-only"] = {"iac": "opentofu", "iac_enabled": "true", "cloud_oidc": "true"}
    out["no-language"] = {"python": "", "language": "none"}
    out["own-commands"] = {
        "python": "",
        "language": "none",
        "ci_own_commands": "true",
        "ci_lint_command": "make lint",
        "ci_test_command": "./run-tests",
    }
    return out


@cache
def _rendered(variant: str) -> dict[str, str]:
    variables = normalized_variables(make_variables(**_variants()[variant]))
    out = {}
    for path in _TEMPLATES:
        text = path.read_text(encoding="utf-8")
        if path.suffix == ".tmpl":
            text = _render(text, variables)
        if text.strip():
            out[path.name.removesuffix(".tmpl")] = text
    return out


def _all_jobs():
    """Every ``(variant, file, workflow, job id, job)`` any variant renders."""
    for variant in _variants():
        for name, text in _rendered(variant).items():
            workflow = yaml.safe_load(text)
            for job_id, job in workflow["jobs"].items():
                yield variant, name, workflow, job_id, job


def _steps(job: dict) -> list[dict]:
    return job.get("steps") or []


def _uses(step: dict, action: str) -> bool:
    return str(step.get("uses", "")).startswith(f"{action}@")


# ── A. permissions ──────────────────────────────────────────────────────────


def test_no_workflow_grants_write_to_every_job():
    bad = set()
    for variant, name, workflow, _job_id, _job in _all_jobs():
        top = workflow.get("permissions")
        if not isinstance(top, dict) or any(v not in ("read", "none") for v in top.values()):
            bad.add(f"{name} ({variant}): top-level permissions {top!r}")
    assert not bad, sorted(bad)[:8]


def test_only_the_commenting_job_may_write_pull_requests_in_ci():
    for variant in _variants():
        jobs = yaml.safe_load(_rendered(variant)["ci.yml"])["jobs"]
        writers = {
            job_id
            for job_id, job in jobs.items()
            if (job.get("permissions") or {}).get("pull-requests") == "write"
        }
        assert writers == {"lint-and-test"}, f"{variant}: {writers}"


# ── B. checkout credentials ─────────────────────────────────────────────────


def _undecided_checkouts(text: str) -> list[int]:
    """Line numbers of checkouts with neither ``false`` nor a reasoned ``true``."""
    lines = text.splitlines()
    bad = []
    for number, line in enumerate(lines):
        if not re.match(r"\s*(-\s+)?uses:\s*actions/checkout@", line):
            continue
        indent = len(line) - len(line.lstrip(" -"))
        block = []
        for follower in lines[number + 1 :]:
            if follower.strip() and len(follower) - len(follower.lstrip()) < indent:
                break
            block.append(follower)
        decided = re.compile(r"\s*persist-credentials:\s*(false\b|true\s+#\s*\S)")
        if not any(decided.match(b) for b in block):
            bad.append(number + 1)
    return bad


def test_a_checkout_without_a_decision_is_reported():
    step = "    steps:\n      - uses: actions/checkout@abc # v6\n"
    assert _undecided_checkouts(step + "      - run: x\n") == [2]
    assert _undecided_checkouts(step + "        with:\n          persist-credentials: true\n")
    assert not _undecided_checkouts(step + "        with:\n          persist-credentials: false\n")
    assert not _undecided_checkouts(
        step + "        with:\n          persist-credentials: true  # pushes\n"
    )


def test_every_checkout_in_every_template_has_a_decision():
    assert _TEMPLATES, "no workflow templates found"
    bad = {
        str(path.relative_to(_ROOT)): lines
        for path in _TEMPLATES
        if (lines := _undecided_checkouts(path.read_text(encoding="utf-8")))
    }
    assert not bad, bad


def test_only_the_job_that_pushes_keeps_the_login():
    keepers = {
        (name, job_id)
        for _variant, name, _workflow, job_id, job in _all_jobs()
        for step in _steps(job)
        if _uses(step, "actions/checkout") and step.get("with", {}).get("persist-credentials")
    }
    assert keepers == {("project-init-upgrade.yml", "upgrade")}


def test_the_baseline_gate_needs_no_fetch_in_ci():
    """Without a persisted login a private repo cannot fetch the base, and the
    gate would then read the checkout's own FETCH_HEAD: name the fetched ref."""
    for variant in _variants():
        job = yaml.safe_load(_rendered(variant)["ci.yml"])["jobs"]["lint-and-test"]
        # By step name, so a project's own command counts whatever it runs.
        checks = [s for s in _steps(job) if str(s.get("name", "")).startswith(("Lint", "Tests"))]
        for step in checks:
            env = {**job.get("env", {}), **step.get("env", {})}
            base = env.get("BASELINE_BASE")
            where = f"{variant} {step['name']}"
            assert base == "origin/${{ github.base_ref || 'main' }}", f"{where}: {base}"
        if variant not in ("governance", "no-language", "iac-only"):
            assert len(checks) >= 2, f"{variant}: {checks}"


# ── C. zizmor ───────────────────────────────────────────────────────────────


def _dev_pin() -> str:
    text = (_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    pin = re.search(r'"zizmor==([\d.]+)"', text)
    assert pin, "zizmor is not a pinned dev dependency"
    return pin.group(1)


def test_ci_runs_a_pinned_zizmor_and_the_gate_needs_it():
    for variant in _variants():
        jobs = yaml.safe_load(_rendered(variant)["ci.yml"])["jobs"]
        assert "zizmor" in jobs["ci-gate"]["needs"], variant
        run = [s for s in _steps(jobs["zizmor"]) if "uvx" in s.get("run", "")]
        assert run[0]["env"]["ZIZMOR_VERSION"] == _dev_pin()
        command = f'uvx "zizmor@${{ZIZMOR_VERSION}}" {_ZIZMOR_FLAGS} .github/workflows'
        assert command in run[0]["run"]
    assert "# renovate: datasource=pypi depName=zizmor" in _rendered("python-library")["ci.yml"]


@pytest.mark.parametrize("lang", _LANGUAGES)
def test_just_lint_runs_zizmor_when_installed(lang: str):
    variables = make_variables(**_variants()[f"{lang}-library"])
    justfile = _render(
        (_ROOT / "templates/base/justfile.tmpl").read_text(encoding="utf-8"), variables
    )
    lint = justfile.split("\nlint:", 1)[1].split("\n\n", 1)[0]
    assert "command -v zizmor" in lint and f"zizmor {_ZIZMOR_FLAGS} .github/workflows" in lint


@pytest.mark.parametrize("variant", sorted(_variants()))
def test_rendered_workflows_pass_zizmor(tmp_path: Path, variant: str):
    zizmor = shutil.which("zizmor")
    assert zizmor, "zizmor is a dev dependency: run under `uv run`"
    workflows = tmp_path / ".github" / "workflows"
    workflows.mkdir(parents=True)
    for name, text in _rendered(variant).items():
        (workflows / name).write_text(text, encoding="utf-8")
    result = subprocess.run(
        [zizmor, *_ZIZMOR_FLAGS.split(), "--no-progress", "--format=plain", str(workflows)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_the_zizmor_flags_fail_a_workflow_that_does_not_parse(tmp_path: Path):
    """yard#1212: without --strict-collection zizmor warns, skips the file and exits 0."""
    zizmor = shutil.which("zizmor")
    assert zizmor, "zizmor is a dev dependency: run under `uv run`"
    good = "name: a\non: push\npermissions: {}\njobs:\n  a:\n    runs-on: x\n    steps: []\n"
    (tmp_path / "good.yml").write_text(good, encoding="utf-8")
    (tmp_path / "broken.yml").write_text(good + "<<<<<<< current\n", encoding="utf-8")
    files = [str(tmp_path / "good.yml"), str(tmp_path / "broken.yml")]
    command = [zizmor, *_ZIZMOR_FLAGS.split(), "--no-progress"]
    assert subprocess.run([*command, files[0]], capture_output=True, check=False).returncode == 0
    assert subprocess.run([*command, *files], capture_output=True, check=False).returncode == 1


def test_every_zizmor_ignore_says_why():
    for path in _TEMPLATES:
        for line in path.read_text(encoding="utf-8").splitlines():
            if "zizmor: ignore" in line:
                assert re.search(r"zizmor: ignore\[[a-z-]+\] \S+ \S", line), f"{path.name}: {line}"


# ── E. publishing jobs ──────────────────────────────────────────────────────


def _caching(step: dict) -> list[str]:
    """What in this step reads or writes a cache: an action, or any key not switching one off."""
    switches_off = {"cache": False, "enable-cache": False, "no-cache": True}
    action = str(step.get("uses", "")).split("@")[0]
    found = [action] if "cache" in action.lower() else []
    for key, value in (step.get("with") or {}).items():
        if "cache" in key and not (key in switches_off and value is switches_off[key]):
            found.append(key)
    return found


@pytest.mark.parametrize(
    "step",
    [
        {"uses": "actions/cache/restore@abc"},
        {"uses": "Swatinem/rust-cache@abc"},
        {"uses": "some/new-action@abc", "with": {"cache": "npm"}},
        {"uses": "some/new-action@abc", "with": {"cache-from": "type=gha"}},
        {"uses": "some/new-action@abc", "with": {"cache-to": "type=gha"}},
    ],
)
def test_any_cache_in_a_step_is_reported(step: dict):
    assert _caching(step)


def test_publishing_jobs_use_no_shared_cache():
    off = {
        "astral-sh/setup-uv": ("enable-cache", False),
        "oven-sh/setup-bun": ("no-cache", True),
        "actions/setup-go": ("cache", False),
        "actions-rust-lang/setup-rust-toolchain": ("cache", False),
    }
    seen = set()
    for variant, name, _workflow, job_id, job in _all_jobs():
        if (name, job_id) not in _PUBLISHING:
            continue
        seen.add((name, job_id))
        for step in _steps(job):
            settings = step.get("with") or {}
            assert not _caching(step), f"{variant} {name}:{job_id}: {_caching(step)}"
            # These four cache unless told not to.
            for action, (key, value) in off.items():
                if _uses(step, action):
                    assert settings.get(key) is value, f"{variant} {name}:{job_id} {action} {key}"
    assert seen == _PUBLISHING


def test_every_tool_a_release_fetches_is_pinned():
    unpinned = re.compile(
        r"@latest"
        r"|bunx\s+(?![^\n]*@(\$\{?\w+VERSION|\d))[^\n]+"
        r"|uvx\s+--from\s+(?![^\s]*(==|@))[^\n]+"
        r"|cargo install\s+(?![^\n]*--version)[^\n]+"
    )
    for variant in _variants():
        workflow = yaml.safe_load(_rendered(variant).get("release.yml", "jobs: {}"))
        for job in workflow["jobs"].values():
            for step in _steps(job):
                found = unpinned.search(step.get("run", ""))
                assert not found, f"{variant}: {found.group()}"


# ── F. keyless cloud login ──────────────────────────────────────────────────


def _gcp_login(job: dict) -> dict:
    found = [s for s in _steps(job) if "workload-identity-pools" in s.get("run", "")]
    assert len(found) == 1, "no keyless login step"
    return found[0]


def _run_login(step: dict, env: dict[str, str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", "-c", step["run"]],
        env={"PATH": "/usr/bin:/bin", **env},
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize("job_id", ["deploy-staging", "deploy-production"])
def test_cloud_run_deploy_logs_in_without_a_key(job_id: str):
    job = yaml.safe_load(_rendered("python-cloud-run")["deploy.yml"])["jobs"][job_id]
    assert job["permissions"] == {"contents": "read", "id-token": "write"}
    step = _gcp_login(job)
    assert step["env"]["PROVIDER"] == "${{ vars.GCP_WORKLOAD_IDENTITY_PROVIDER }}"
    assert step["env"]["SERVICE_ACCOUNT"] == "${{ vars.GCP_SERVICE_ACCOUNT }}"
    assert "secrets." not in yaml.safe_dump(job)
    unset = _run_login(step, {"PROVIDER": "", "SERVICE_ACCOUNT": ""})
    assert unset.returncode == 1
    assert "GCP_WORKLOAD_IDENTITY_PROVIDER" in unset.stdout
    assert "GCP_SERVICE_ACCOUNT" in unset.stdout


def test_infra_plans_and_applies_as_different_identities():
    text = _rendered("python-cloud-run")["infrastructure.yml"]
    jobs = yaml.safe_load(text)["jobs"]
    plan, apply = _gcp_login(jobs["plan"]), _gcp_login(jobs["apply"])
    assert plan["env"]["SERVICE_ACCOUNT"] == "${{ vars.GCP_PLAN_SERVICE_ACCOUNT }}"
    assert apply["env"]["SERVICE_ACCOUNT"] == "${{ vars.GCP_APPLY_SERVICE_ACCOUNT }}"
    assert "GCP_APPLY_SERVICE_ACCOUNT" not in yaml.safe_dump(jobs["plan"])
    # A fork's pull request never reaches the login.
    assert "github.event.pull_request.head.repo.full_name == github.repository" in plan["if"]
    assert jobs["apply"]["environment"] == "infra-apply"
    # A read-only identity cannot write the state lock.
    assert "tofu plan -input=false -lock=false" in text
    # An unconfigured repo still plans against its local backend, but never applies.
    assert "vars.GCP_PLAN_SERVICE_ACCOUNT != ''" in plan["if"]
    assert _run_login(apply, {"PROVIDER": "", "SERVICE_ACCOUNT": ""}).returncode == 1


def test_infra_without_gcp_ships_no_gcp_login():
    assert "workload-identity-pools" not in _rendered("iac-only")["infrastructure.yml"]


def test_the_guide_covers_secret_manager_with_fixed_versions():
    guide = _render(
        (_ROOT / "templates/base/dot_agents/docs/guides/cloud-integration.md.tmpl").read_text(
            encoding="utf-8"
        ),
        make_variables(**_variants()["python-cloud-run"]),
    )
    section = guide.split("## Secret Manager", 1)[1]
    assert "--set-secrets" in section and ":latest" in section
    assert re.search(r"--set-secrets=\S+:\d+", section)


# ── F, review: what keeps each identity in its place ────────────────────────

_ON_BASE = "github.ref == 'refs/heads/main'"


def _jobs(variant: str, name: str) -> dict:
    return yaml.safe_load(_rendered(variant)[name])["jobs"]


def test_apply_and_staging_run_only_from_the_base_branch():
    assert _ON_BASE in _jobs("python-cloud-run", "infrastructure.yml")["apply"]["if"]
    assert _ON_BASE in _jobs("python-cloud-run", "deploy.yml")["deploy-staging"]["if"]


def _protection_calls(tmp_path: Path, profile: str, *, infra_exists: bool) -> list[str]:
    """Run the rendered setup script against a fake ``gh`` that records each API call."""
    variables = make_variables(**_variants()["python-cloud-run"])
    scripts = tmp_path / "scripts"
    bin_dir = tmp_path / "bin"
    scripts.mkdir()
    bin_dir.mkdir()
    (tmp_path / "config.yaml").write_text(f"profile: {profile}\n", encoding="utf-8")
    source = _ROOT / "templates/base/dot_agents/scripts"
    template = source / "setup-environment-protection.sh.tmpl"
    script = scripts / "setup.sh"
    script.write_text(_render(template.read_text(encoding="utf-8"), variables), encoding="utf-8")
    shutil.copy(source / "gh-host.sh", scripts / "gh-host.sh")
    fake = bin_dir / "gh"
    fake.write_text(
        "#!/bin/sh\n"
        'case "$1" in\n'
        "repo) echo o/n ;;\n"
        'api) echo "$*" >>"$CALLS"\n'
        f'  [ "$*" = "api repos/o/n/environments/infra-apply" ] && exit {0 if infra_exists else 1}\n'
        "  exit 0 ;;\n"
        "esac\n",
        encoding="utf-8",
    )
    fake.chmod(0o755)
    calls = tmp_path / "calls"
    result = subprocess.run(
        ["bash", str(script)],
        env={"PATH": f"{bin_dir}:/usr/bin:/bin", "CALLS": str(calls), "TMPDIR": str(tmp_path)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    # bash 3.2 can exit 0 on an unset variable under a trap: require the last line.
    assert "Check live deploy state" in result.stdout, result.stdout + result.stderr
    return calls.read_text(encoding="utf-8").splitlines()


@pytest.mark.parametrize("environment", ["staging", "infra-apply"])
def test_setup_script_limits_the_environment_to_the_base_branch(tmp_path: Path, environment: str):
    calls = _protection_calls(tmp_path, "individual", infra_exists=False)
    api = f"api repos/o/n/environments/{environment}"
    assert any(c.startswith(f"{api} -X PUT --input ") for c in calls), calls
    assert f"{api}/deployment-branch-policies -X POST -f name=main" in calls, calls


def test_setup_script_does_not_wipe_reviewers_it_was_not_given(tmp_path: Path):
    calls = _protection_calls(tmp_path, "org", infra_exists=True)
    assert not [c for c in calls if "environments/infra-apply -X PUT" in c], calls


def test_the_plan_job_gets_a_token_only_with_a_login():
    assert _jobs("python-cloud-run", "infrastructure.yml")["plan"]["permissions"] == {
        "contents": "read",
        "id-token": "write",
    }
    assert _jobs("iac-only", "infrastructure.yml")["plan"]["permissions"] == {"contents": "read"}
    assert "`id-token: write`" in _rendered("iac-only")["infrastructure.yml"]


def test_a_plan_that_read_no_cloud_state_says_so():
    steps = _steps(_jobs("python-cloud-run", "infrastructure.yml")["plan"])
    warnings = [s for s in steps if "::warning::" in s.get("run", "")]
    assert warnings, "no warning step"
    assert "vars.GCP_PLAN_SERVICE_ACCOUNT == ''" in warnings[0]["if"]
    assert "did not read cloud state" in warnings[0]["run"]


def _guide() -> str:
    path = _ROOT / "templates/base/dot_agents/docs/guides/cloud-integration.md.tmpl"
    text = _render(path.read_text(encoding="utf-8"), make_variables(cloud_oidc="true"))
    return " ".join(text.split())


def test_the_guide_says_who_can_use_the_plan_account():
    guide = _guide()
    assert "Anyone who can open a pull request from a branch of this repository" in guide
    assert "including state and any secrets in it" in guide


@pytest.mark.parametrize("job_id", ["deploy-staging", "deploy-production"])
def test_each_environment_is_told_to_hold_its_own_deploy_account(job_id: str):
    step = _gcp_login(_jobs("python-cloud-run", "deploy.yml")[job_id])
    said = _run_login(step, {"PROVIDER": "", "SERVICE_ACCOUNT": ""}).stdout
    assert "ENVIRONMENT variable" in said and "different account" in said
    assert "| `GCP_SERVICE_ACCOUNT` | environment variable |" in _guide()
    assert "a different account for `staging` and `production`" in _guide()


def test_a_release_installs_only_what_the_lockfile_names():
    build = _jobs("node-library", "release.yml")["release"]
    runs = "\n".join(s.get("run", "") for s in _steps(build))
    installs = [line.strip() for line in runs.splitlines() if "bun install" in line]
    assert installs == ["bun install --frozen-lockfile"]


def test_no_comment_describes_the_old_runner_choice():
    ci = (_ROOT / "templates/base/dot_github/workflows/ci.yml.tmpl").read_text(encoding="utf-8")
    assert "vars.CI_RUNS_ON || ubuntu" not in ci


def test_the_kept_login_admits_which_step_can_read_it():
    text = _rendered("python-library")["project-init-upgrade.yml"]
    line = next(x for x in text.splitlines() if "persist-credentials: true" in x)
    assert "upgrade step in this job can read it" in line


# ── G. runner choice ────────────────────────────────────────────────────────


def test_only_a_private_repository_can_leave_github_runners():
    for variant, name, _workflow, job_id, job in _all_jobs():
        runs_on = job["runs-on"]
        where = f"{variant} {name}:{job_id}"
        allowed = {_PRIVATE_RUNNER, _OWN_RUNNER % "self-hosted"}
        assert runs_on in allowed or re.fullmatch(r"ubuntu-[\d.]+", runs_on), where
        condition = str(job.get("if", ""))
        if "CI_RUNS_ON" in condition:
            assert _SKIP_GUARD in condition, f"{where}: {condition}"


def test_the_variable_is_never_read_any_other_way():
    for path in _TEMPLATES:
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.lstrip().startswith("#"):
                continue
            rest = line.replace(_PRIVATE_RUNNER, "").replace(_SKIP_GUARD, "")
            rest = rest.replace(_OWN_RUNNER % "{{ci_runner_label}}", "")
            assert "vars.CI_RUNS_ON" not in rest.split("  # ", 1)[0], f"{path.name}: {line}"
