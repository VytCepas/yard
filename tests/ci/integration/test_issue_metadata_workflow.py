from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from project_init.scaffold import scaffold
from tests.helpers import fallback_preset, fallback_variables


class TestIssueMetadataScaffold:
    @pytest.fixture(autouse=True)
    def _scaffold(self, tmp_target: Path):
        self.target = tmp_target
        preset = fallback_preset()
        scaffold(tmp_target, preset, fallback_variables())

    def test_issue_template_config_disables_blank_issues(self):
        content = (self.target / ".github" / "ISSUE_TEMPLATE" / "config.yml").read_text()
        assert "blank_issues_enabled: false" in content

    def test_issue_forms_have_shared_metadata_fields(self):
        required = [
            "Priority",
            "Area",
            "Size",
            "Agent ready",
            "Confidence",
            "References",
            "Dependencies",
            "Acceptance criteria",
            "Definition of Ready",
            "Definition of Done",
        ]
        templates = self.target / ".github" / "ISSUE_TEMPLATE"
        for name in ("bug.yml", "feature.yml", "chore.yml", "docs.yml", "test.yml"):
            content = (templates / name).read_text()
            for label in required:
                assert label in content, f"{name} missing {label}"

    def test_issue_validation_workflow_created(self):
        workflow = self.target / ".github" / "workflows" / "issue-validation.yml"
        content = workflow.read_text()
        assert "runs-on: ubuntu-24.04" in content
        assert "status:needs-info" in content
        assert "issues:" in content
        assert "labeled, unlabeled" in content
        assert "Agent ready" in content
        assert "Confidence" in content
        assert 'gh label create "status:needs-info"' in content

    def test_issue_validation_auto_ensures_type_label_from_body(self):
        """A missing type label is derived from the body '- Type:' (or '### Type'),
        created if absent, and applied — so MCP/API-created issues (which can't set
        Project fields or create labels) still get a valid type label."""
        content = (self.target / ".github" / "workflows" / "issue-validation.yml").read_text()
        assert "map_type_label" in content
        assert "parse_type_from_body" in content
        # Derives from either body shape.
        assert "Type:" in content
        assert "### Type" in content
        # Maps the create-issue.sh type keywords to canonical labels.
        assert "feat | feature)" in content
        assert "fix | bug)" in content
        # Creates the label if missing and applies it (job already has issues: write).
        assert 'gh label create "$label"' in content
        assert '--add-label "$label"' in content

    def test_issue_validation_derives_area_labels(self):
        """The free-text Area value is turned into facetable area:<slug> label(s)
        for click-to-filter, comma-separated areas each get one, and it is
        best-effort (never blocks — the Area value itself is already required)."""
        content = (self.target / ".github" / "workflows" / "issue-validation.yml").read_text()
        assert "apply_area_labels" in content
        assert "apply_area_labels\n" in content  # actually called, not just defined
        assert 'parse_body_field "Area"' in content
        assert 'gh label create "area:$slug"' in content
        assert '--add-label "area:$slug"' in content
        # Comma-split so "ci, templates" becomes two labels.
        assert 'tr "," ' in content or "tr ',' " in content

    def test_area_label_slugification_executes(self, tmp_path: Path):
        """Run the *shipped* parse_body_field/apply_area_labels against sample
        bodies with a mocked gh — proves the slug logic, comma-split, and
        unset/empty skips actually work, not just that the text is present."""
        import re
        import textwrap

        bash = shutil.which("bash")
        if bash is None:
            pytest.skip("bash not available")
        wf = (self.target / ".github" / "workflows" / "issue-validation.yml").read_text()
        # Extract the two real functions (contiguous block) from the shipped file,
        # so this exercises the shipped code — not a copy that could drift green.
        start = wf.index("# Dual-format body field reader")
        end = wf.index('has_body_value "Priority"')
        block = textwrap.dedent(wf[start:end])

        # The shipped code sends gh output to /dev/null and echoes
        # "Applied area label 'area:<slug>'." on a successful add — so mock gh to
        # just succeed and parse that real output line.
        harness = (
            "set -euo pipefail\n"
            "ISSUE_NUMBER=1\n"
            "gh() { return 0; }\n" + block + "\n"
            'ISSUE_BODY="- Area: CI, Scaffold Engine"; apply_area_labels\n'
            'ISSUE_BODY="### Area\n\nlifecycle\n"; apply_area_labels\n'
            'ISSUE_BODY="- Area: unset"; apply_area_labels\n'
            'ISSUE_BODY="- Priority: high"; apply_area_labels\n'
        )
        out = subprocess.run(
            [bash, "-c", harness], capture_output=True, text=True, check=True
        ).stdout
        labels = re.findall(r"Applied area label '(area:[a-z0-9-]+)'", out)
        assert labels == ["area:ci", "area:scaffold-engine", "area:lifecycle"], labels

    def test_board_automation_syncs_metadata_fields(self):
        content = (self.target / ".github" / "workflows" / "board-automation.yml").read_text()
        assert "PROJECT_TOKEN" in content
        assert "addProjectV2ItemById" in content
        assert "updateProjectV2ItemFieldValue" in content
        assert "Priority" in content
        assert "Area" in content
        assert "Size" in content
        assert "Agent ready" in content
        assert "Confidence" in content
        assert "Type" in content
        assert "parse_body_field" in content
        assert "Skipping missing project field" in content
        assert "organization(login: $owner)" in content
        assert "metadata" in content
        assert "(.items.nodes // [])[]" in content

    def test_board_automation_parses_both_body_formats(self):
        """Board fields populate whether the body uses issue-form '### Heading'
        blocks or create-issue.sh / MCP-API '- Field: value' bullets. A single
        dual-format parse_body_field handles all fields (incl. Area)."""
        content = (self.target / ".github" / "workflows" / "board-automation.yml").read_text()
        # Bullet form: "- Field: value" (case-insensitive sed).
        assert "-[[:space:]]*${heading}:" in content
        # Heading form: "### Field".
        assert '"^[[:space:]]*###[[:space:]]+" h' in content
        # Area is routed through the unified parser too (dropping parse_area).
        assert 'AREA=$(parse_body_field "Area" "$BODY")' in content
        for field in ("Priority", "Size", "Agent ready", "Confidence", "Area"):
            assert f'parse_body_field "{field}"' in content

    def test_board_automation_listens_for_issue_closed(self):
        """Board-visibility fix: the workflow must handle `issues: closed` so a
        card reaches Done even when the issue is closed without a merged
        `Closes #N` PR (manual, duplicate, not-planned, epic-closed-on-children).
        Without the trigger every such issue stayed frozen in its old column."""
        content = (self.target / ".github" / "workflows" / "board-automation.yml").read_text()
        # The trigger list must include closed alongside the existing issue events.
        trigger = next(
            line for line in content.splitlines() if line.strip().startswith("types: [opened")
        )
        assert "closed]" in trigger, trigger
        # New start-of-pipeline and close mappings are present.
        assert 'status="Backlog"' in content
        assert 'status="Done"' in content

    def test_spike_and_tech_debt_are_accepted_type_labels(self):
        """Run the *shipped* type mapping and both jq type filters (upstreamed from
        projects-orchestrator#250). A repo that files `spike` or `tech-debt` issues
        had them rejected by issue-validation and skipped by the board's type
        selector, and every repo that widened this locally showed as scaffold drift."""
        import re
        import textwrap

        bash, jq = shutil.which("bash"), shutil.which("jq")
        if bash is None or jq is None:
            pytest.skip("bash and jq are needed to execute the shipped code")
        wf = (self.target / ".github" / "workflows" / "issue-validation.yml").read_text()
        start = wf.index("map_type_label() {")
        end = wf.index("}", wf.index("esac", start)) + 1
        mapping = textwrap.dedent(wf[start:end])
        harness = (
            "set -euo pipefail\n"
            + mapping
            + (
                '\nfor v in spike debt tech-debt Tech-Debt feat bogus; do printf "%s|" "$(map_type_label "$v")"; done\n'
            )
        )
        out = subprocess.run([bash, "-c", harness], capture_output=True, text=True, check=True)
        assert out.stdout == "spike|tech-debt|tech-debt|tech-debt|feature||"

        def jq_program(text: str, marker: str) -> str:
            line = next(line for line in text.splitlines() if marker in line)
            match = re.search(r"jq -[er]+ '([^']+)'", line)
            assert match, line
            return match.group(1)

        accepts = jq_program(wf, "any(.[].name;")
        board = (self.target / ".github" / "workflows" / "board-automation.yml").read_text()
        selects = jq_program(board, "TYPE_LABEL=$(")
        for label in ("spike", "tech-debt", "bug"):
            labels = json.dumps([{"name": "P2-medium"}, {"name": label}])
            ok = subprocess.run([jq, "-e", accepts], input=labels, capture_output=True, text=True)
            assert ok.returncode == 0, f"issue-validation rejects the {label} label"
            issue = json.dumps({"labels": [{"name": "P2-medium"}, {"name": label}]})
            got = subprocess.run([jq, "-r", selects], input=issue, capture_output=True, text=True)
            assert got.stdout.strip() == label, f"the board does not select {label}"
        rejected = subprocess.run(
            [jq, "-e", accepts],
            input=json.dumps([{"name": "P2-medium"}]),
            capture_output=True,
            text=True,
        )
        assert rejected.returncode == 1, "control: a label set with no type must still fail"

    def test_board_automation_status_mapping_executes(self):
        """Run the *shipped* status-determination block for each issue action and
        assert the resulting (issue, status) pair — a text-only check would pass
        even if the branch logic were wrong."""
        import textwrap

        bash = shutil.which("bash")
        if bash is None:
            pytest.skip("bash not available")
        wf = (self.target / ".github" / "workflows" / "board-automation.yml").read_text()
        lines = wf.splitlines()
        start = next(i for i, line in enumerate(lines) if 'status="skip"' in line)
        end = next(i for i, line in enumerate(lines) if 'echo "issue=$issue"' in line)
        block = textwrap.dedent("\n".join(lines[start:end]))

        def run(event: str, action: str, issue_number: str = "") -> str:
            harness = (
                "set -euo pipefail\n"
                f'EVENT="{event}"\nACTION="{action}"\n'
                f'ISSUE_NUMBER="{issue_number}"\nPR_BODY=""\nPR_MERGED=""\n'
                + block
                + '\nprintf "%s|%s" "$issue" "$status"\n'
            )
            return subprocess.run(
                [bash, "-c", harness], capture_output=True, text=True, check=True
            ).stdout

        assert run("issues", "opened", "5") == "5|Backlog"
        assert run("issues", "reopened", "5") == "5|To Do"
        assert run("issues", "closed", "5") == "5|Done"
        assert run("issues", "labeled", "5") == "5|metadata"

    def test_board_sync_is_loud_when_a_configured_board_is_unreachable(self, tmp_path: Path):
        """Run the *shipped* sync step against a stubbed `gh`, up to the point it
        has resolved the project.

        The step used to log "Skipping project sync: project not found or
        PROJECT_TOKEN lacks access" and pass, so a board that had stopped syncing
        read the same as one that synced. That happened on a scaffolded repo whose
        token had stopped reaching its board.

        Three arms, all needed: no token is a notice and a pass (no board was set
        up, and every scaffold writes a default board number, so the token is the
        signal); a token with no reachable project fails; a reachable project
        carries on.
        """
        import yaml

        bash = shutil.which("bash")
        if bash is None or shutil.which("jq") is None:
            pytest.skip("bash and jq are needed to run the step")
        wf = yaml.safe_load(
            (self.target / ".github" / "workflows" / "board-automation.yml").read_text()
        )
        step = next(
            s
            for s in wf["jobs"]["board-sync"]["steps"]
            if s.get("name") == "Sync project item fields"
        )
        assert step["env"]["HAS_PROJECT_TOKEN"] == "${{ secrets.PROJECT_TOKEN != '' }}"
        script = step["run"]
        cut = script.index("ITEM_ID=$(")
        harness = script[:cut] + 'echo "REACHED project $PROJECT_ID"\n'

        stub_dir = tmp_path / "bin"
        stub_dir.mkdir()
        calls = tmp_path / "gh-calls"
        gh = stub_dir / "gh"
        gh.write_text(
            f'#!/bin/sh\necho called >> "{calls}"\ncat "$GH_STUB_OUT"\nexit "$GH_STUB_RC"\n'
        )
        gh.chmod(0o755)

        def run(has_token: str, gh_out: str, gh_rc: int) -> subprocess.CompletedProcess[str]:
            out = tmp_path / "gh-out"
            out.write_text(gh_out)
            env = {
                **os.environ,
                "PATH": f"{stub_dir}{os.pathsep}{os.environ['PATH']}",
                "HAS_PROJECT_TOKEN": has_token,
                "GH_STUB_OUT": str(out),
                "GH_STUB_RC": str(gh_rc),
                "OWNER": "someone",
                "PROJECT_NUMBER": "7",
                "ISSUE_NUM": "5",
                "TARGET_STATUS": "Backlog",
            }
            return subprocess.run([bash, "-c", harness], capture_output=True, text=True, env=env)

        no_token = run("false", "", 1)
        assert no_token.returncode == 0
        assert "::notice title=Board sync skipped::" in no_token.stdout
        assert not calls.exists(), "with no token the step must not call the API"

        unreachable = run("true", '{"data":{"user":null},"errors":[{"type":"NOT_FOUND"}]}', 1)
        assert unreachable.returncode == 1, unreachable.stdout + unreachable.stderr
        assert "::error title=Board sync failed::GitHub Project #7" in unreachable.stdout

        reachable = run("true", '{"data":{"user":{"projectV2":{"id":"PVT_1"}}}}', 0)
        assert reachable.returncode == 0, reachable.stdout + reachable.stderr
        assert "REACHED project PVT_1" in reachable.stdout

    def test_board_backfill_script_created(self):
        """The one-time backfill script ships with the lifecycle overlay, is
        executable, paginates past the 100-item board cap, and only touches
        CLOSED cards not already at the target status."""
        script = self.target / ".agents" / "scripts" / "backfill-board-done.sh"
        assert script.is_file()
        assert os.access(script, os.X_OK), "backfill script must be executable"
        content = script.read_text()
        # Paginates (the board can exceed the 100-item GraphQL cap).
        assert "hasNextPage" in content
        assert "endCursor" in content
        assert "after: $after" in content
        # Only closed, not-already-done cards are moved.
        assert 'state") != "CLOSED"' in content
        assert "updateProjectV2ItemFieldValue" in content
        # Safe preview mode and board-number SSOT.
        assert "--dry-run" in content
        assert "github_project_number" in content

    def test_validate_pr_checks_issue_readiness(self):
        content = (self.target / ".github" / "workflows" / "validate-pr.yml").read_text()
        assert "status:needs-info" in content
        assert "<type>/<PROJECT>-<issue-number>-<slug>" in content
        assert "Linked issue is closed" in content
        assert "ISSUE_REF_REGEX" in content
        assert "any(.labels[].name" in content

    def test_issue_metadata_docs_created(self):
        doc = self.target / ".agents" / "docs" / "guides" / "issue-metadata.md"
        content = doc.read_text()
        assert "GitHub labels" in content
        assert "markdown body" in content
        # The area-label auto-derivation is documented so agents set the Area
        # field rather than hand-crafting labels (excluded from byte-identity, so
        # this is the content guard for that doc line).
        assert "area:<slug>" in content
        assert "click-to-filter" in content

    def test_setup_github_script_created(self):
        script = self.target / ".agents" / "scripts" / "setup-github.sh"
        content = script.read_text()
        # Which branch is protected is driven behaviourally (the default branch,
        # ADR-031): test_posture_hardening.py::test_protection_follows_the_repos_default_branch.
        assert "Copilot code review" in content
        # Bare check-run name GitHub actually reports — not the "Validate PR /"
        # prefixed form, which never matched and left main `blocked` (PI #555).
        assert "Check PR title, branch, and linked issue" in content

    def test_project_init_references_github_setup(self):
        content = (self.target / ".agents" / "project-init.md").read_text()
        assert ".agents/scripts/setup-github.sh" in content


class TestCreateIssueScript:
    @pytest.fixture(autouse=True)
    def _scaffold(self, tmp_target: Path):
        self.target = tmp_target
        preset = fallback_preset()
        scaffold(tmp_target, preset, fallback_variables())
        self.script = self.target / ".agents" / "scripts" / "create-issue.sh"

    def test_help_documents_metadata_flags(self):
        result = subprocess.run(
            [str(self.script), "--help"],
            check=True,
            capture_output=True,
            text=True,
        )
        help_text = result.stdout
        for flag in (
            "--priority",
            "--size",
            "--agent-ready",
            "--confidence",
            "--area",
            "--reference",
            "--dependency",
            "--acceptance",
            "--assignee",
            "--milestone",
            "--body-file",
        ):
            assert flag in help_text

    def test_script_generates_metadata_body_sections(self):
        content = self.script.read_text()
        for section in (
            "## Metadata",
            "## References",
            "## Dependencies",
            "## Acceptance criteria",
            "## Definition of Ready",
            "## Definition of Done",
        ):
            assert section in content
        assert "Acceptance criteria are clear enough to verify" in content
        assert "Relevant checks, tests, or manual validation" in content

    def test_script_documents_missing_label_fallback(self):
        content = self.script.read_text()
        assert "label missing" in content.lower() or "missing label" in content.lower()

    def test_project_fields_written_to_body_and_synced(self):
        """PI-201: planning fields go in the body (so issue-validation.yml and
        the issue forms agree, and the issue is self-contained for agents) AND
        are mirrored to the project board."""
        content = self.script.read_text()
        metadata_block = content.split("## Metadata")[1].split("sync_project_fields")[0]
        assert "Priority: $PRIORITY" in metadata_block
        assert "Size: $SIZE" in metadata_block
        assert "Agent ready: $AGENT_READY" in metadata_block
        assert "Confidence: $CONFIDENCE" in metadata_block
        # ... and still mirrored to the board.
        assert "sync_project_fields" in content
        assert "updateProjectV2ItemFieldValue" in content

    def test_script_reports_missing_option_value(self):
        result = subprocess.run(
            [str(self.script), "feat", "Example", "--priority"],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 1
        assert "missing value for '--priority'" in result.stderr

    def test_script_rejects_invalid_agent_ready(self):
        # PI-691: --agent-ready is documented Yes|No; an invalid value must
        # fail up front, not surface later as a confusing project-field warning.
        result = subprocess.run(
            [str(self.script), "feat", "Example", "--agent-ready", "maybe"],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 1
        assert "invalid agent-ready 'maybe'" in result.stderr

    def test_parent_url_parsing_is_host_aware(self):
        # PI-691: --parent must accept GHES / *.ghe.com issue URLs, not only
        # github.com — but the URL host must match the active host (a
        # same-named repo on another host would link the wrong parent).
        content = self.script.read_text()
        assert "^https?://([^/]+)/([^/]+)/([^/]+)/issues/([0-9]+)$" in content
        assert "^https://github" not in content
        assert 'gh-host.sh"' in content

    @pytest.mark.skipif(shutil.which("gh") is None, reason="gh CLI not installed")
    def test_parent_url_from_wrong_host_fails_loudly(self):
        # PROJECT_INIT_HOST pins the active host without any network call, so
        # the mismatch check is deterministic and offline.
        result = subprocess.run(
            [
                str(self.script),
                "feat",
                "Example",
                "--parent",
                "https://ghes.example.com/acme/widgets/issues/7",
            ],
            capture_output=True,
            text=True,
            env={**os.environ, "PROJECT_INIT_HOST": "github.com"},
        )
        assert result.returncode == 1
        assert "does not match the active GitHub host" in result.stderr


class TestCreateIssueSkill:
    @pytest.fixture(autouse=True)
    def _scaffold(self, tmp_target: Path):
        self.target = tmp_target
        preset = fallback_preset()
        scaffold(tmp_target, preset, fallback_variables())

    def test_create_issue_skill_scaffolded(self):
        skill = self.target / ".agents" / "skills" / "create-issue" / "SKILL.md"
        content = skill.read_text()
        assert "priority" in content.lower()
        assert ".agents/scripts/create-issue.sh" in content
        assert "Definition of Ready/Done defaults" in content

    def test_skill_index_references_create_issue_skill(self):
        content = (self.target / ".agents" / "skills" / "index.md").read_text()
        assert "create-issue" in content

    def test_start_task_delegates_issue_creation_to_skill(self):
        content = (self.target / ".agents" / "skills" / "start-task" / "SKILL.md").read_text()
        assert "`create-issue` skill" in content, "must delegate to the create-issue skill"

    def test_nojira_pr_script_scaffolded(self):
        script = self.target / ".agents" / "scripts" / "create-pr-without-issue.sh"
        shim = script.read_text()
        assert script.stat().st_mode & 0o111, "create-pr-without-issue.sh must be executable"
        # Shim delegates to dag_workflow.py create-pr-nojira; the scopeless
        # conventional PR title and gh pr create call live in the Python module.
        assert "dag_workflow.py" in shim and "create-pr-nojira" in shim
        dag = (self.target / ".agents" / "hooks" / "dag_workflow.py").read_text()
        assert 'pr_title = f"{type_}: {title}"' in dag
        assert 'pr", "create"' in dag or "pr_create" in dag


def _denied(out: dict | None) -> bool:
    """True if the guard denied via the documented PreToolUse schema (PI-388)."""
    return bool(out) and out.get("hookSpecificOutput", {}).get("permissionDecision") == "deny"


def _deny_reason(out: dict | None) -> str:
    return (out or {}).get("hookSpecificOutput", {}).get("permissionDecisionReason", "")


class TestGitHubWorkflowHooks:
    @pytest.fixture(autouse=True)
    def _scaffold(self, tmp_target: Path):
        self.target = tmp_target
        preset = fallback_preset()
        scaffold(tmp_target, preset, fallback_variables())

    def _run_hook(self, name: str, command: str) -> dict[str, str] | None:
        hook = self.target / ".agents" / "hooks" / name
        payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
        result = subprocess.run(
            [str(hook)],
            input=payload,
            capture_output=True,
            text=True,
            check=True,
            cwd=self.target,
        )
        if not result.stdout.strip():
            return None
        return json.loads(result.stdout)

    def test_github_command_guard_blocks_raw_issue_create(self):
        out = self._run_hook("admission-github-command.sh", "gh issue create --title X")
        assert _denied(out)

    def test_github_command_guard_blocks_raw_pr_merge(self):
        out = self._run_hook("admission-github-command.sh", "gh pr merge 42 --squash")
        assert _denied(out)

    def test_github_command_guard_blocks_raw_pr_merge_auto(self):
        out = self._run_hook("admission-github-command.sh", "gh pr merge 42 --auto")
        assert _denied(out)

    def test_github_command_guard_blocks_gh_api_merge_with_flags(self):
        """PI-198: a `--method PUT` before the endpoint (the natural way to
        merge via gh api) must not bypass the merge guard."""
        out = self._run_hook(
            "admission-github-command.sh",
            "gh api --method PUT repos/o/r/pulls/42/merge",
        )
        assert _denied(out)

    def test_github_command_guard_blocks_gh_api_merge_with_jq_pipe(self):
        """PI-198 review: a pipe inside a quoted flag (e.g. `--jq '.a|.b'`) before
        the endpoint must not let a `gh api .../merge` slip past the guard."""
        out = self._run_hook(
            "admission-github-command.sh",
            "gh api --jq '.a|.b' --method PUT repos/o/r/pulls/42/merge",
        )
        assert _denied(out)

    def test_github_command_guard_blocks_raw_pr_create(self):
        out = self._run_hook(
            "admission-github-command.sh",
            'gh pr create --title "[PI-42][fix] Example" --body "Closes #42"',
        )
        assert _denied(out)
        assert "create-pr-without-issue.sh" in _deny_reason(out)

    def test_github_command_guard_blocks_raw_pr_ready(self):
        out = self._run_hook("admission-github-command.sh", "gh pr ready 42")
        assert _denied(out)

    def test_github_command_guard_blocks_raw_git_push(self):
        out = self._run_hook("admission-github-command.sh", "git push -u origin fix/PI-42-example")
        assert _denied(out)

    def test_github_command_guard_blocks_pr_checks_watch(self):
        out = self._run_hook("admission-github-command.sh", "gh pr checks 42 --watch")
        assert _denied(out)

    def test_github_command_guard_allows_monitor_pr_merge(self):
        out = self._run_hook(
            "admission-github-command.sh",
            ".agents/scripts/watch-pr.sh 42 --merge",
        )
        assert out is None

    def test_settings_wire_workflow_hooks(self):
        data = json.loads((self.target / ".agents" / "settings.json").read_text())
        pre_commands = [
            hook["command"] for group in data["hooks"]["PreToolUse"] for hook in group["hooks"]
        ]
        assert any("admission-github-command.sh" in command for command in pre_commands)
        assert "UserPromptSubmit" in data["hooks"]

    def test_monitor_pr_queries_review_decision_directly(self):
        content = (self.target / ".agents" / "scripts" / "watch-pr.sh").read_text()
        assert "reviewDecision" in content
        assert "_get_review_decision" in content
        assert "Waiting for reviewer" in content
        assert "could not fetch reviewDecision" in content
        # PI-714: the count is config-driven now, not a literal.
        assert 'MAX_REVIEW_CYCLES="${PI_REVIEW_CYCLES:-$(review_cycles)}"' in content
        assert "REVIEW_TIMEOUT=360" in content
        assert "--no-review" in content

    def test_github_workflow_skill_documents_nonzero_monitor_exit(self):
        content = (self.target / ".agents" / "skills" / "github-workflow" / "SKILL.md").read_text()
        assert "exits **1** for CI or merge failures" in content
        assert "Do not report a PR as merged unless the script exits 0" in content

    def test_monitor_pr_exits_nonzero_when_merge_fails(self, tmp_path: Path):
        fake_bin = tmp_path / "bin"
        fake_bin.mkdir()
        fake_gh = fake_bin / "gh"
        fake_gh.write_text(
            """#!/usr/bin/env bash
if [ "$1 $2" = "pr checks" ]; then
  echo '[{"name":"ci","state":"SUCCESS","bucket":"pass"}]'
  exit 0
fi
if [ "$1 $2" = "pr view" ]; then
  case "$*" in
    *reviewDecision*) echo 'APPROVED'; exit 0 ;;
    *mergeStateStatus*) echo 'CLEAN'; exit 0 ;;
    *url*) echo 'https://example.invalid/pr/42'; exit 0 ;;
  esac
fi
if [ "$1 $2" = "pr merge" ]; then
  echo 'merge failed from fake gh' >&2
  exit 7
fi
exit 2
""",
            encoding="utf-8",
        )
        fake_gh.chmod(0o755)

        script = self.target / ".agents" / "scripts" / "watch-pr.sh"
        env = {"PATH": f"{fake_bin}:{os.environ['PATH']}"}
        result = subprocess.run(
            [str(script), "42", "--merge"],
            capture_output=True,
            text=True,
            cwd=self.target,
            env=env,
        )

        assert result.returncode == 1
        assert "merge failed from fake gh" in result.stdout
        assert "ERROR: merge failed for PR #42" in result.stderr
        assert "Merged PR #42" not in result.stdout

    def _record_advisory(self) -> None:
        # --no-review force-merges with --admin, which hard enforcement (the
        # default for every profile, ADR-031) refuses; only an explicitly
        # recorded advisory posture keeps the path.
        cfg = self.target / ".agents" / "config.yaml"
        cfg.write_text(
            cfg.read_text().replace(
                "enforcement: hard", "enforcement: advisory\n  is_enforcement_lowered: true", 1
            )
        )

    def test_monitor_pr_no_review_is_refused_under_hard_enforcement(self, tmp_path: Path):
        fake_bin = tmp_path / "bin"
        fake_bin.mkdir()
        fake_gh = fake_bin / "gh"
        fake_gh.write_text(
            """#!/usr/bin/env bash
if [ "$1 $2" = "pr checks" ]; then
  echo '[{"name":"ci","state":"SUCCESS","bucket":"pass"}]'
  exit 0
fi
if [ "$1 $2" = "pr merge" ]; then
  echo "Merged PR #42"
  exit 0
fi
exit 2
""",
            encoding="utf-8",
        )
        fake_gh.chmod(0o755)
        script = self.target / ".agents" / "scripts" / "watch-pr.sh"
        result = subprocess.run(
            [str(script), "42", "--merge", "--no-review"],
            capture_output=True,
            text=True,
            cwd=self.target,
            env={**os.environ, "PATH": f"{fake_bin}:{os.environ['PATH']}"},
        )
        assert result.returncode == 1
        assert "admin-merge is refused under hard enforcement" in result.stderr
        assert "Merged PR #42" not in result.stdout

    def test_monitor_pr_no_review_skips_review_gate(self, tmp_path: Path):
        """--no-review merges after CI without waiting for reviewer (advisory only)."""
        self._record_advisory()
        fake_bin = tmp_path / "bin"
        fake_bin.mkdir()
        fake_gh = fake_bin / "gh"
        fake_gh.write_text(
            """#!/usr/bin/env bash
if [ "$1 $2" = "pr checks" ]; then
  echo '[{"name":"ci","state":"SUCCESS","bucket":"pass"}]'
  exit 0
fi
if [ "$1 $2" = "pr merge" ]; then
  echo "Merged PR #42"
  exit 0
fi
exit 2
""",
            encoding="utf-8",
        )
        fake_gh.chmod(0o755)

        script = self.target / ".agents" / "scripts" / "watch-pr.sh"
        env = {"PATH": f"{fake_bin}:{os.environ['PATH']}"}
        result = subprocess.run(
            [str(script), "42", "--merge", "--no-review"],
            capture_output=True,
            text=True,
            cwd=self.target,
            env={**os.environ, **env},
        )

        assert result.returncode == 0
        assert "--no-review" in result.stdout or "skipping review gate" in result.stdout
        assert "Merged PR #42" in result.stdout

    def test_monitor_pr_does_not_merge_while_checks_queued(self, tmp_path: Path):
        """#428: a just-queued GitHub Actions check reports state=QUEUED /
        bucket=pending. The CI-wait must keep polling — not break and merge
        before CI runs. With the only check perpetually QUEUED the fixed script
        stays in the wait loop (so it times out here); the old state-allowlist
        version counted QUEUED as settled, broke on the first poll, and merged
        within ~1s (returning before the timeout)."""
        fake_bin = tmp_path / "bin"
        fake_bin.mkdir()
        fake_gh = fake_bin / "gh"
        fake_gh.write_text(
            """#!/usr/bin/env bash
if [ "$1 $2" = "pr checks" ]; then
  echo '[{"name":"ci","state":"QUEUED","bucket":"pending"}]'
  exit 0
fi
if [ "$1 $2" = "pr merge" ]; then
  echo "MERGED PR #42"
  exit 0
fi
exit 2
""",
            encoding="utf-8",
        )
        fake_gh.chmod(0o755)

        script = self.target / ".agents" / "scripts" / "watch-pr.sh"
        env = {**os.environ, "PATH": f"{fake_bin}:{os.environ['PATH']}"}
        with pytest.raises(subprocess.TimeoutExpired) as exc:
            subprocess.run(
                [str(script), "42", "--merge", "--no-review"],
                capture_output=True,
                text=True,
                cwd=self.target,
                env=env,
                timeout=4,
            )
        # It must not have reached the merge while the check was still queued.
        assert "MERGED" not in (exc.value.stdout or "")

    def test_workflow_state_reminder_reads_prompt_stdin(self):
        hook = self.target / ".agents" / "hooks" / "workflow-state-reminder.sh"
        payload = json.dumps({"prompt": "please finish this PR"})
        result = subprocess.run(
            [str(hook)],
            input=payload,
            capture_output=True,
            text=True,
            check=True,
            cwd=self.target,
        )
        out = json.loads(result.stdout)
        # Canonical UserPromptSubmit shape: context nested under hookSpecificOutput.
        hso = out.get("hookSpecificOutput", {})
        assert hso.get("hookEventName") == "UserPromptSubmit"
        assert "additionalContext" in hso


class TestCommitMsgHookFormats:
    """ADR-006: commit-msg accepts conventional format, keeps legacy, rejects garbage."""

    @pytest.fixture(autouse=True)
    def _scaffold(self, tmp_target: Path):
        self.target = tmp_target
        preset = fallback_preset()
        scaffold(tmp_target, preset, fallback_variables())

    def _run_commit_msg(self, message: str) -> int:
        hook = self.target / ".github" / "hooks" / "commit-msg"
        msg_file = self.target / "COMMIT_EDITMSG"
        msg_file.write_text(message + "\n")
        result = subprocess.run(
            [str(hook), str(msg_file)],
            capture_output=True,
            text=True,
            cwd=self.target,
        )
        return result.returncode

    @pytest.mark.parametrize(
        "message",
        [
            "feat(PI-42): Add OAuth login",
            "fix(APP-99): Handle null pointer in auth",
            "chore: Bump dev dependency",
            "feat(PI-9)!: Drop python 3.10",
            "chore(WIDG-1): start work",  # #432: widened single-word repo key
            "chore(PROJ-1): start work",  # #432: PROJ fallback key
            "[PI-42][feat] Add OAuth login",  # legacy, accepted in transition
            "[nojira][fix] Fix typo",  # legacy, accepted in transition
            "Merge branch 'main' into feat/PI-1-x",
        ],
    )
    def test_accepts_valid_formats(self, message):
        assert self._run_commit_msg(message) == 0

    @pytest.mark.parametrize(
        "message",
        [
            "Add OAuth login",  # no type
            "feature(PI-42): wrong type word",
            "feat(pi-42): lowercase key",
            "feat(PI-42) Missing colon",
            "feat(PI-42):",  # no description
            "feat(W-1): one-char key",  # #432: 1-char key the fix prevents
        ],
    )
    def test_rejects_invalid_formats(self, message):
        assert self._run_commit_msg(message) != 0


class TestIssueValidationCanReachTheAPI:
    """The issue-validation job runs `gh` with no actions/checkout.

    It only needs the issue payload, not the tree — but `gh` falls back to
    reading the git remote to decide which repo it is talking to, and with no
    checkout there is no git repo. Every `gh issue edit` / `gh label create` in
    the job died with "failed to run git: fatal: not a git repository" and the
    job exited 1.

    It had NEVER passed. Measured across three scaffolded repos on 2026-08-02:
    2, 2 and 3 runs, zero successes between them. A gate with a 100% failure
    rate is one nobody reads, which is how it stayed broken.

    GH_REPO tells gh the repository directly and skips the git lookup — cheaper
    than adding a checkout purely to satisfy a remote lookup. Verified from a
    non-git directory: without it, `gh issue view` reproduces the exact CI
    error; with it, the call succeeds.
    """

    @pytest.fixture(autouse=True)
    def _scaffold(self, tmp_path: Path):
        scaffold(tmp_path, fallback_preset(), fallback_variables())
        self.wf = tmp_path / ".github" / "workflows" / "issue-validation.yml"

    def test_workflow_exists(self):
        assert self.wf.is_file(), "issue-validation workflow not scaffolded"

    def test_gh_can_resolve_the_repo_without_a_checkout(self):
        import yaml

        doc = yaml.safe_load(self.wf.read_text())
        job = next(iter(doc["jobs"].values()))
        checks_out = any("actions/checkout" in str(s.get("uses", "")) for s in job["steps"])
        step = next(s for s in job["steps"] if "gh " in str(s.get("run", "")))
        env = {**(job.get("env") or {}), **(step.get("env") or {})}
        assert checks_out or "GH_REPO" in env, (
            "the job runs gh with neither a checkout nor GH_REPO — gh will try to "
            "read a git remote that does not exist"
        )
        if "GH_REPO" in env:
            assert "github.repository" in env["GH_REPO"]
