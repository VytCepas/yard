"""PI-145: governance starter files — CODEOWNERS, CONTRIBUTING, SECURITY,
LICENSE picker, and the setup-github.sh --protect gate."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from project_init.scaffold import load_preset, scaffold
from tests.helpers import make_variables

_REPO_ROOT = Path(__file__).resolve().parents[3]
_SETUP_GITHUB = _REPO_ROOT / "templates/lifecycle/dot_agents/scripts/setup-github.sh"


def _scaffold(target: Path, **overrides: str) -> Path:
    scaffold(target, load_preset("obsidian-only"), make_variables(**overrides), strict=True)
    return target


class TestGovernanceFiles:
    @pytest.mark.parametrize("preset", ["obsidian-only", "obsidian-graphify"])
    def test_rendered_for_every_preset(self, tmp_path: Path, preset: str):
        """CODEOWNERS, CONTRIBUTING, SECURITY ship with every preset."""
        target = tmp_path / preset
        scaffold(target, load_preset(preset), make_variables(), strict=True)
        assert (target / ".github" / "CODEOWNERS").exists()
        assert (target / "CONTRIBUTING.md").exists()
        assert (target / "SECURITY.md").exists()

    def test_codeowners_renders_owner(self, tmp_path: Path):
        target = _scaffold(tmp_path / "p", project_owner="@acme/platform")
        content = (target / ".github" / "CODEOWNERS").read_text()
        assert "*       @acme/platform" in content

    @pytest.mark.parametrize(
        ("owner", "rendered"),
        [("acme", "@acme"), ("@acme", "@acme"), ("ops@example.com", "ops@example.com")],
    )
    def test_codeowners_owner_is_a_valid_handle(self, owner: str, rendered: str):
        # yard#1105: GitHub ignores a bare login, so the gate-weakening rows bound nobody.
        # Rendered from the template text through scaffold's own variable chokepoint.
        from project_init.scaffold import _render, normalized_variables

        tmpl = (_REPO_ROOT / "templates/base/dot_github/CODEOWNERS.tmpl").read_text()
        text = _render(tmpl, normalized_variables(make_variables(project_owner=owner)))
        owners = {
            ln.split()[-1] for ln in text.splitlines() if ln.strip() and not ln.startswith("#")
        }
        assert owners == {rendered}

    def test_upgrade_reads_a_bare_owner_record_as_a_handle(self, tmp_path: Path):
        import json

        from project_init.scaffold import _RECORD_MARKER
        from project_init.upgrade import read_scaffold_record

        config = tmp_path / ".agents" / "config.yaml"
        config.parent.mkdir(parents=True)
        variables = json.dumps(make_variables(project_owner="acme"))
        config.write_text(
            f"project:\n  name: p\n\n{_RECORD_MARKER}\nscaffold:\n  preset: obsidian-only\n"
            f"  variables: {variables}\n  manifest: {{}}\n"
        )
        assert read_scaffold_record(tmp_path)[1]["project_owner"] == "@acme"

    def test_scaffold_renders_a_bare_owner_as_a_handle(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        # The real scaffold() path over a templates tree holding only CODEOWNERS, so it
        # writes no .env.example (which this suite's sandbox cannot create).
        import project_init.scaffold as sc

        layer = tmp_path / "templates" / "base" / "dot_github"
        layer.mkdir(parents=True)
        shutil.copy(_REPO_ROOT / "templates/base/dot_github/CODEOWNERS.tmpl", layer)
        # CAPABILITIES.md is generated on every scaffold from the settings template.
        (tmp_path / "templates/base/dot_agents").mkdir()
        shutil.copy(
            _REPO_ROOT / "templates/base/dot_agents/settings.json.tmpl",
            tmp_path / "templates/base/dot_agents/settings.json.tmpl",
        )
        monkeypatch.setattr(sc, "_TEMPLATES_DIR", tmp_path / "templates")
        target = tmp_path / "p"
        scaffold(target, {"layers": ["base"]}, make_variables(project_owner="acme"))
        text = (target / ".github" / "CODEOWNERS").read_text()
        owners = {
            ln.split()[-1] for ln in text.splitlines() if ln.strip() and not ln.startswith("#")
        }
        assert owners == {"@acme"}

    def test_cli_variables_record_a_bare_owner_as_a_handle(self):
        from project_init.__main__ import ScaffoldInputs, _build_variables

        inputs = ScaffoldInputs(
            project_name="p",
            project_description="d",
            language="python",
            owner="acme",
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
        variables = _build_variables(load_preset("core"), inputs)
        assert (variables["project_owner"], variables["license_holder"]) == ("@acme", "acme")

    @pytest.mark.parametrize(
        ("owner", "handle"),
        [
            ("alice bob", "@alice @bob"),
            ("@org/t  ops@x.io", "@org/t ops@x.io"),
            ("alice,bob", "@alice @bob"),
            ("alice, @bob", "@alice @bob"),
        ],
    )
    def test_several_owners_each_get_a_handle(self, owner: str, handle: str):
        from project_init.scaffold import owner_handle

        assert owner_handle(owner) == handle

    def test_codeowners_without_owner_keeps_examples_only(self, tmp_path: Path):
        target = _scaffold(tmp_path / "p")
        content = (target / ".github" / "CODEOWNERS").read_text()
        assert "@your-org/backend" in content  # commented examples survive
        # No uncommented ownership line without an owner.
        active = [ln for ln in content.splitlines() if ln.strip() and not ln.startswith("#")]
        assert active == []

    def test_contributing_references_command_surface(self, tmp_path: Path):
        target = _scaffold(tmp_path / "p")
        content = (target / "CONTRIBUTING.md").read_text()
        assert "just --list" in content
        assert "install-hooks.sh" in content
        assert "type(KEY-N): description" in content
        assert "AGENTS.md" in content, "must match the canonical-instructions framing"

    def test_contributing_language_none_has_no_just(self, tmp_path: Path):
        target = _scaffold(
            tmp_path / "p",
            language="none",
            python="",
            justfile="",
            lint_command="",
            format_command="",
            test_command="",
        )
        content = (target / "CONTRIBUTING.md").read_text()
        assert "just --list" not in content
        assert "just setup" not in content

    def test_security_renders_contact(self, tmp_path: Path):
        target = _scaffold(tmp_path / "p", project_owner="@vyt")
        content = (target / "SECURITY.md").read_text()
        assert "@vyt" in content
        assert "private vulnerability reporting" in content


class TestLicensePicker:
    def test_no_license_by_default(self, tmp_path: Path):
        target = _scaffold(tmp_path / "p")
        assert not (target / "LICENSE").exists()

    @pytest.mark.parametrize(
        ("flag", "marker"),
        [
            ("license_mit", "MIT License"),
            ("license_apache", "Apache License"),
            ("license_proprietary", "All rights reserved"),
        ],
    )
    def test_each_license_renders_with_year_and_holder(
        self, tmp_path: Path, flag: str, marker: str
    ):
        target = _scaffold(
            tmp_path / flag,
            license_holder="ACME Corp",
            created_year="2026",
            **{flag: "true"},
        )
        content = (target / "LICENSE").read_text()
        assert marker in content
        assert "2026 ACME Corp" in content
        assert "{{" not in content

    def test_licenses_are_mutually_exclusive_blocks(self, tmp_path: Path):
        """Only the selected license text is rendered."""
        target = _scaffold(tmp_path / "p", license_mit="true")
        content = (target / "LICENSE").read_text()
        assert "Apache License" not in content
        assert "All rights reserved" not in content


class TestBranchProtectionBootstrap:
    def test_protection_is_not_gated_on_a_flag(self):
        # ADR-031: protection is the default; --protect is accepted but gates
        # nothing. The behaviour is exercised in tests/admission/integration/
        # test_strict_posture.py with a stubbed gh.
        script = _SETUP_GITHUB.read_text()
        assert "--protect" in script
        assert '"$PROTECT"' not in script
        assert "Skipping branch protection" not in script

    def test_protection_baseline_is_complete(self):
        """CI green + PR review + no force-push: the documented baseline."""
        script = _SETUP_GITHUB.read_text()
        assert "required_status_checks" in script
        assert "required_pull_request_reviews" in script
        assert '"allow_force_pushes": false' in script

    def test_protection_requires_generated_ci_checks(self):
        """The required contexts must use the bare check-run names GitHub reports
        (PI #555): the single "CI gate" job (which `needs:` the matrix + secret
        scan) plus the PR-format check. The old "CI / Lint and test" /
        "review/decision" contexts never matched a real check-run and left main
        permanently `blocked`."""
        script = _SETUP_GITHUB.read_text()
        assert '"CI gate"' in script
        assert '"Check PR title, branch, and linked issue"' in script
        # The un-matchable contexts that caused the deadlock must be gone.
        assert '"CI / Lint and test"' not in script
        assert '"review/decision"' not in script

    def test_protect_sets_squash_only_merge_policy(self):
        """--protect centralizes the repo merge policy (lifted from the removed
        setup_env_branches.sh, PR #330): squash-only + delete-branch-on-merge."""
        script = _SETUP_GITHUB.read_text()
        assert "allow_squash_merge=true" in script
        assert "allow_merge_commit=false" in script
        assert "allow_rebase_merge=false" in script
        assert "delete_branch_on_merge=true" in script


def test_superseded_adrs_note_adr_006():
    """PI-193: ADR-003/005's PR-title rule was superseded by ADR-006; their
    Status line must say so rather than read a bare 'Accepted'."""
    for name in ("0003-github-native-workflow.md", "0005-github-pr-board-workflow.md"):
        adr = (_REPO_ROOT / "docs" / "decisions" / name).read_text()
        status = next(
            (line for line in adr.splitlines() if line.startswith("**Status:**")),
            None,
        )
        assert status is not None, f"{name} has no **Status:** line"
        assert "ADR-006" in status, f"{name} status must note the ADR-006 supersession"
