"""Seed the scaffolded naming gate's ratchet baseline (naming standard, 1.2.3).

The gate itself is ``gates/naming-check.sh`` in the scaffolded repo; it judges names
with the vendored harbor package and fails on anything ``gates/naming.baseline`` does not cover.
This module only runs its ``--seed`` mode once, at adoption, so the gate is green on
day one: a fresh scaffold baselines the template's own findings, an upgrade baselines
the repo's current ones. It carries no naming rule.
"""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

BASELINE_REL = Path("gates/naming.baseline")
SCRIPT_REL = Path("gates/naming-check.sh")
# Every ratchet gate that is seeded once at adoption: (script, baseline). The naming gate is first.
SEEDED_GATES: tuple[tuple[Path, Path], ...] = (
    (SCRIPT_REL, BASELINE_REL),
    (Path("gates/toolchain-check.sh"), Path("gates/toolchain.baseline")),
    (Path("gates/doc-check.sh"), Path("gates/doc.baseline")),
)
# The gates whose baseline names paths, so a rename must carry it.
CARRIED_GATES = (SEEDED_GATES[0], SEEDED_GATES[2])
_TIMEOUT_SECONDS = 180


def _run(cmd: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 — fixed argv, no shell
        cmd, cwd=cwd, capture_output=True, text=True, timeout=_TIMEOUT_SECONDS, check=False
    )


def _last_line(proc: subprocess.CompletedProcess[str]) -> str:
    lines = (proc.stderr or proc.stdout).strip().splitlines()
    return lines[-1] if lines else ""


def seed_baseline(
    target: Path, script: Path = SCRIPT_REL, laid: Iterable[Path] = ()
) -> tuple[bool, str]:
    """Run ``sh <script> --seed`` (the naming gate by default) in *target*; return ``(ok, message)``.

    *laid* are the files the scaffold wrote: a baseline covers new files of a form that the
    project had before, and what the scaffold wrote itself is no such form. A gate whose baseline
    has no forms (toolchain) takes no notice of the list.

    The script judges the tree through git, with a throwaway git dir when *target*
    is not a repository yet (a fresh scaffold), and refuses to overwrite a baseline
    that already has rows, so an owner's hand-trimmed file is safe.
    """
    if not (target / script).is_file():
        return False, f"no {script} to seed with"
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".txt") as own:
            own.writelines(f"{path.as_posix()}\n" for path in laid)
            own.flush()
            proc = _run(["sh", script.as_posix(), "--seed", own.name], target)
    except (OSError, subprocess.SubprocessError) as e:
        return False, str(e)
    return proc.returncode == 0, _last_line(proc)


def _gate_sections(out: str) -> dict[str, list[str]]:
    """Split the gate's report into its ``NEW`` and ``STALE`` ``rule TAB subject`` lines.

    A ``NEW`` line carries the judge's reason as a third column, which is no part of a baseline.
    """
    sections: dict[str, list[str]] = {"NEW": [], "STALE": []}
    current: list[str] | None = None
    for line in out.splitlines():
        head = line.split(" ", 1)[0]
        if head in sections:
            current = sections[head]
        elif line.startswith("  ") and current is not None:
            current.append("\t".join(line.strip().split("\t")[:2]))
        else:
            current = None
    return sections


def _canonical(subject: str) -> str:
    """Return *subject*, or the ``.agents/`` file its ``.claude/`` mirror copies."""
    mirror = subject.startswith(".claude/")
    return ".agents/" + subject.removeprefix(".claude/") if mirror else subject


def carry_renames(
    target: Path,
    moved: Iterable[str],
    script: Path = SCRIPT_REL,
    baseline_rel: Path = BASELINE_REL,
) -> tuple[bool, str]:
    """Carry the baseline across paths an upgrade just renamed (naming standard, 1.2.3).

    The upgrade moved these files, so the owner's baseline names findings at paths that
    no longer exist (STALE, red) and the moved files are judged afresh at their new
    names (NEW, red). Every STALE line is dropped: it is a finding that no longer occurs,
    whether a rename or the upgrade's newer vendored judge resolved it, and the gate only
    ever asks for it to go. A NEW finding is added only for a path in *moved*, the exact new
    path of a file this upgrade moved; every other NEW, in the same directory too, stays the
    owner's to fix. Returns ``(ok, message)``.
    """
    baseline = target / baseline_rel
    if not baseline.is_file() or not (target / script).is_file():
        return False, "no such gate"
    try:
        proc = _run(["sh", script.as_posix()], target)
    except (OSError, subprocess.SubprocessError) as e:
        return False, str(e)
    if proc.returncode not in (0, 1):
        return False, _last_line(proc)
    found = _gate_sections(proc.stdout)
    news = set(moved)
    drop = set(found["STALE"])
    add = [ln for ln in found["NEW"] if _canonical(ln.split("\t", 1)[-1]) in news]
    if not drop and not add:
        return True, f"{baseline_rel}: nothing to carry"
    kept = [ln for ln in baseline.read_text(encoding="utf-8").splitlines() if ln not in drop]
    baseline.write_text("\n".join([*kept, *add]) + "\n", encoding="utf-8", newline="\n")
    return True, f"{baseline_rel}: {len(drop)} line(s) dropped, {len(add)} carried to new names"
