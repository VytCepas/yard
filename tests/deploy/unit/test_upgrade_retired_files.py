"""yard#1195: a file the template no longer ships takes the new script names, unless edited."""

from __future__ import annotations

from pathlib import Path

import pytest

from project_init.upgrade import _Callers, read_base, write_base

_REL = ".agents/scripts/backfill-board-done.sh"
_SHIPPED = '#!/usr/bin/env bash\n. "$SCRIPT_DIR/gh_host.sh"\n'
_NEW = _SHIPPED.replace("gh_host.sh", "gh-host.sh")


def _project(tmp_path: Path, text: str, config: str = "") -> _Callers:
    target, staging = tmp_path / "project", tmp_path / "render"
    for rel, body in ((_REL, text), (".agents/config.yaml", config)):
        (target / rel).parent.mkdir(parents=True, exist_ok=True)
        (target / rel).write_text(body, encoding="utf-8", newline="\n")
    staging.mkdir()
    write_base(target, {_REL: _SHIPPED})
    return _Callers(target, {_REL}, staging, {})


def test_an_unedited_retired_file_is_rewritten_and_stays_unedited(tmp_path: Path) -> None:
    callers = _project(tmp_path, _SHIPPED)
    assert callers.scan("write") == []
    assert (callers.target / _REL).read_text(encoding="utf-8") == _NEW
    assert read_base(callers.target)[_REL] == _NEW


def test_a_dry_run_says_so_and_writes_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    callers = _project(tmp_path, _SHIPPED)
    assert callers.scan("preview") == []
    assert f"would rewrite renamed script names in {_REL}" in capsys.readouterr().out
    assert (callers.target / _REL).read_text(encoding="utf-8") == _SHIPPED
    assert read_base(callers.target)[_REL] == _SHIPPED


@pytest.mark.parametrize(
    ("text", "config"),
    [
        (_SHIPPED + "# ours\n", ""),
        (_SHIPPED, f'preserve: ["{_REL}"]\n'),
    ],
    ids=["edited", "preserved"],
)
def test_an_owner_s_file_is_left_alone(tmp_path: Path, text: str, config: str) -> None:
    callers = _project(tmp_path, text, config)
    callers.scan("write")
    assert (callers.target / _REL).read_text(encoding="utf-8") == text
    assert read_base(callers.target)[_REL] == _SHIPPED


def test_a_dry_run_honours_a_preserve_entry_that_still_has_the_old_name(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Apply renames the entry before it scans; a dry run must not promise a rewrite apply skips."""
    old = _REL.replace("backfill-board-done", "backfill_board_done")
    callers = _project(tmp_path, _SHIPPED, f'preserve: ["{old}"]\n')
    callers.scan("preview")
    assert "would rewrite" not in capsys.readouterr().out
