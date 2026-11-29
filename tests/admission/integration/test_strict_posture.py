"""#1144 / ADR-031: every profile scaffolds at the strictest posture, by default.

Driven through the real CLI (``main``) and the rendered ``setup-github.sh`` with
a stubbed ``gh`` that records each call, so these assert behaviour, not the
text of a template.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

import pytest

from project_init.__main__ import main

# Records every gh call (with any --input file's JSON inlined) to $CALLS.
_GH_STUB = """#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$CALLS"
prev=""
for a in "$@"; do
  if [ "$prev" = "--input" ]; then printf 'INPUT %s\\n' "$(tr -d '\\n' < "$a")" >> "$CALLS"; fi
  prev="$a"
done
case "$*" in
  *defaultBranchRef*) echo "main" ;;
  *"repo view"*) echo "o/r" ;;
  *) : ;;
esac
exit 0
"""


def _scaffold(target: Path, *extra: str) -> int:
    return main(
        [
            str(target),
            "--non-interactive",
            "--preset",
            "core",
            "--name",
            "p",
            "--description",
            "d",
            *extra,
        ]
    )


def _project_field(target: Path, key: str) -> str | None:
    text = (target / ".agents" / "config.yaml").read_text()
    m = re.search(rf"^  {key}:[ \t]*([^\s#]+)", text, re.MULTILINE)
    return m.group(1) if m else None


def _record(target: Path) -> dict[str, str]:
    from project_init.upgrade import read_scaffold_record

    _, variables, _, _ = read_scaffold_record(target)
    return variables


@pytest.mark.parametrize("profile", ["individual", "standalone", "org"])
def test_every_profile_renders_hard_enforcement(tmp_path: Path, profile: str) -> None:
    target = tmp_path / "p"
    assert _scaffold(target, "--language", "python", "--profile", profile) == 0
    assert _project_field(target, "enforcement") == "hard"
    assert _project_field(target, "is_enforcement_lowered") is None
    assert _record(target)["enforcement"] == "hard"


def test_advisory_only_through_the_explicit_flag_and_recorded(tmp_path: Path) -> None:
    target = tmp_path / "p"
    assert _scaffold(target, "--language", "python", "--enforcement", "advisory") == 0
    assert _project_field(target, "enforcement") == "advisory"
    assert _project_field(target, "is_enforcement_lowered") == "true"
    assert _record(target)["is_enforcement_lowered"] == "true"


def _run_setup(target: Path, tmp_path: Path) -> list[str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    gh = bin_dir / "gh"
    gh.write_text(_GH_STUB)
    gh.chmod(0o755)
    calls = tmp_path / "calls.txt"
    calls.write_text("")
    proc = subprocess.run(
        ["bash", str(target / ".agents" / "scripts" / "setup-github.sh")],
        capture_output=True,
        text=True,
        check=False,
        cwd=target,
        env={
            **os.environ,
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            "CALLS": str(calls),
        },
    )
    assert proc.returncode == 0, proc.stderr
    return calls.read_text().splitlines()


def _input_after(calls: list[str], needle: str) -> dict[str, object]:
    for i, line in enumerate(calls):
        if needle in line and "-X" in line and i + 1 < len(calls):
            nxt = calls[i + 1]
            if nxt.startswith("INPUT "):
                parsed: dict[str, object] = json.loads(nxt.removeprefix("INPUT "))
                return parsed
    raise AssertionError(f"no {needle!r} call with an --input body:\n" + "\n".join(calls))


def test_setup_github_applies_protection_and_ruleset_without_a_flag(tmp_path: Path) -> None:
    target = tmp_path / "p"
    assert _scaffold(target, "--language", "python") == 0  # default profile: individual
    calls = _run_setup(target, tmp_path)

    protection = _input_after(calls, "branches/main/protection")
    assert protection["enforce_admins"] is True
    reviews = protection["required_pull_request_reviews"]
    assert isinstance(reviews, dict)
    assert reviews["required_approving_review_count"] == 1
    assert protection["allow_force_pushes"] is False
    assert protection["required_conversation_resolution"] is True

    ruleset = _input_after(calls, "rulesets")
    assert ruleset["bypass_actors"] == []
    assert ruleset["enforcement"] == "active"
    rules = ruleset["rules"]
    assert isinstance(rules, list)
    (pull_request,) = [r for r in rules if r["type"] == "pull_request"]
    assert pull_request["parameters"]["required_approving_review_count"] == 1


def test_setup_github_keeps_advisory_only_when_recorded(tmp_path: Path) -> None:
    target = tmp_path / "p"
    assert _scaffold(target, "--language", "python", "--enforcement", "advisory") == 0
    calls = _run_setup(target, tmp_path)

    protection = _input_after(calls, "branches/main/protection")
    assert protection["enforce_admins"] is False
    reviews = protection["required_pull_request_reviews"]
    assert isinstance(reviews, dict)
    assert reviews["required_approving_review_count"] == 0  # PI-715, only when lowered
    assert protection["required_conversation_resolution"] is True
    assert not [c for c in calls if "rulesets" in c and "-X" in c]


def test_a_config_without_an_enforcement_line_reads_as_hard(tmp_path: Path) -> None:
    target = tmp_path / "p"
    assert _scaffold(target, "--language", "python") == 0
    cfg = target / ".agents" / "config.yaml"
    cfg.write_text(re.sub(r"(?m)^  enforcement:.*\n", "", cfg.read_text()))
    calls = _run_setup(target, tmp_path)
    assert _input_after(calls, "rulesets")["bypass_actors"] == []


class TestUpgradeRaisesEnforcement:
    def test_a_defaulted_advisory_record_becomes_hard(self) -> None:
        from project_init.upgrade import _raise_enforcement

        assert _raise_enforcement({"enforcement": "advisory"})["enforcement"] == "hard"

    def test_an_explicit_lowering_is_kept(self) -> None:
        from project_init.upgrade import _raise_enforcement

        v = _raise_enforcement({"enforcement": "advisory", "is_enforcement_lowered": "true"})
        assert v["enforcement"] == "advisory"

    def test_upgrade_flag_sets_and_clears_the_lowering(self) -> None:
        from project_init.upgrade import _raise_enforcement

        lowered = _raise_enforcement({"enforcement": "hard"}, "advisory")
        assert (lowered["enforcement"], lowered["is_enforcement_lowered"]) == ("advisory", "true")
        raised = _raise_enforcement(lowered, "hard")
        assert (raised["enforcement"], raised["is_enforcement_lowered"]) == ("hard", "")

    def test_the_visible_line_follows_the_record(self) -> None:
        from project_init.upgrade import _refresh_enforcement_line

        text = "project:\n  name: p\n  enforcement: advisory      # comment\nlanguage: none\n"
        out = _refresh_enforcement_line(text, {"enforcement": "hard"})
        assert "  enforcement: hard      # comment\n" in out

    def test_a_cleared_lowering_drops_the_visible_marker(self) -> None:
        from project_init.upgrade import _refresh_enforcement_line

        text = (
            "project:\n  name: p\n  enforcement: advisory\n"
            "  is_enforcement_lowered: true   # set by --enforcement advisory\nlanguage: none\n"
        )
        out = _refresh_enforcement_line(text, {"enforcement": "hard", "is_enforcement_lowered": ""})
        assert "is_enforcement_lowered" not in out
        assert "  enforcement: hard\n" in out
        kept = _refresh_enforcement_line(
            text, {"enforcement": "advisory", "is_enforcement_lowered": "true"}
        )
        assert "  is_enforcement_lowered: true" in kept


class TestLanguageDetection:
    def test_a_single_language_is_adopted(self, tmp_path: Path) -> None:
        target = tmp_path / "app"
        target.mkdir()
        (target / "package.json").write_text("{}\n")
        assert _scaffold(target) == 0
        assert re.search(r"(?m)^language: node\b", (target / ".agents/config.yaml").read_text())
        assert (target / "tsconfig.base.json").is_file()  # the node checks are scaffolded

    @pytest.mark.parametrize(
        ("marker", "language"),
        [
            ("tsconfig.json", "node"),
            ("pyproject.toml", "python"),
            ("setup.py", "python"),
            ("setup.cfg", "python"),
            ("go.mod", "go"),
            ("Cargo.toml", "rust"),
        ],
    )
    def test_every_marker_names_its_language(
        self, tmp_path: Path, marker: str, language: str
    ) -> None:
        from project_init.variables import detect_languages

        (tmp_path / marker).write_text("")
        assert detect_languages(tmp_path) == {language: [marker]}

    def test_an_explicit_none_on_a_typescript_tree_is_refused(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        target = tmp_path / "app"
        target.mkdir()
        (target / "tsconfig.json").write_text("{}\n")
        with pytest.raises(SystemExit) as exc:
            _scaffold(target, "--language", "none")
        assert exc.value.code == 2
        assert "node (tsconfig.json)" in capsys.readouterr().err
        assert not (target / ".agents").exists()

    def test_two_languages_at_the_root_are_refused(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        target = tmp_path / "app"
        target.mkdir()
        (target / "package.json").write_text("{}\n")
        (target / "go.mod").write_text("module x\n")
        with pytest.raises(SystemExit) as exc:
            _scaffold(target)
        assert exc.value.code == 2
        err = capsys.readouterr().err
        assert "node (package.json)" in err
        assert "go (go.mod)" in err

    def test_an_empty_tree_still_scaffolds_none(self, tmp_path: Path) -> None:
        target = tmp_path / "app"
        assert _scaffold(target) == 0
        assert re.search(r"(?m)^language: none\b", (target / ".agents/config.yaml").read_text())


class TestUpgradeEndToEnd:
    """The two migration-note promises, through run_upgrade / the upgrade CLI."""

    def _legacy_advisory_project(self, tmp_path: Path) -> Path:
        # A pre-ADR-031 individual-profile scaffold: advisory by default, no marker.
        from project_init.scaffold import load_preset, scaffold
        from project_init.upgrade import write_scaffold_record
        from tests.helpers import make_variables

        target = tmp_path / "p"
        variables = make_variables(enforcement="advisory", is_enforcement_lowered="")
        created = scaffold(target, load_preset("obsidian-only"), variables, strict=True)
        write_scaffold_record(target, "obsidian-only", variables, created)
        assert _project_field(target, "enforcement") == "advisory"
        return target

    def test_a_defaulted_advisory_becomes_hard_on_apply(self, tmp_path: Path) -> None:
        from project_init.upgrade import run_upgrade

        target = self._legacy_advisory_project(tmp_path)
        assert run_upgrade(target, apply=True, accept_new=["all"]) == 0
        assert _project_field(target, "enforcement") == "hard"
        assert _project_field(target, "is_enforcement_lowered") is None
        assert _record(target)["enforcement"] == "hard"

    def test_upgrade_enforcement_advisory_records_the_lowering(self, tmp_path: Path) -> None:
        from project_init.subcommands import _upgrade_main

        target = self._legacy_advisory_project(tmp_path)
        assert (
            _upgrade_main(
                [
                    str(target),
                    "--apply",
                    "--force",
                    "--accept-new",
                    "all",
                    "--enforcement",
                    "advisory",
                ]
            )
            == 0
        )
        assert _project_field(target, "enforcement") == "advisory"
        assert _project_field(target, "is_enforcement_lowered") == "true"
        assert _record(target)["is_enforcement_lowered"] == "true"
        # ...and a later plain upgrade keeps it, because it is now recorded.
        assert _upgrade_main([str(target), "--apply", "--force", "--accept-new", "all"]) == 0
        assert _project_field(target, "enforcement") == "advisory"
