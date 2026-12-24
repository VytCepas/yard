from __future__ import annotations

import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from project_init.scaffold import scaffold
from tests.helpers import fallback_preset, fallback_variables


def _run_hook(hook: Path, stdin: str = "", env: dict[str, str] | None = None):
    import shutil

    bash = shutil.which("bash") or "/bin/bash"
    return subprocess.run(
        [bash, str(hook)],
        input=stdin,
        capture_output=True,
        text=True,
        env=env if env is not None else os.environ.copy(),
    )


class TestHookExecutability:
    """PI-22: Shell hooks must be executable; Python hooks must not be."""

    @pytest.fixture(autouse=True)
    def _scaffold(self, tmp_target: Path):
        self.target = tmp_target
        preset = fallback_preset()
        variables = fallback_variables()
        scaffold(tmp_target, preset, variables)

    @pytest.mark.skipif(sys.platform == "win32", reason="executable bits don't work on Windows")
    def test_shell_hooks_are_executable(self):
        hooks_dir = self.target / ".agents" / "hooks"
        for sh in hooks_dir.glob("*.sh"):
            assert sh.stat().st_mode & 0o111, f"{sh.name} must be executable"

    @pytest.mark.skipif(sys.platform == "win32", reason="executable bits don't work on Windows")
    def test_python_hooks_are_not_executable(self):
        hooks_dir = self.target / ".agents" / "hooks"
        for py in hooks_dir.glob("*.py"):
            assert not (py.stat().st_mode & 0o111), (
                f"{py.name} should not be executable (invoked via python3)"
            )

    def test_hooks_readme_documents_convention(self):
        readme = self.target / ".agents" / "hooks" / "README.md"
        content = readme.read_text()
        assert "executable" in content.lower() or "executable bit" in content.lower()
        assert ".sh" in content or "Shell" in content


class TestSecurityEnforcementMigration:
    """ADR-007: custom safety hooks replaced by plugin + git/CI enforcement."""

    @pytest.fixture(autouse=True)
    def _scaffold(self, tmp_target: Path):
        self.target = tmp_target
        scaffold(tmp_target, fallback_preset(), fallback_variables())

    def test_legacy_safety_hooks_removed(self):
        hooks_dir = self.target / ".agents" / "hooks"
        assert not (hooks_dir / "secret-guard.py").exists()
        assert not (hooks_dir / "bash_safety_guard.sh").exists()

    def test_settings_drops_legacy_hook_references(self):
        content = (self.target / ".agents" / "settings.json").read_text()
        assert "secret-guard" not in content
        assert "bash_safety_guard" not in content

    def test_settings_enables_security_guidance_plugin(self):
        data = json.loads((self.target / ".agents" / "settings.json").read_text())
        assert data["enabledPlugins"]["security-guidance@claude-plugins-official"] is True
        marketplace = data["extraKnownMarketplaces"]["claude-plugins-official"]
        assert marketplace["source"] == {
            "source": "github",
            "repo": "anthropics/claude-plugins-official",
        }

    def test_dag_workflow_hooks_unchanged(self):
        """The genuinely custom workflow guards stay wired."""
        hooks_dir = self.target / ".agents" / "hooks"
        for name in (
            "admission-github-command.sh",
            "dag_workflow.py",
            "pre-commit-gate.sh",
            "post-edit-lint.sh",
            "workflow-state-reminder.sh",
        ):
            assert (hooks_dir / name).is_file(), f"{name} must survive ADR-007"

        data = json.loads((self.target / ".agents" / "settings.json").read_text())
        commands = [
            h["command"]
            for groups in data["hooks"].values()
            for group in groups
            for h in group["hooks"]
        ]
        for wired in (
            "admission-github-command.sh",
            "pre-commit-gate.sh",
            "post-edit-lint.sh",
            "workflow-state-reminder.sh",
        ):
            assert any(wired in c for c in commands), f"{wired} must stay wired"


class TestGitleaksPreCommitHook:
    """ADR-007: secret scanning is a git pre-commit hook, fail-closed locally."""

    @pytest.fixture(autouse=True)
    def _scaffold(self, tmp_target: Path):
        self.target = tmp_target
        scaffold(tmp_target, fallback_preset(), fallback_variables())
        self.hook = self.target / ".github" / "hooks" / "pre-commit"

    def test_hook_exists_and_executable(self):
        assert self.hook.is_file()
        assert self.hook.stat().st_mode & 0o111

    def test_hook_scans_staged_changes(self):
        content = self.hook.read_text()
        assert 'exec "$_gitleaks" git --pre-commit --staged' in content

    def test_fails_closed_when_gitleaks_missing(self, tmp_path: Path):
        """Without gitleaks the commit is refused: CI only sees it after the push."""
        empty_bin = tmp_path / "bin"
        empty_bin.mkdir()
        # The hook also searches fixed install places; move them off this machine.
        hook = tmp_path / "pre-commit"
        text = self.hook.read_text()
        text = text.replace("/opt/homebrew/bin/", f"{empty_bin}/")
        hook.write_text(text.replace("/usr/local/bin/", f"{empty_bin}/"))
        env = {"PATH": str(empty_bin), "HOME": str(tmp_path)}
        result = _run_hook(hook, env=env)
        assert result.returncode == 1
        assert "gitleaks is not installed" in result.stderr

    def test_invokes_gitleaks_and_propagates_findings_exit(self, tmp_path: Path):
        """With gitleaks on PATH the hook delegates and propagates its exit code."""
        fake_bin = tmp_path / "bin"
        fake_bin.mkdir()
        log = tmp_path / "args.log"
        fake = fake_bin / "gitleaks"
        fake.write_text(f'#!/bin/bash\necho "$@" > "{log}"\nexit 1\n')
        fake.chmod(fake.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

        # Neutralize the hook's stage-1 `just lint` gate, same reason and same
        # stub as TestPrePushLifecycleGate: the hook resolves REPO_ROOT from the
        # CWD, which under pytest is THIS repo, so a real `just` on PATH lints
        # project-init itself. When project-init's own lint was red the hook
        # exited 1 at stage 1, never reached gitleaks, and this test failed as
        # `FileNotFoundError: args.log` — a message that names neither the gate
        # nor the file that was actually unformatted. Only gitleaks delegation is
        # under test here; the lint gate's own behaviour is not.
        stub_bin = tmp_path / "stub-bin"
        stub_bin.mkdir(exist_ok=True)
        stub = stub_bin / "just"
        stub.write_text("#!/bin/sh\nexit 1\n")
        stub.chmod(0o755)

        env = os.environ.copy()
        env["PATH"] = f"{fake_bin}:{stub_bin}:{env['PATH']}"
        result = _run_hook(self.hook, env=env)
        assert result.returncode == 1, "findings exit code must abort the commit"
        assert log.exists(), "hook exited without invoking gitleaks; stderr:\n" + result.stderr
        assert log.read_text().startswith("git --pre-commit --staged --redact ")


class TestPrePushLifecycleGate:
    """ADR-007: pre-push enforces branch naming with the same rule as dag_workflow.py."""

    @pytest.fixture(autouse=True)
    def _scaffold(self, tmp_target: Path, tmp_path: Path):
        self.target = tmp_target
        scaffold(tmp_target, fallback_preset(), fallback_variables())
        self.hook = self.target / ".github" / "hooks" / "pre-push"
        # Neutralize the hook's `just lint` gate: the hook runs from
        # pytest's cwd (this repo), so with a real `just` on PATH and a CLEAN
        # worktree the gate would run THIS repo's suite — which re-runs this test,
        # recursively, forever (PI-649 discovery; only the branch-naming rules
        # are under test here). A stub `just` that exits nonzero makes the
        # gate's `just --show lint` probe fail → deterministic fail-open.
        stub_bin = tmp_path / "stub-bin"
        stub_bin.mkdir(exist_ok=True)
        stub = stub_bin / "just"
        stub.write_text("#!/bin/sh\nexit 1\n")
        stub.chmod(0o755)
        self._gate_env = os.environ.copy()
        self._gate_env["PATH"] = f"{stub_bin}:{self._gate_env['PATH']}"

    SHA = "a" * 40
    ZERO = "0" * 40

    def _push(self, remote_ref: str, local_sha: str | None = None):
        line = f"refs/heads/x {local_sha or self.SHA} {remote_ref} {self.ZERO}\n"
        return _run_hook(self.hook, stdin=line, env=self._gate_env)

    def test_blocks_push_to_main(self):
        result = self._push("refs/heads/main")
        assert result.returncode == 1
        assert "not allowed" in result.stdout

    def test_blocks_push_to_master(self):
        assert self._push("refs/heads/master").returncode == 1

    def test_allows_issue_branch(self):
        assert self._push("refs/heads/feat/PI-42-add-oauth-login").returncode == 0

    def test_allows_nojira_branch(self):
        assert self._push("refs/heads/chore/nojira-bump-dev-dependency").returncode == 0

    def test_blocks_unconventional_branch_name(self):
        result = self._push("refs/heads/wip-stuff")
        assert result.returncode == 1
        assert "naming convention" in result.stdout

    def test_allows_deleting_misnamed_branch(self):
        result = self._push("refs/heads/wip-stuff", local_sha=self.ZERO)
        assert result.returncode == 0

    def test_allows_tags(self):
        line = f"refs/tags/v1.0.0 {self.SHA} refs/tags/v1.0.0 {self.ZERO}\n"
        assert _run_hook(self.hook, stdin=line).returncode == 0


class TestPrePushGatePushSkip:
    """harbor#1411: a pass `gate-push` recorded for this exact push skips the lint gate, and only it.

    The stub `just` writes the recipe it was asked for, so these also prove the hook
    runs `lint` and not the tests (yard#1149).
    """

    SHA = "a" * 40
    ZERO = "0" * 40

    @pytest.fixture(autouse=True)
    def _scaffold(self, tmp_target: Path, tmp_path: Path):
        self.target = tmp_target
        scaffold(tmp_target, fallback_preset(), fallback_variables())
        self.hook = self.target / ".github" / "hooks" / "pre-push"
        self.ran, self.seen = tmp_path / "recipe-ran", tmp_path / "gate-push-saw"
        self.bin = tmp_path / "stub-bin"
        self.bin.mkdir()
        just = self.bin / "just"
        just.write_text(f'#!/bin/sh\n[ "$1" = --show ] && exit 0\necho "$*" > "{self.ran}"\n')
        just.chmod(0o755)

    def _gate_push(self, answer: int) -> None:
        stub = self.bin / "gate-push"
        stub.write_text(f'#!/bin/sh\n{{ echo "$*"; cat; }} > "{self.seen}"\nexit {answer}\n')
        stub.chmod(0o755)

    def _push(self, remote_ref: str = "refs/heads/feat/PI-42-x"):
        import shutil

        env = {**os.environ, "PATH": f"{self.bin}{os.pathsep}/usr/bin{os.pathsep}/bin"}
        return subprocess.run(
            [shutil.which("bash") or "/bin/bash", str(self.hook), "origin", "url"],
            input=f"refs/heads/x {self.SHA} {remote_ref} {self.ZERO}\n",
            capture_output=True,
            text=True,
            cwd=self.target,
            env=env,
        )

    def test_a_recorded_pass_skips_the_lint_gate(self):
        self._gate_push(0)
        result = self._push()
        assert result.returncode == 0, result.stdout + result.stderr
        assert not self.ran.exists()
        assert (
            self.seen.read_text()
            == f"check origin url\nrefs/heads/x {self.SHA} refs/heads/feat/PI-42-x {self.ZERO}\n"
        )

    def test_no_pass_runs_lint(self):
        self._gate_push(1)
        assert self._push().returncode == 0
        assert self.ran.read_text() == "lint\n"

    def test_no_gate_push_runs_lint_not_the_tests(self):
        assert self._push().returncode == 0
        assert self.ran.read_text() == "lint\n"

    def test_a_pass_never_skips_the_branch_rules(self):
        self._gate_push(0)
        result = self._push("refs/heads/main")
        assert result.returncode == 1
        assert "not allowed" in result.stdout

    def test_the_recipe_is_declared_in_the_check_set(self):
        assert "# gate-push: cmd just --show lint" in self.hook.read_text()


class TestInstallHooks:
    """install-hooks.sh wires all git-level enforcement into .git/hooks."""

    def test_installs_all_enforcement_hooks(self, tmp_target: Path):
        scaffold(tmp_target, fallback_preset(), fallback_variables())
        subprocess.run(["git", "init", "-q"], cwd=tmp_target, check=True, capture_output=True)
        result = subprocess.run(
            ["bash", str(tmp_target / ".agents" / "scripts" / "install-hooks.sh")],
            cwd=tmp_target,
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, result.stderr
        for name in ("pre-commit", "commit-msg", "pre-push"):
            installed = tmp_target / ".git" / "hooks" / name
            assert installed.is_file(), f"{name} not installed"
            assert installed.stat().st_mode & 0o111, f"{name} not executable"

    def test_symlinked_destination_is_replaced_not_clobbered(self, tmp_target: Path):
        """PI-204: when .git/hooks/<hook> is a symlink (e.g. a hooks manager),
        install must replace the link, not write through to its referent."""
        scaffold(tmp_target, fallback_preset(), fallback_variables())
        subprocess.run(["git", "init", "-q"], cwd=tmp_target, check=True, capture_output=True)
        referent = tmp_target / "shared-pre-commit"
        referent.write_text("USER SHARED HOOK - DO NOT CLOBBER\n")
        dst = tmp_target / ".git" / "hooks" / "pre-commit"
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.symlink_to(referent)

        script = str(tmp_target / ".agents" / "scripts" / "install-hooks.sh")
        plain = subprocess.run(
            ["bash", script], cwd=tmp_target, capture_output=True, text=True, check=False
        )
        assert plain.returncode == 0 and dst.is_symlink(), "no --force: the link stays (#1154)"
        result = subprocess.run(
            ["bash", script, "--force"], cwd=tmp_target, capture_output=True, text=True, check=False
        )
        assert result.returncode == 0, result.stderr
        # The user's shared file must be untouched ...
        assert referent.read_text() == "USER SHARED HOOK - DO NOT CLOBBER\n"
        # ... and the destination is now a real file (the project's hook).
        assert dst.is_file() and not dst.is_symlink()


class TestCiSecretScanMirror:
    """ADR-007: the gitleaks scan is mirrored as a hard gate in scaffolded CI."""

    @pytest.fixture(autouse=True)
    def _scaffold(self, tmp_target: Path):
        self.target = tmp_target
        scaffold(tmp_target, fallback_preset(), fallback_variables())
        self.ci = (self.target / ".github" / "workflows" / "ci.yml").read_text()

    def _scan_job(self) -> str:
        """The secret-scan job's text, with both delimiters asserted.

        PR #940 review: chained ``split(...)[1]`` raised IndexError when either
        delimiter moved, so every test in this class failed with a traceback
        about list indices instead of "the job is gone" — and pytest does not
        guarantee that the one test naming the job runs first. The delimiters are
        a real dependency on the template's shape; asserting them makes that
        dependency the failure message.
        """
        assert "secret-scan:" in self.ci, "no secret-scan job in the scaffolded CI"
        after = self.ci.split("secret-scan:", 1)[1]
        assert "\n  semgrep:" in after, (
            "the semgrep job no longer follows secret-scan — this helper's end "
            "delimiter is stale, so every assertion below is reading the wrong text"
        )
        return after.split("\n  semgrep:", 1)[0]

    def _scan_code(self) -> str:
        """The scan job with comment-only lines removed.

        The absence assertions below have to read CODE, not prose: the step's
        header explains at length why gitleaks-action and GITLEAKS_LICENSE were
        dropped, so a plain substring check on the raw job fails on its own
        rationale. Naming the reason is the point of the comment; a test that
        punishes it would get the comment deleted instead of the check fixed.
        """
        return "\n".join(
            ln for ln in self._scan_job().splitlines() if not ln.lstrip().startswith("#")
        )

    def test_secret_scan_job_present(self):
        assert "secret-scan:" in self.ci
        assert "gitleaks git --redact --no-banner --verbose" in self._scan_job()

    def test_the_licensed_action_is_gone(self):
        """PI-933: gitleaks-action refuses to run on an ORGANISATION-owned repo
        without GITLEAKS_LICENSE, so every org scaffold was born with a
        permanently red secret-scan — and it fails WITHOUT SCANNING, so the one
        gate whose redness is least affordable was both red and useless. Both
        directions are asserted: the licensed action absent, and the binary's
        scan command present above. Checking only the first would pass a job
        that scans nothing at all.
        """
        code = self._scan_code()
        assert "gitleaks-action" not in code
        assert "GITLEAKS_LICENSE" not in code

    def test_scans_full_history(self):
        assert "fetch-depth: 0" in self.ci

    def test_download_is_checksum_verified(self):
        """Replacing a SHA-pinned action with a curl is a supply-chain downgrade
        unless the bytes are checked before they are executed."""
        code = self._scan_code()
        # MEASURED, NOT NAMED. A first cut asserted `"checksums.txt" in scan`
        # and stayed GREEN when the download of that file was deleted, because
        # the name survived in the grep that consumes it. Assert the FETCH.
        assert re.search(r"curl\b[^\n]*checksums\.txt", code)
        assert re.search(r"(sha256sum|shasum -a 256) -c", code)
        # The verify must precede the extract, or it guards nothing.
        assert code.index("-c expected.sha256") < code.index("tar -xzf")
        # The line whose checksum is verified must be selected by EQUALITY, not
        # by a grep pattern — an asset name is full of dots, and grep reads every
        # one of them as "any character" (PR #940 review).
        assert "$2 == a" in code
        # ...and selecting nothing must fail, or the verifier gets an empty file
        # and reports success on no input.
        assert "exit !found" in code

    def test_version_is_pinned_and_renovate_can_see_it(self):
        """A pinned scanner with no update path rots silently, which is worse
        than an unpinned one. Renovate has no built-in manager for a version
        literal in a shell step, so the marker comment is load-bearing —
        renovate.json's customManagers entry keys on exactly this shape.
        """
        scan = self._scan_job()
        assert re.search(r"GITLEAKS_VERSION:\s*\d+\.\d+\.\d+", scan)
        assert "# renovate: datasource=github-releases depName=gitleaks/gitleaks" in scan

    def test_os_and_arch_come_from_the_runner(self):
        """`runs-on` is overridable through vars.CI_RUNS_ON and the runner that
        found the TMPDIR bug below was self-hosted macOS, so a hardcoded
        linux_x64 asset would 404 there and the security gate would fail for a
        reason that has nothing to do with secrets.
        """
        code = self._scan_code()
        # Same lesson as the checksum assertion: a first cut looked for
        # `$RUNNER_OS` anywhere and stayed GREEN when the dispatch was replaced
        # by a hardcoded `case "linux" in`, because the variable survived in the
        # unsupported-value error message. Assert the DISPATCH, and that the
        # asset name is built from what it produced.
        assert 'case "$RUNNER_OS" in' in code
        assert 'case "$RUNNER_ARCH" in' in code
        assert "${os}_${arch}" in code

    def test_download_path_is_per_job_temp(self):
        """gitleaks-action downloaded to a fixed $TMPDIR/gitleaks.tmp, refused to
        overwrite it, and never cleaned up. Hosted runners hid that because the
        machine is thrown away; on a self-hosted runner $TMPDIR persists and the
        first GREEN run made every later run die at install, so the repo stopped
        being secret-scanned while the job just looked flaky. Measured on
        VytCepas/gtm: green 2026-08-01T20:43:55, red 88s later, red for two days.
        RUNNER_TEMP is emptied per job on both runner kinds, so the download path
        is fresh by construction rather than by anybody remembering. PI-933
        retires the action, and this assertion moves with it: the binary is
        downloaded and extracted under $RUNNER_TEMP for the same reason.
        """
        scan = self._scan_job()
        assert 'cd "$RUNNER_TEMP"' in scan

    def test_job_rendered_outside_language_conditionals(self, tmp_path: Path):
        """secret-scan must survive a non-python scaffold too."""
        target = tmp_path / "node-proj"
        target.mkdir()
        scaffold(
            target,
            fallback_preset(),
            fallback_variables(language="node", python="", node="true"),
        )
        ci = (target / ".github" / "workflows" / "ci.yml").read_text()
        assert "secret-scan:" in ci


class TestShellLineEndings:
    """Regression: shell hook scripts must be LF-only.

    Codex evaluation 2026-04-25 caught templates/base/dot_agents/hooks/
    shell scripts shipping with CRLF endings, which made
    `/usr/bin/env: 'bash\\r': No such file or directory` on Unix.
    """

    def test_no_crlf_in_shell_templates(self):
        repo_root = Path(__file__).resolve().parents[3]
        offenders: list[str] = []
        for sh in repo_root.glob("**/*.sh"):
            # Skip generated venv / build dirs.
            if any(part in {".venv", "build", "dist", "node_modules"} for part in sh.parts):
                continue
            data = sh.read_bytes()
            if b"\r\n" in data:
                offenders.append(str(sh.relative_to(repo_root)))
        assert not offenders, "Shell scripts with CRLF line endings:\n  " + "\n  ".join(offenders)
