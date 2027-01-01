from __future__ import annotations

from pathlib import Path

import pytest


class TestCLI:
    def test_non_interactive_auto(self, tmp_target: Path):
        from project_init.__main__ import main

        rc = main(
            [
                str(tmp_target),
                "--non-interactive",
                "--preset",
                "auto",
                "--name",
                "cli-test",
                "--description",
                "testing cli",
                "--language",
                "python",
            ]
        )
        assert rc == 0
        assert (tmp_target / ".agents" / "config.yaml").is_file()

    def test_interactive_abort_at_prompt_leaves_no_dir(self, tmp_path: Path, monkeypatch, capsys):
        """PI-199: a Ctrl-C (or error) at an interactive prompt must not leave an
        empty target dir behind — input is gathered before the dir exists. The
        top-level handler now turns it into a clean exit 130, not a traceback
        (2026-07 review)."""
        from project_init import __main__

        target = tmp_path / "aborted-proj"

        def boom(**_kw):
            raise KeyboardInterrupt

        monkeypatch.setattr(__main__, "_gather_inputs_interactive", boom)
        # Interactive (no --non-interactive); --preset skips the preset prompt.
        rc = __main__.main([str(target), "--preset", "auto"])
        assert rc == 130
        assert "aborted" in capsys.readouterr().err
        assert not target.exists()

    def test_non_interactive_requires_flags(self):
        from project_init.__main__ import main

        with pytest.raises(SystemExit):
            main(["--non-interactive"])

    def test_non_interactive_empty_flag_named_as_empty_not_missing(self, tmp_path, capsys):
        """2026-07 QA: --name "" was passed, so the error must say it's empty,
        not tell the user to pass a flag they already passed."""
        from project_init.__main__ import main

        with pytest.raises(SystemExit) as exc:
            main(
                [
                    str(tmp_path / "p"),
                    "--non-interactive",
                    "--preset",
                    "core",
                    "--name",
                    "",
                    "--description",
                    "d",
                ]
            )
        assert exc.value.code == 2
        err = capsys.readouterr().err
        assert "must not be empty: --name" in err
        assert "requires" not in err

    def test_bare_subcommand_word_as_target_rejected(self, capsys):
        """2026-07 QA: 'project-init --flags upgrade' is a mis-ordered subcommand,
        not a scaffold into ./upgrade — reject with the ./upgrade path-form hint."""
        from project_init.__main__ import main

        with pytest.raises(SystemExit) as exc:
            main(
                [
                    "--non-interactive",
                    "--preset",
                    "core",
                    "--name",
                    "p",
                    "--description",
                    "d",
                    "upgrade",
                ]
            )
        assert exc.value.code == 2
        assert "./upgrade" in capsys.readouterr().err

    def test_summary_notes_missing_git_repo(self, tmp_target: Path, capsys):
        """2026-07 QA: the emitted hooks/workflows assume git — a non-git target
        gets a next-step note, and stdout stays quiet about it in --json mode."""
        from project_init.__main__ import main

        rc = main(
            [
                str(tmp_target),
                "--non-interactive",
                "--preset",
                "core",
                "--name",
                "p",
                "--description",
                "d",
            ]
        )
        assert rc == 0
        assert "not a git repository" in capsys.readouterr().out

    def test_no_stdout_preamble_on_validation_failure(self, tmp_path, capsys):
        """2026-07 QA: a failing run must emit nothing on stdout — the profile
        notice is success output, printed only after validation passes."""
        from project_init.__main__ import main

        with pytest.raises(SystemExit):
            main(
                [
                    str(tmp_path / "p"),
                    "--non-interactive",
                    "--preset",
                    "core",
                    "--name",
                    'bad"name',
                    "--description",
                    "d",
                ]
            )
        captured = capsys.readouterr()
        assert captured.out == ""
        assert "must not contain" in captured.err

    def test_target_is_existing_file_rejected_cleanly(self, tmp_path: Path):
        """A target that exists as a file must fail with a clean parser error,
        not an uncaught FileExistsError from mkdir(exist_ok=True) (e2e sweep)."""
        from project_init.__main__ import main

        target = tmp_path / "afile"
        target.write_text("x")
        with pytest.raises(SystemExit) as exc:
            main(
                [
                    str(target),
                    "--non-interactive",
                    "--name",
                    "p",
                    "--description",
                    "d",
                    "--language",
                    "python",
                    "--preset",
                    "core",
                ]
            )
        assert exc.value.code == 2  # argparse parser.error exit code

    @pytest.mark.parametrize(
        "bad_name",
        [
            'ev"il',
            "C:\\projects\\foo",
            "line\nbreak",
            "del\x7fchar",
            "c1\x80here",
            "c1\x9fhere",
            "nel\x85here",
            "lsep\u2028here",
            "psep\u2029here",
        ],
        ids=[
            "double-quote",
            "backslash",
            "newline",
            "del-0x7f",
            "c1-0x80",
            "c1-0x9f",
            "nel-0x85",
            "line-sep-2028",
            "para-sep-2029",
        ],
    )
    def test_yaml_breaking_name_rejected(self, tmp_path: Path, bad_name: str):
        """Quotes/backslashes/newlines/control chars (incl. DEL) in name/desc/owner
        are rejected — each would corrupt config.yaml's double-quoted YAML value
        (e2e sweep + Codex/Copilot review)."""
        from project_init.__main__ import main

        with pytest.raises(SystemExit) as exc:
            main(
                [
                    str(tmp_path / "p"),
                    "--non-interactive",
                    "--name",
                    bad_name,
                    "--description",
                    "d",
                    "--language",
                    "python",
                    "--preset",
                    "core",
                ]
            )
        assert exc.value.code == 2
        assert not (tmp_path / "p").exists()  # rejected before creating the dir

    def test_non_utf8_existing_config_rejected_before_writes(self, tmp_path: Path):
        """A pre-existing non-UTF-8 .agents/config.yaml is rejected up front, with
        nothing written — not a late crash after partial scaffold (PI-535)."""
        from project_init.__main__ import main

        target = tmp_path / "p"
        (target / ".agents").mkdir(parents=True)
        (target / ".agents" / "config.yaml").write_bytes(b"\xff\xfe not utf-8 \x80")

        with pytest.raises(SystemExit) as exc:
            main(
                [
                    str(target),
                    "--non-interactive",
                    "--name",
                    "x",
                    "--description",
                    "d",
                    "--language",
                    "python",
                    "--preset",
                    "core",
                ]
            )
        assert exc.value.code == 2
        # Aborted cleanly: no scaffold artifacts written alongside the bad config.
        assert not (target / "AGENTS.md").exists()
        assert not (target / ".agents" / "settings.json").exists()

    @pytest.mark.parametrize("blank", ["   ", "\t", " \t "], ids=["spaces", "tab", "mixed"])
    def test_whitespace_only_name_rejected(self, tmp_path: Path, blank: str):
        """PI-537 #8: a whitespace-only name is truthy so it slips past the
        `if not args.name` check — it must be rejected, not rendered as blanks."""
        from project_init.__main__ import main

        with pytest.raises(SystemExit) as exc:
            main(
                [
                    str(tmp_path / "p"),
                    "--non-interactive",
                    "--name",
                    blank,
                    "--description",
                    "d",
                    "--language",
                    "python",
                    "--preset",
                    "core",
                ]
            )
        assert exc.value.code == 2
        assert not (tmp_path / "p").exists()

    def test_readonly_target_reports_clean_error(self, tmp_path: Path, capsys):
        """PI-537 #7: a write into a read-only target surfaces a clean error, not
        a raw PermissionError traceback."""
        import os

        if hasattr(os, "geteuid") and os.geteuid() == 0:
            pytest.skip("root bypasses file permissions")
        from project_init.__main__ import main

        target = tmp_path / "ro"
        target.mkdir()
        target.chmod(0o555)
        try:
            rc = main(
                [
                    str(target),
                    "--non-interactive",
                    "--name",
                    "x",
                    "--description",
                    "y",
                    "--language",
                    "python",
                    "--preset",
                    "core",
                ]
            )
        finally:
            target.chmod(0o755)  # restore so tmp cleanup can remove it
        assert rc == 1
        err = capsys.readouterr().err
        assert "scaffolding into" in err and "failed" in err
        assert str(target) in err
        assert "Traceback" not in err

    def test_apostrophe_in_name_allowed(self, tmp_path: Path):
        """Single quotes are safe in double-quoted YAML — must NOT be rejected."""
        from project_init.__main__ import main

        target = tmp_path / "p"
        rc = main(
            [
                str(target),
                "--non-interactive",
                "--name",
                "Vy's tool",
                "--description",
                "A 'fast' one",
                "--language",
                "python",
                "--preset",
                "core",
            ]
        )
        assert rc == 0
        assert "Vy's tool" in (target / ".agents" / "config.yaml").read_text()

    def test_valid_unicode_name_yields_strict_yaml_parseable_config(self, tmp_path: Path):
        """The positive half of the YAML-safety contract (PI-806): an accepted
        name with ordinary non-ASCII (accents, CJK, emoji) must produce a
        config.yaml that a STRICT YAML parser reads back — the same oracle the
        descriptor contract + orchestrator use. Guards against over-rejecting
        while the C1-control fix (0x80-0x9F) tightens the gate."""
        import yaml

        from project_init.__main__ import main

        target = tmp_path / "p"
        rc = main(
            [
                str(target),
                "--non-interactive",
                "--name",
                "café-世界-🎉",
                "--description",
                "a café tool",
                "--language",
                "python",
                "--preset",
                "core",
            ]
        )
        assert rc == 0
        loaded = yaml.safe_load((target / ".agents" / "config.yaml").read_text(encoding="utf-8"))
        assert isinstance(loaded, dict)
        assert loaded["project"]["name"] == "café-世界-🎉"
        assert loaded["project"]["description"] == "a café tool"

    def test_target_mkdir_oserror_reported_cleanly(self, tmp_path: Path, monkeypatch):
        """A mkdir OSError (e.g. PermissionError on a read-only parent) must surface
        as a clean parser error, not an uncaught traceback (e2e sweep)."""
        from project_init import __main__
        from project_init.__main__ import main

        def boom(*_a, **_k):
            raise PermissionError(13, "Permission denied")

        monkeypatch.setattr(__main__.Path, "mkdir", boom)
        with pytest.raises(SystemExit) as exc:
            main(
                [
                    str(tmp_path / "sub"),
                    "--non-interactive",
                    "--name",
                    "p",
                    "--description",
                    "d",
                    "--language",
                    "python",
                    "--preset",
                    "core",
                ]
            )
        assert exc.value.code == 2


class TestCLIGovernanceFlags:
    """PI-145: --license and --owner render governance files."""

    def _run(self, target: Path, *extra: str) -> int:
        from project_init.__main__ import main

        return main(
            [
                str(target),
                "--non-interactive",
                "--preset",
                "auto",
                "--name",
                "gov-cli",
                "--description",
                "test",
                "--language",
                "python",
                *extra,
            ]
        )

    def test_license_and_owner_render(self, tmp_path: Path):
        from datetime import date

        target = tmp_path / "p"
        assert self._run(target, "--license", "mit", "--owner", "@acme/core") == 0
        license_text = (target / "LICENSE").read_text()
        assert "MIT License" in license_text
        # PI-181: the LICENSE copyright holder drops the GitHub-handle "@" ...
        assert f"{date.today().year} acme/core" in license_text
        assert "@acme/core" not in license_text
        # ... while CODEOWNERS keeps it (required syntax).
        assert "*       @acme/core" in (target / ".github" / "CODEOWNERS").read_text()

    def test_no_license_flag_renders_no_file(self, tmp_path: Path):
        target = tmp_path / "p"
        assert self._run(target) == 0
        assert not (target / "LICENSE").exists()
        assert (target / "CONTRIBUTING.md").exists()

    def test_invalid_license_is_rejected(self, tmp_path: Path):
        with pytest.raises(SystemExit):
            self._run(tmp_path / "p", "--license", "gpl-3.0")

    def test_license_holder_falls_back_to_project_name(self, tmp_path: Path):
        target = tmp_path / "p"
        assert self._run(target, "--license", "proprietary") == 0
        assert "gov-cli. All rights reserved." in (target / "LICENSE").read_text()


class TestCLIOverlayFlags:
    """PI-140/PI-146: opt-in overlay flags render their files; defaults stay off."""

    def _run(self, target: Path, *extra: str) -> int:
        from project_init.__main__ import main

        return main(
            [
                str(target),
                "--non-interactive",
                "--preset",
                "auto",
                "--name",
                "overlay-cli",
                "--description",
                "test",
                "--language",
                "python",
                *extra,
            ]
        )

    def test_all_overlays_render(self, tmp_path: Path):
        target = tmp_path / "p"
        assert self._run(target, "--mise", "--vscode", "--devcontainer") == 0
        assert (target / "mise.toml").exists()
        assert (target / ".vscode" / "settings.json").exists()
        assert (target / ".devcontainer" / "devcontainer.json").exists()

    def test_default_scaffold_unchanged(self, tmp_path: Path):
        target = tmp_path / "p"
        assert self._run(target) == 0
        assert not (target / "mise.toml").exists()
        assert not (target / ".vscode").exists()
        assert not (target / ".devcontainer").exists()
        assert (target / ".env.example").exists(), "env pattern is always scaffolded"

    def test_agents_flag_renders_overlays(self, tmp_path: Path):
        target = tmp_path / "p"
        assert self._run(target, "--agents", "codex,ollama") == 0
        assert (target / ".agents" / "skills" / "github-workflow" / "SKILL.md").is_file()
        assert (target / ".codex" / "hooks.json").is_file()
        assert (target / ".agents" / "hooks" / "admission_agent_adapter.py").is_file()

    def test_agents_default_is_claude_only(self, tmp_path: Path):
        target = tmp_path / "p"
        assert self._run(target) == 0
        assert not (target / ".codex").exists()
        assert not (target / ".agents" / "hooks" / "admission_agent_adapter.py").exists()

    def test_unknown_agent_rejected(self, tmp_path: Path):
        with pytest.raises(SystemExit):
            self._run(tmp_path / "p", "--agents", "claude,windsurf")

    def test_upgrade_re_renders_agent_overlays(self, tmp_path: Path):
        """The recorded agents list restores overlay layers on re-render —
        a codex-scaffolded project upgrades drift-free."""
        from project_init.__main__ import main

        target = tmp_path / "p"
        assert self._run(target, "--agents", "codex") == 0
        assert main(["upgrade", str(target), "--apply"]) == 0
        assert (target / ".codex" / "hooks.json").is_file()
        # No spurious .new conflicts from the overlay files.
        assert not list(target.rglob("*.new"))


class TestCLINonInteractiveCommandVariables:
    """PI-16: CLI passes correct command variables based on --language."""

    def test_python_cli_writes_uv_commands(self, tmp_path: Path):
        from project_init.__main__ import main

        target = tmp_path / "p"
        rc = main(
            [
                str(target),
                "--non-interactive",
                "--preset",
                "auto",
                "--name",
                "py-cli",
                "--description",
                "test",
                "--language",
                "python",
            ]
        )
        assert rc == 0
        config = (target / ".agents" / "config.yaml").read_text()
        assert 'lint_command: "uv run ruff check ."' in config

    def test_node_cli_writes_bun_commands(self, tmp_path: Path):
        from project_init.__main__ import main

        target = tmp_path / "p"
        rc = main(
            [
                str(target),
                "--non-interactive",
                "--preset",
                "auto",
                "--name",
                "node-cli",
                "--description",
                "test",
                "--language",
                "node",
            ]
        )
        assert rc == 0
        config = (target / ".agents" / "config.yaml").read_text()
        assert 'lint_command: "bunx eslint ."' in config

    def test_go_cli_writes_go_commands(self, tmp_path: Path):
        from project_init.__main__ import main

        target = tmp_path / "p"
        rc = main(
            [
                str(target),
                "--non-interactive",
                "--preset",
                "auto",
                "--name",
                "go-cli",
                "--description",
                "test",
                "--language",
                "go",
            ]
        )
        assert rc == 0
        config = (target / ".agents" / "config.yaml").read_text()
        assert 'lint_command: "golangci-lint run"' in config
        assert 'test_command: "go test ./..."' in config

    def test_rust_cli_writes_cargo_commands(self, tmp_path: Path):
        from project_init.__main__ import main

        target = tmp_path / "p"
        rc = main(
            [
                str(target),
                "--non-interactive",
                "--preset",
                "auto",
                "--name",
                "rust-cli",
                "--description",
                "test",
                "--language",
                "rust",
            ]
        )
        assert rc == 0
        config = (target / ".agents" / "config.yaml").read_text()
        assert (
            'lint_command: "cargo clippy -- -D warnings -D clippy::pedantic '
            '-D clippy::cognitive_complexity -D missing_docs"' in config
        )
        assert 'test_command: "cargo test"' in config
        # Review finding: format_command must be the mutating command (matches
        # ruff format / biome --write / golangci-lint fmt) — `cargo fmt --check`
        # only verifies and must not be recorded as *the* format command.
        assert 'format_command: "cargo fmt"' in config
