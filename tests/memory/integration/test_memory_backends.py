"""Memory backend à-la-carte (#466): CLI precedence + upgrade round-trips.

Complements the pure-function/contract coverage in
tests/memory/contracts/test_memory_none.py and the byte-identity guard in
tests/memory/contracts/test_memory_byte_identity.py.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from project_init.__main__ import main
from project_init.upgrade import _CONFIG_REL, _RECORD_MARKER

_VARS_LINE_RE = re.compile(r"^(  variables: )(.*)$", re.MULTILINE)


def _scaffold(target: Path, *extra: str) -> None:
    rc = main(
        [
            str(target),
            "--non-interactive",
            "--name",
            "fx",
            "--description",
            "d",
            "--language",
            "python",
            *extra,
        ]
    )
    assert rc == 0


class TestMemoryPrecedence:
    """--memory flag > preset memory_stack var (#466)."""

    def test_flag_none_overrides_the_auto_preset(self, tmp_path: Path):
        target = tmp_path / "p"
        _scaffold(target, "--preset", "auto", "--memory", "none")
        assert not (target / ".agents" / "memory").exists()
        assert "memory:" not in (target / ".agents" / "config.yaml").read_text()

    def test_flag_auto_overrides_the_core_preset(self, tmp_path: Path):
        target = tmp_path / "p"
        _scaffold(target, "--preset", "core", "--memory", "auto")
        assert (target / ".agents" / "memory").is_dir()
        config = (target / ".agents" / "config.yaml").read_text()
        assert "stack: auto" in config
        assert "memory_path: .agents/memory" in config


class TestAutoUpgradeRoundTrip:
    def test_auto_scaffold_upgrades_without_drift(self, tmp_path: Path, capsys):
        target = tmp_path / "p"
        _scaffold(target, "--preset", "auto")
        capsys.readouterr()
        assert main(["upgrade", str(target)]) == 0
        assert "No drift" in capsys.readouterr().out

    def test_auto_record_round_trips(self, tmp_path: Path):
        from project_init.upgrade import read_scaffold_record

        target = tmp_path / "p"
        _scaffold(target, "--preset", "auto")
        preset, variables, _manifest, _migrated = read_scaffold_record(target)
        assert preset == "auto"
        assert variables["memory_stack"] == "auto"
        assert variables["memory"] == "true"


class TestCoreUpgradeRoundTrip:
    def test_core_scaffold_upgrades_without_drift(self, tmp_path: Path, capsys):
        target = tmp_path / "p"
        _scaffold(target, "--preset", "core")
        capsys.readouterr()
        assert main(["upgrade", str(target)]) == 0
        assert "No drift" in capsys.readouterr().out

    def test_core_record_round_trips_via_json_record(self, tmp_path: Path):
        from project_init.upgrade import read_scaffold_record

        target = tmp_path / "p"
        _scaffold(target, "--preset", "core")
        preset, variables, _manifest, _migrated = read_scaffold_record(target)
        assert preset == "core"
        assert variables["memory_stack"] == "none"
        assert variables["memory"] == ""


class TestOldRecordUpgrade:
    """A pre-#466 record lacks the `memory` var; upgrade backfills it and the
    project re-renders with zero drift (config record + body intact)."""

    def test_record_without_memory_var_upgrades_clean(self, tmp_path: Path, capsys):
        target = tmp_path / "p"
        _scaffold(target, "--preset", "auto")
        config = target / _CONFIG_REL
        before_body = config.read_text().split(_RECORD_MARKER)[0]

        # Simulate an old record: drop the `memory` key from the recorded vars.
        text = config.read_text()
        m = _VARS_LINE_RE.search(text)
        assert m
        recorded = json.loads(m.group(2))
        recorded.pop("memory", None)
        text = (
            text[: m.start()] + m.group(1) + json.dumps(recorded, sort_keys=True) + text[m.end() :]
        )
        config.write_text(text)

        capsys.readouterr()
        assert main(["upgrade", str(target)]) == 0
        assert "No drift" in capsys.readouterr().out
        # The visible (pre-record) config body is unchanged.
        assert config.read_text().split(_RECORD_MARKER)[0] == before_body


class TestPreservedPathExclusion:
    """memory/ is a preserved dir: excluded from the manifest and never
    surface as upgrade additions/consent prompts (#466 corrects an earlier plan
    that wrongly routed them through _classify_addition), but for the one table that
    AGENTS.md names (harbor#1972, tests/deploy/integration/test_upgrade_edges.py)."""

    def test_memory_absent_from_manifest_and_drift(self, tmp_path: Path, capsys):
        from project_init.upgrade import read_scaffold_record

        target = tmp_path / "p"
        _scaffold(target, "--preset", "auto")
        _preset, _vars, manifest, _migrated = read_scaffold_record(target)
        # READMEs are the one exception: template-owned (_ALWAYS_OVERWRITE),
        # so they are recorded/refreshed even inside preserved dirs.
        assert not any(
            k.startswith(".agents/memory") and not k.endswith("README.md") for k in manifest
        )
        assert ".agents/memory/README.md" in manifest

        # A user-authored note is never reported as drift or an addition.
        note = target / ".agents" / "memory" / "my-note.md"
        note.write_text("mine\n", encoding="utf-8")
        capsys.readouterr()
        assert main(["upgrade", str(target)]) == 0
        out = capsys.readouterr().out
        assert "No drift" in out
        assert "my-note" not in out
        assert note.read_text() == "mine\n"
