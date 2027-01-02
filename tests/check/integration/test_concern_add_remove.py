"""PI-528: `project-init add|remove <concern>` engine (#523 slice 1).

Scaffolds a project, then toggles a concern via ``apply_concern`` and asserts the
files, wiring, and config record move correctly — and, critically, that ``remove``
never deletes a user-modified file or memory source data.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from project_init.concerns import apply_concern
from project_init.scaffold import load_preset, overlay_layers, scaffold
from project_init.upgrade import write_scaffold_record
from tests.helpers import make_variables


def _scaffold(
    target: Path,
    *,
    memory_stack: str = "none",
    lifecycle: bool = False,
) -> Path:
    base = load_preset("core")
    extra = overlay_layers(
        [],
        no_plugin=False,
        memory_stack=memory_stack,
        lifecycle=lifecycle,
    )
    preset = {**base, "layers": [*base["layers"], *extra]}
    variables = make_variables(
        memory_stack=memory_stack,
        lifecycle_tier="github" if lifecycle else "none",
        plugin_mode="true",
        no_plugin="",
    )
    created = scaffold(target, preset, variables)
    # The CLI appends the scaffold record after scaffold() (__main__.py); mirror
    # that so read_scaffold_record parses the full recorded variables instead of
    # falling back to semantic-config reconstruction (which loses the lifecycle tier etc.).
    write_scaffold_record(target, "core", variables, created)
    return target


def _config(target: Path) -> str:
    return (target / ".agents/config.yaml").read_text()


# A file only the lifecycle concern ships.
_LIFECYCLE_FILE = ".agents/scripts/start-issue.sh"


class TestAdd:
    def test_add_lifecycle_lands_files_and_flips_config(self, tmp_path: Path):
        target = _scaffold(tmp_path / "p")
        assert not (target / _LIFECYCLE_FILE).exists()
        rc = apply_concern(target, "lifecycle", enable=True, apply=True)
        assert rc == 0
        assert (target / _LIFECYCLE_FILE).is_file()
        assert '"lifecycle": "true"' in _config(target)

    def test_dry_run_changes_nothing(self, tmp_path: Path):
        target = _scaffold(tmp_path / "p")
        rc = apply_concern(target, "lifecycle", enable=True, apply=False)
        assert rc == 0
        assert not (target / _LIFECYCLE_FILE).exists()
        assert '"lifecycle": "true"' not in _config(target)

    def test_add_memory_lands_the_starter_files(self, tmp_path: Path):
        target = _scaffold(tmp_path / "p", memory_stack="none")
        assert not (target / ".agents/memory").exists()
        apply_concern(target, "memory", enable=True, value="auto", apply=True)
        assert (target / ".agents/memory/MEMORY.md").is_file()
        assert '"memory_stack": "auto"' in _config(target)

    def test_add_memory_requires_stack(self, tmp_path: Path, capsys):
        target = _scaffold(tmp_path / "p")
        rc = apply_concern(target, "memory", enable=True, value=None, apply=True)
        assert rc == 1
        assert "needs a stack" in capsys.readouterr().err


class TestRemove:
    def test_remove_deletes_unmodified_concern_files(self, tmp_path: Path):
        target = _scaffold(tmp_path / "p", lifecycle=True)
        assert (target / _LIFECYCLE_FILE).is_file()
        apply_concern(target, "lifecycle", enable=False, apply=True)
        assert not (target / _LIFECYCLE_FILE).exists()
        assert '"lifecycle": "true"' not in _config(target)

    def test_remove_keeps_user_modified_file(self, tmp_path: Path, capsys):
        target = _scaffold(tmp_path / "p", lifecycle=True)
        edited = target / _LIFECYCLE_FILE
        edited.write_text(edited.read_text() + "\n# MY EDIT\n")
        sibling = target / ".agents/scripts/finish-pr.sh"
        assert sibling.is_file()
        apply_concern(target, "lifecycle", enable=False, apply=True)
        # The edited file survives and is reported; siblings are deleted.
        assert "MY EDIT" in edited.read_text()
        assert not sibling.exists()
        assert "KEPT" in capsys.readouterr().out

    def test_remove_memory_preserves_source_data(self, tmp_path: Path):
        target = _scaffold(tmp_path / "p", memory_stack="auto")
        note = target / ".agents/memory/my-note.md"
        note.write_text("# my hard-won knowledge\n")
        apply_concern(target, "memory", enable=False, apply=True)
        # Declined in the record, but the user's note is untouched.
        assert '"memory_stack": "none"' in _config(target)
        assert note.is_file()
        assert "hard-won" in note.read_text()

    def test_remove_lifecycle_prints_advisory(self, tmp_path: Path, capsys):
        target = _scaffold(tmp_path / "p", lifecycle=True)
        apply_concern(target, "lifecycle", enable=False, apply=True)
        out = capsys.readouterr().out
        assert "another forge" in out

    def test_remove_already_absent_is_noop(self, tmp_path: Path, capsys):
        target = _scaffold(tmp_path / "p")
        rc = apply_concern(target, "lifecycle", enable=False, apply=True)
        assert rc == 0
        assert "nothing to do" in capsys.readouterr().out


class TestRoundTripAndErrors:
    def test_add_then_remove_round_trips(self, tmp_path: Path):
        target = _scaffold(tmp_path / "p")
        apply_concern(target, "lifecycle", enable=True, apply=True)
        assert (target / _LIFECYCLE_FILE).is_file()
        apply_concern(target, "lifecycle", enable=False, apply=True)
        assert not (target / _LIFECYCLE_FILE).exists()
        assert '"lifecycle": "true"' not in _config(target)

    def test_unknown_concern_errors(self, tmp_path: Path, capsys):
        target = _scaffold(tmp_path / "p")
        rc = apply_concern(target, "telepathy", enable=True, apply=True)
        assert rc == 1
        assert "unknown concern" in capsys.readouterr().err

    def test_bool_concern_rejects_value(self, tmp_path: Path, capsys):
        target = _scaffold(tmp_path / "p")
        rc = apply_concern(target, "lifecycle", enable=True, value="x", apply=True)
        assert rc == 1
        assert "takes no value" in capsys.readouterr().err

    @pytest.mark.parametrize("concern", ["governance", "observability", "multi-model"])
    def test_a_retired_concern_is_refused(self, tmp_path: Path, concern: str, capsys):
        target = _scaffold(tmp_path / "p")
        assert apply_concern(target, concern, enable=True, apply=True) == 1
        assert "unknown concern" in capsys.readouterr().err

    @pytest.mark.parametrize("concern", ["lifecycle", "renovate", "docs"])
    def test_remove_then_add_is_idempotent_record(self, tmp_path: Path, concern: str):
        # renovate/docs default ON; _scaffold leaves lifecycle OFF.
        target = _scaffold(tmp_path / concern)
        apply_concern(target, concern, enable=False, apply=True)
        apply_concern(target, concern, enable=True, apply=True)
        # A second add is a clean no-op (already present) or re-applies cleanly.
        rc = apply_concern(target, concern, enable=True, apply=True)
        assert rc == 0


class TestPurgeExport:
    """Slice 2 (#531): explicit source-data deletion/transfer on `remove memory`."""

    def _mem_project(self, target: Path, content: str = "hard-won") -> Path:
        _scaffold(target, memory_stack="auto")
        note = target / ".agents/memory/note.md"
        note.write_text(content)
        return note

    def test_default_keeps_source_data(self, tmp_path: Path):
        target = tmp_path / "p"
        note = self._mem_project(target)
        apply_concern(target, "memory", enable=False, apply=True)
        assert note.is_file()
        assert (target / ".agents/memory").exists()

    def test_purge_deletes_source_data(self, tmp_path: Path):
        target = tmp_path / "p"
        self._mem_project(target)
        apply_concern(target, "memory", enable=False, apply=True, purge=True)
        assert not (target / ".agents/memory").exists()
        assert '"memory_stack": "none"' in _config(target)

    def test_export_moves_source_data_out(self, tmp_path: Path):
        target = tmp_path / "p"
        self._mem_project(target, content="my knowledge")
        dest = tmp_path / "exported"
        apply_concern(target, "memory", enable=False, apply=True, export_dir=dest)
        assert not (target / ".agents/memory").exists()
        moved = dest / ".agents/memory/note.md"
        assert moved.is_file()
        assert moved.read_text() == "my knowledge"

    def test_dry_run_purge_keeps_data(self, tmp_path: Path):
        target = tmp_path / "p"
        self._mem_project(target)
        apply_concern(target, "memory", enable=False, apply=False, purge=True)
        assert (target / ".agents/memory").exists()  # dry run touches nothing

    def test_purge_and_export_mutually_exclusive(self, tmp_path: Path, capsys):
        target = tmp_path / "p"
        self._mem_project(target)
        rc = apply_concern(
            target, "memory", enable=False, apply=True, purge=True, export_dir=tmp_path / "e"
        )
        assert rc == 1
        assert "mutually exclusive" in capsys.readouterr().err

    def test_purge_rejected_on_add(self, tmp_path: Path, capsys):
        target = _scaffold(tmp_path / "p")
        rc = apply_concern(target, "memory", enable=True, value="auto", apply=True, purge=True)
        assert rc == 1
        assert "apply to `remove`" in capsys.readouterr().err

    def test_purge_is_scoped_to_the_toggled_concern(self, tmp_path: Path, capsys):
        # `remove docs --purge` must not sweep memory notes — they belong
        # to the memory concern, not docs. An unscoped orphan sweep deleted the
        # user's notes on any remove+purge. docs owns no preserved source
        # data at all, so the flags are rejected before anything is touched.
        target = tmp_path / "p"
        note = self._mem_project(target, content="irreplaceable")
        rc = apply_concern(target, "docs", enable=False, apply=True, purge=True)
        assert rc == 1
        assert "owns no preserved source data" in capsys.readouterr().err
        assert note.is_file()
        assert note.read_text() == "irreplaceable"

    def test_purge_cleans_leftovers_after_plain_remove(self, tmp_path: Path):
        # A preserved note survives a plain remove; a later --purge must still
        # clean it even though the concern is already off (no change).
        target = tmp_path / "p"
        note = self._mem_project(target)
        apply_concern(target, "memory", enable=False, apply=True)
        assert note.is_file()  # plain remove keeps the user file
        apply_concern(target, "memory", enable=False, apply=True, purge=True)
        assert not note.exists()  # purge cleans it despite the no-op toggle

    def test_purge_leaves_a_retired_vault_alone(self, tmp_path: Path):
        # The vault no longer ships, so no concern owns the notes an older project kept there.
        target = tmp_path / "p"
        self._mem_project(target)
        kept = target / ".agents/vault/decisions/mine.md"
        kept.parent.mkdir(parents=True)
        kept.write_text("mine")
        apply_concern(target, "memory", enable=False, apply=True, purge=True)
        assert kept.read_text() == "mine"


class TestReportTruncationMarker:
    def test_file_list_marks_whats_beyond_the_cap(self):
        """2026-07 QA: the count prefix and the listing must never silently
        disagree — entries past the cap get an explicit '… and N more'."""
        from project_init.concerns import _file_list

        paths = [Path(f"f{i:02}.txt") for i in range(11)]
        listing = _file_list(paths)
        assert "f07.txt" in listing
        assert "f08.txt" not in listing
        assert "… and 3 more" in listing
        assert "… and" not in _file_list(paths[:8])


class TestCLIDispatch:
    """`main()` routes `add`/`remove` to the engine and parses args (#528)."""

    def test_cli_add_dry_run(self, tmp_path: Path, capsys):
        from project_init.__main__ import main

        target = _scaffold(tmp_path / "p")
        rc = main(["add", "lifecycle", "--target", str(target)])
        assert rc == 0
        assert "lifecycle" in capsys.readouterr().out
        assert not (target / _LIFECYCLE_FILE).exists()  # dry run: untouched

    def test_cli_add_memory_with_stack_value(self, tmp_path: Path):
        from project_init.__main__ import main

        target = _scaffold(tmp_path / "p")
        rc = main(["add", "memory", "auto", "--target", str(target), "--apply"])
        assert rc == 0
        assert (target / ".agents/memory/MEMORY.md").is_file()

    def test_cli_add_positional_path_rejected_with_target_hint(self, tmp_path: Path, capsys):
        """2026-07 QA: `add lifecycle ./proj` used to swallow ./proj as the
        memory-stack value and then error about the WRONG directory (cwd).
        Only `add memory` takes a value — anything else points at --target."""
        from project_init.__main__ import main

        target = _scaffold(tmp_path / "p")
        with pytest.raises(SystemExit) as exc:
            main(["add", "lifecycle", str(target)])
        assert exc.value.code == 2
        err = capsys.readouterr().err
        assert "takes no value" in err
        assert f"--target {target}" in err

    def test_cli_add_memory_path_value_rejected_with_target_hint(self, tmp_path: Path, capsys):
        """Codex review (PR #601): `add memory /repo` must not treat the path as
        a stack value and then act on the wrong directory (cwd)."""
        from project_init.__main__ import main

        target = _scaffold(tmp_path / "p")
        with pytest.raises(SystemExit) as exc:
            main(["add", "memory", str(target)])
        assert exc.value.code == 2
        err = capsys.readouterr().err
        assert "is not a memory stack" in err
        assert f"--target {target}" in err

    def test_cli_add_memory_typo_stack_lists_stacks(self, tmp_path: Path, capsys):
        from project_init.__main__ import main

        with pytest.raises(SystemExit) as exc:
            main(["add", "memory", "obsidain"])
        assert exc.value.code == 2
        err = capsys.readouterr().err
        assert "is not a memory stack" in err
        assert "did you mean --target" not in err  # not path-like: no target hint

    def test_cli_remove_dispatches(self, tmp_path: Path):
        from project_init.__main__ import main

        target = _scaffold(tmp_path / "p", lifecycle=True)
        rc = main(["remove", "lifecycle", "--target", str(target), "--apply"])
        assert rc == 0
        assert not (target / _LIFECYCLE_FILE).exists()


class TestMemoryVisibleDescriptor:
    """PI-537 #1: a memory toggle must refresh the *visible* `memory:` descriptor
    in config.yaml (tier/stack/paths), not only the hidden scaffold record — an
    orchestrator reads the visible descriptor."""

    def test_add_memory_updates_visible_descriptor(self, tmp_path: Path):
        target = _scaffold(tmp_path / "p")
        assert "\nmemory:\n" not in _config(target)

        rc = apply_concern(target, "memory", enable=True, value="auto", apply=True)
        assert rc == 0
        cfg = _config(target)
        assert "stack: auto" in cfg
        assert "tier: 0" in cfg
        # the hidden record agrees
        assert '"memory_stack": "auto"' in cfg

    def test_remove_memory_clears_visible_descriptor(self, tmp_path: Path):
        target = _scaffold(tmp_path / "p", memory_stack="auto")
        assert "stack: auto" in _config(target)

        rc = apply_concern(target, "memory", enable=False, value=None, apply=True)
        assert rc == 0
        cfg = _config(target)
        assert "\nmemory:\n" not in cfg, "stale memory: block left in visible config"
        assert "tier:" not in cfg
        assert '"memory_stack": "none"' in cfg
