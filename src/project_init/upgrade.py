"""`project-init upgrade` — re-render from recorded config with a drift report.

Deterministic, stdlib-only (PI-142). The scaffold record appended to
``.agents/config.yaml`` stores the preset, the exact template variables, and a
manifest of content hashes for the files the scaffolder rendered; the rendered
*text* of each UTF-8 file is kept in the ``.agents/.upgrade-base.json`` sidecar
(#240) as the base leg for a 3-way merge (binary/non-UTF-8 renders are omitted
and fall back to the ``.new`` path on conflict). On upgrade the same preset is
re-rendered at the current template version into a staging directory and
compared against the project:

- file missing from the project          -> new (restored on ``--apply``)
- project file matches the new render    -> unchanged
- differs, but matches the recorded hash -> changed (applied on ``--apply``;
  the user never edited it, so overwriting loses nothing) — unless the file
  also differs from its recorded base render, which marks it user-edited
  whatever the hash says (a hash can be re-recorded over a local edit, #1109)
- differs from the recorded hash too     -> the user edited it; a 3-way merge
  (base render / current file / new render) runs via ``git merge-file`` with a
  pure-Python fallback (#240). Non-overlapping user+upstream edits auto-merge
  in place (``merged``); a genuine overlap stays a ``conflict`` and the
  conflict-marked merge is written as a ``.new`` sibling — local edits are
  never overwritten silently. Without a recorded base (pre-#240) it falls back
  to dropping the raw new render as a ``.new`` sibling, and says so:
  ``upgrade --adopt-base <path>`` records the current render as that file's base
  without touching it (#1033), so the next apply keeps the local content and
  later template changes 3-way merge.
  ``upgrade --adopt-manifest <path>`` is the sibling for a deliberate edit: it
  records the file's current bytes as its manifest hash (no render, nothing else
  touched) so a drift check that compares the tree to the manifest reads clean.
  The project's own ``gates/drift-check.sh`` compares shared files with the base
  instead, and takes a ``drift.accepted`` row (#1185).
  It refuses a path with no merge base (run ``--adopt-base`` first), since apply
  would overwrite that edit.
- edited locally, but the render equals its base -> local edit only (the
  template has not changed it since the base; apply leaves it alone, no diff)
- in the old manifest, not re-rendered   -> removed (reported only; upgrade
  never deletes)

``memory/`` and ``vault/`` are never compared or touched, matching the
scaffolder's preservation rules. ``.agents/config.yaml`` is owned by the
user (project_key etc.); on apply only the tool-managed parts are refreshed —
the ``project_init_version`` value, the visible project fields, the memory
descriptor block, the updates/declined-additions block, and the scaffold
record block — while hand-edited fields are preserved.
"""

from __future__ import annotations

import difflib
import fnmatch
import functools
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from rich.console import Console
    from rich.text import Text

from project_init.renames import (
    SHIMMED_OLD_PATHS,
    TEMPLATE_RENAMES,
    ScriptCall,
    rename_mentions,
    renamed,
    rewrite_script_calls,
)
from project_init.scaffold import (
    _ALWAYS_OVERWRITE,
    _GOVERNANCE_USER_FILES,
    _PRESERVE_DIRS,
    _RECORD_MARKER,
    CONTRACT_VERSION,
    SEED_ONCE_FILES,
    _generate_claude_projection,
    _matches_preserve_glob,
    _new_sibling,
    _strip_yaml_comment,
    hash_bytes,
    load_preset,
    marketplace_source_vars,
    memory_tier,
    normalize_memory_stack,
    overlay_layers,
    owner_handle,
    parse_version,
    payload_digest,
    read_preserve_globs,
    scaffold,
    slugify,
)

_CONFIG_REL = Path(".agents/config.yaml")
# Where the record lived before the `.claude/` -> `.agents/` rename (PI-606),
# which shipped in v1.0.1. Scaffolds from v1.0.0 and earlier still keep it there.
_LEGACY_CONFIG_REL = Path(".claude/config.yaml")
_VERSION_LINE_RE = re.compile(r"^(\s*project_init_version:\s*).*$", re.MULTILINE)
# The value only: the rendered line carries a trailing `# plugin payload version`
# comment, which a `.*$` match would delete.
_PLUGIN_VERSION_LINE_RE = re.compile(
    r"^(\s*project_init_plugin_version:[ \t]*)[^\s#]*", re.MULTILINE
)
_DIGEST_LINE_RE = re.compile(r"^(\s*project_init_digest:[ \t]*)[^\s#]*", re.MULTILINE)
# Same value-only shape for the visible `enforcement:` line (ADR-031).
_ENFORCEMENT_LINE_RE = re.compile(r"^(\s*enforcement:[ \t]*)[^\s#]*", re.MULTILINE)
_CI_RUNNER_LINE_RE = re.compile(r"^(\s*ci_runner:[ \t]*)[^\s#]*", re.MULTILINE)
_ENFORCEMENT_LOWERED_LINE_RE = re.compile(r"^[ \t]*is_enforcement_lowered:.*\n?", re.MULTILINE)
# A never-clobber sibling: `<file>.new` or `<file>.new.N` (see scaffold._new_sibling).
_SIBLING_RE = re.compile(r"\.new(\.\d+)?$")


def _is_sibling(rel: Path) -> bool:
    """True if *rel* is a `.new`/`.new.N` overwrite-protection sibling (PI-535)."""
    return bool(_SIBLING_RE.search(rel.name))


def is_legacy_layout(target: Path) -> bool:
    """True when *target*'s record still lives at the pre-PI-606 ``.claude/`` path.

    Must be read BEFORE anything is migrated, and it is the gate on
    :func:`_migrate_legacy_tree`: in a *current* project ``.claude/`` is a generated
    mirror of ``.agents/``, so migrating it across would collide with every
    canonical file it already duplicates.
    """
    return (target / _LEGACY_CONFIG_REL).is_file() and not (target / _CONFIG_REL).is_file()


def _from_legacy(recorded: dict[str, str]) -> dict[str, str]:
    """A record of the old layout also under the ``.agents/`` paths its files move to (yard#1169)."""
    out = dict(recorded)
    for rel, value in recorded.items():
        if rel.startswith(".claude/"):
            out.setdefault(".agents/" + rel.removeprefix(".claude/"), value)
    return out


def _current_base(target: Path) -> dict[str, str]:
    """The merge base under the paths the files have after the migration and renames."""
    base = read_base(target)
    if is_legacy_layout(target):
        base = _from_legacy(base)
    return _rekey_renamed(base)


def _rekey_legacy_record(target: Path) -> None:
    """Record the migrated files under ``.agents/`` too, or a deleted one is offered as new."""
    base = read_base(target)
    if base:
        write_base(target, _from_legacy(base))
    config = target / _CONFIG_REL
    if not config.is_file():
        return
    text = config.read_text(encoding="utf-8")
    parsed = _parse_record_block(text)
    if parsed and parsed[2]:
        updated = _replace_manifest_line(text, _from_legacy(parsed[2]))
        config.write_text(updated, encoding="utf-8", newline="\n")


def _migrate_legacy_tree(target: Path) -> None:
    """Move a pre-PI-606 project's whole ``.claude/`` tree into ``.agents/`` (PI-813, PI-816).

    Everything moves — the scaffold record, the merge-base sidecar, and the files the
    scaffolder does not own (the team's ADRs, the memory tier). Splitting these apart
    was the bug: "migrate the record, re-render the rest" deleted every unmanaged file,
    and "carry only the unmanaged files" still clobbered `memory/MEMORY.md`, because
    that IS a template output and the fresh render won.

    Moving the tree first sidesteps both. The project then looks like an ordinary
    ``.agents/`` project to the render and the drift engine: managed files 3-way merge
    against their recorded base, and unmanaged files appear in neither the manifest nor
    the render, so nothing touches them.

    Never clobbers: an occupied destination gets a ``.new`` sibling, the same rule the
    drift engine applies. Call only when :func:`is_legacy_layout` held, and only on an
    apply — a dry or gated run applies nothing and must not move the user's files.
    """
    legacy_root = target / ".claude"
    if not legacy_root.is_dir():
        return
    from rich.console import Console

    console = Console()
    moved = 0
    for src in sorted(p for p in legacy_root.rglob("*") if p.is_file()):
        dest = target / ".agents" / src.relative_to(legacy_root)
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.exists():
                dest = _new_sibling(dest, src.read_bytes())
            shutil.move(str(src), str(dest))
        except OSError as exc:
            msg = f"cannot migrate {src.relative_to(target)} to {dest}: {exc}"
            raise UpgradeError(msg) from exc
        moved += 1
    if moved:
        console.print(f"[green]migrated[/green] {moved} file(s) .claude/ → .agents/")


def _rekey_renamed(recorded: dict[str, str]) -> dict[str, str]:
    """Re-key a manifest or merge base from old template paths to renamed ones (naming standard, 1.2.3).

    Read before drift is measured, so a renamed file is a restoration of a file the user
    already has, never a genuinely new addition behind the consent gate, and its edits
    3-way merge against the base recorded under its old name. A shimmed old path keeps
    its entry too: the template still renders a file there.
    """
    out: dict[str, str] = {}
    for rel, value in recorded.items():
        new = renamed(rel)
        if new is None or rel in SHIMMED_OLD_PATHS:
            out[rel] = value
        if new is not None:
            out.setdefault(new, value)
    return out


def planned_renames(target: Path) -> list[tuple[str, str]]:
    """The ``(old, new)`` rows whose old path still exists in *target*, in apply order.

    A shimmed old path next to its new one is the shim the template renders now, not a
    file left to move.
    """
    return [
        (old, new)
        for old, new in TEMPLATE_RENAMES
        if _exists_as_spelled(target, old)
        and not (old in SHIMMED_OLD_PATHS and (target / new).exists())
    ]


def _exists_as_spelled(target: Path, rel: str) -> bool:
    """True when *rel* exists under *target* with exactly this spelling.

    On a case-insensitive file system ``PLAN.md`` "exists" once ``plan.md`` does, so a
    plain ``exists()`` would re-run the case-only rename on every upgrade.
    """
    path = target
    for part in PurePosixPath(rel).parts:
        if not path.is_dir() or part not in os.listdir(path):
            return False
        path = path / part
    return True


def _is_retired_shim(src: Path, new_name: str) -> bool:
    """True for a small old-name file that only hands off to the renamed one (yard#1154).

    The shims shipped until 2026-12-01 (PI-1146) hold exactly one command, an exec of the new
    name; any other content is the user's and is parked as a ``.new`` sibling, never deleted.
    """
    try:
        text = src.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    code = [
        ln.strip() for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")
    ]
    return code == [f'exec "$(dirname "$0")/{new_name}" "$@"']


@dataclass
class _Moves:
    """What the renames did: the rows applied, each moved file's old and new path, the links that worked."""

    rows: list[tuple[str, str]] = field(default_factory=list)
    files: dict[str, str] = field(default_factory=dict)
    links: set[tuple[str, str]] | None = None


def _free_name(path: Path, suffix: str) -> Path:
    """Return a sibling of *path* that nothing holds yet, not even a dangling link."""
    candidate, n = path.with_name(path.name + suffix), 0
    while os.path.lexists(candidate):
        n += 1
        candidate = path.with_name(f"{path.name}{suffix}.{n}")
    return candidate


def _move_file(src: Path, dest: Path) -> Path | None:
    """Move one real file to *dest* and return where it landed; overwrite nothing (yard#1168).

    An occupied *dest* parks the file as a ``.new`` sibling. Two names of one file are no
    clash: the spare name goes. ``None`` means there was nothing left to move.
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and dest.samefile(src):
        one_dir = src.parent.samefile(dest.parent)
        if dest.is_symlink():
            dest.unlink()
        elif one_dir and src.name == dest.name:
            return None  # one entry, reached through a linked directory
        elif one_dir and src.name.casefold() == dest.name.casefold():
            # A case-only rename (PLAN.md -> plan.md) on a case-insensitive file
            # system: the destination IS the source, so step through a free name.
            src = src.rename(_free_name(src, ".renaming"))
        else:
            src.unlink()  # a hard link
            return dest
    elif dest.is_file() and _is_retired_shim(src, dest.name):
        src.unlink()
        return None
    elif os.path.lexists(dest):
        dest = _free_name(dest, ".new")
    shutil.move(str(src), str(dest))
    return dest


def _move_link(link: Path, dest: Path, aim: Path) -> bool:
    """Move a symlink if it still reaches *aim* from *dest*; drop it if *dest* is the file it names."""
    if os.path.lexists(dest):
        redundant = not dest.is_symlink() and link.exists() and dest.samefile(link)
        if redundant:
            link.unlink()
        return redundant
    if not aim.exists() or os.path.realpath(dest.parent / os.readlink(link)) != str(aim):
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    link.rename(dest)
    return True


def _move_links(
    links: dict[Path, Path], home: Path, root: Path, landed: dict[str, Path]
) -> list[Path]:
    """Move each of *links* (to its new path) once its target is in place; return the ones that stay.

    *home* and *root* are the real old and new directories, *landed* the files already moved.
    """
    aims: dict[Path, Path] = {}
    for link in links:
        was = Path(os.path.realpath(link))
        inside = root / was.relative_to(home) if was.is_relative_to(home) else was
        aims[link] = landed.get(str(was), inside)
    waiting = list(links)
    # A link to a link can only follow it, so repeat while one moves.
    while left := [ln for ln in waiting if not _move_link(ln, links[ln], aims[ln])]:
        if len(left) == len(waiting):
            break
        waiting = left
    return left


def _one_directory(src: Path, dest: Path) -> bool:
    """True when nothing is left to move because *src* and *dest* are one directory; drop a spare link."""
    if not (src.is_dir() and dest.is_dir() and src.samefile(dest)):
        return False
    if src.is_symlink() and not dest.is_symlink():
        src.unlink()
    elif dest.is_symlink() and not src.is_symlink():
        dest.unlink()
        return False
    return True


def _print_not_moved(target: Path, src: Path, dest: Path, end: Path | None) -> None:
    """Say where a file that did not land at *dest* is: parked at *end*, or still at *src*."""
    was, kept = src.relative_to(target), dest.relative_to(target)
    if end is not None:
        parked = end.relative_to(target)
        print(f"kept both: {was} is now {parked}, because {kept} already existed.")
        print(f"  Merge what you need into {kept}, then delete {parked}.")
    elif src.exists():
        print(f"left in place: {was} ({kept.parent} is a link to its directory)")


def _drop_empty(paths: list[Path]) -> None:
    """Remove each of *paths* that is a directory with nothing in it, the deepest first."""
    for d in sorted(paths, reverse=True):
        if d.is_dir() and not any(d.iterdir()):
            d.rmdir()


def _move_renamed(target: Path, old: str, new: str) -> dict[str, str]:
    """Move *old* to *new* under *target*, a directory file by file; return ``{old: new}`` per file.

    Never clobbers. A file parked beside an occupied name is printed and left out of the
    result, so no gate's baseline can hide it.
    """
    src_root, dest_root = target / old, target / new
    if _one_directory(src_root, dest_root):
        return {}
    walk = src_root.is_dir() and not src_root.is_symlink()
    entries = sorted(src_root.rglob("*")) if walk else [src_root]
    new_path = {p: dest_root / p.relative_to(src_root) if walk else dest_root for p in entries}
    links = {p: dest for p, dest in new_path.items() if p.is_symlink()}
    home = Path(os.path.realpath(src_root if walk else src_root.parent))
    root = Path(os.path.realpath(dest_root if walk else dest_root.parent))
    moved: dict[str, str] = {}
    landed: dict[str, Path] = {}
    src = src_root
    try:
        for src, dest in new_path.items():
            if src in links or src.is_dir():
                continue
            was = os.path.realpath(src)
            end = _move_file(src, dest)
            if end is not None:
                landed[was] = Path(os.path.realpath(end))
            if end == dest:
                moved[src.relative_to(target).as_posix()] = dest.relative_to(target).as_posix()
            else:
                _print_not_moved(target, src, dest, end)
        for link in _move_links(links, home, root, landed):
            state = "cannot move with its target" if link.exists() else "its target is not there"
            print(f"left in place: {link.relative_to(target)} -> {os.readlink(link)} ({state})")
        _drop_empty([src_root, *(p for p in entries if p not in links)] if walk else [])
    except OSError as exc:
        msg = f"cannot move {src.relative_to(target)} to {new}: {exc}"
        raise UpgradeError(msg) from exc
    return moved


_MD_LINK = re.compile(r"\]\(\s*<?([^)\s>]+)|^ {0,3}\[[^\]]+\]:\s*<?([^\s>]+)", re.MULTILINE)
_DEAD_LINKS_SHOWN = 50


def _links(page: Path) -> set[str]:
    """Return the link targets in a Markdown *page*, each without its ``#fragment``."""
    found = _MD_LINK.findall(page.read_text(encoding="utf-8", errors="replace"))
    return {(inline or ref).split("#", 1)[0] for inline, ref in found} - {""}


def _resolves(page: Path, link: str) -> bool:
    return not link.startswith("/") and os.path.exists(page.parent / unquote(link))


def _git_files(target: Path, *args: str) -> list[str] | None:
    """The names ``git ls-files`` prints, also those that are not UTF-8; ``None`` without git."""
    cmd = ["git", "ls-files", "-z", *args]
    try:
        proc = subprocess.run(cmd, cwd=target, capture_output=True, check=False)
    except OSError:
        return None
    if proc.returncode != 0:
        return None
    return [os.fsdecode(name) for name in proc.stdout.split(b"\0") if name]


def _live_links(target: Path) -> set[tuple[str, str]] | None:
    """Every ``(page, link)`` in tracked Markdown whose relative link works now; ``None`` without git."""
    listed = _git_files(target, "--", "*.md")
    if listed is None:
        return None
    pages = [rel for rel in listed if (target / rel).is_file()]
    return {(p, ln) for p in pages for ln in _links(target / p) if _resolves(target / p, ln)}


def _print_dead_links(target: Path, moves: _Moves) -> None:
    """Name each relative Markdown link that worked before the renames and is dead now (yard#1168).

    The text is the owner's, so nothing is rewritten. Call after the drift is applied: the
    template's own pages are refreshed by then.
    """
    if not moves.rows:
        return
    if moves.links is None:
        print("links not checked: git lists no files here, so look for links to the renamed paths")
        return
    worked: dict[str, set[str]] = {}
    for page, link in moves.links:
        worked.setdefault(moves.files.get(page, page), set()).add(link)
    dead = sorted(
        (page, link)
        for page, links in worked.items()
        if (target / page).is_file()
        for link in links & _links(target / page)
        if not _resolves(target / page, link)
    )
    if dead:
        print(f"{len(dead)} link(s) worked before the renames and are dead now; fix them by hand:")
        for page, link in dead[:_DEAD_LINKS_SHOWN]:
            print(f"  {page} -> {link}")
        if len(dead) > _DEAD_LINKS_SHOWN:
            print(f"  ... and {len(dead) - _DEAD_LINKS_SHOWN} more")


#: Files the upgrade may edit: their lines run scripts and may be the owner's (yard#1169).
_CALLER_FILES = (
    "justfile",
    "Justfile",
    ".justfile",
    ".github/CODEOWNERS",
    ".agents/settings.json",
    ".codex/hooks.json",
    ".devcontainer/post-create.sh",
)
_CALLER_GLOBS = (".github/workflows/*.yml", ".github/workflows/*.yaml", ".github/hooks/*")
_PROSE_SUFFIXES = frozenset({".md", ".mdx", ".rst", ".txt", ".adoc"})
# History, locks, generated baselines and the lists of old names: stale there by design.
_NOT_SCANNED = re.compile(
    r"(?:^|/)(?:\.env[^/]*|CHANGELOG[^/]*|[^/]*\.(?:lock|baseline)|[^/]*-lock\.(?:json|yaml))$"
    r"|^vendor/naming/registry/renames\.tsv$|^\.(?:agents|claude)/(?:config\.yaml|\.upgrade-base\.json)$"
)
_SCAN_LIMIT = 1_000_000  # bytes; nothing hand-written is larger


def _is_caller(name: str) -> bool:
    return name in _CALLER_FILES or any(
        PurePosixPath(name).parent == PurePosixPath(g).parent and fnmatch.fnmatch(name, g)
        for g in _CALLER_GLOBS
    )


def _report_order(name: str) -> tuple[int, str]:
    """Callers first, then other code and config, prose last: the report is cut at the end."""
    if _is_caller(name):
        return 0, name
    return (2 if PurePosixPath(name).suffix in _PROSE_SUFFIXES else 1), name


def _call_style(name: str) -> str:
    if name.startswith((".github/workflows/", ".github/actions/")):
        return "workflow"
    path = PurePosixPath(name)
    return "justfile" if path.name.lower().endswith("justfile") or path.suffix == ".just" else ""


def _project_files(target: Path) -> set[str]:
    """What git tracks or would add; every file where git lists none (no work tree, or ignored)."""
    found = set(_git_files(target, "--cached", "--others", "--exclude-standard") or ())
    found |= {name for name in _CALLER_FILES if found and _exists_as_spelled(target, name)}
    if not found:
        for here, dirs, files in os.walk(target):
            dirs[:] = [d for d in dirs if d not in {".git", ".venv", "node_modules"}]
            found |= {(Path(here) / f).relative_to(target).as_posix() for f in files}
    # A listing stops at a linked directory; hooks and workflows behind one still run.
    for linked in (target / ".github" / d for d in ("hooks", "workflows")):
        if linked.is_symlink():
            found |= {p.relative_to(target).as_posix() for p in linked.glob("*")}
    return found


def _scan_files(target: Path, moves: dict[str, str]) -> list[tuple[Path, str]]:
    """``(file, name it has after the run)`` for each file that may mention a script."""
    found: list[tuple[Path, str]] = []
    listed = _project_files(target)
    # Git keeps the old spelling of a case-only rename, and a folding disk still opens it.
    for stale in [r for r in listed if (new := renamed(r)) and new.lower() == r.lower()]:
        if not _exists_as_spelled(target, stale):
            listed = (listed - {stale}) | {renamed(stale) or stale}
    for rel in listed:
        name = moves.get(rel, rel)
        # Most of `.claude/` mirrors `.agents/`; a file with no counterpart is the owner's.
        mirrored = rel.startswith(".claude/") and rel not in moves
        if mirrored and (target / ".agents" / rel.removeprefix(".claude/")).is_file():
            continue
        path = target / rel
        if not _NOT_SCANNED.search(name) and not _is_sibling(path) and path.is_file():
            found.append((path, name))
    return sorted(found, key=lambda item: _report_order(item[1]))


@dataclass
class _Callers:
    """What a scan needs: what the project held, what was rendered, what is about to move."""

    target: Path
    had: set[str]  #: the script paths the project held before this run
    staging: Path
    manifest: dict[str, str]
    moves: dict[str, str] = field(default_factory=dict)  #: still to move, old path to new

    def _there(self, rel: str) -> bool:
        """True when *rel* will exist once the pending moves are done."""
        if rel in self.moves.values():
            return True
        return rel not in self.moves and os.path.lexists(self.target / rel)

    def _decide(self, call: ScriptCall, *, edit: bool) -> str:
        old = f".agents/{call.kind}/{call.old}"
        if self._there(old):
            return "leave"
        arrived = self._there(f".agents/{call.kind}/{call.new}")
        if edit and call.own_path and arrived:
            return "rewrite"
        # A longer path that leads to a file of the project's own is not stale.
        longer = call.token != call.old and call.token not in self.moves
        if longer and (self.target / call.token).is_file():
            return "leave"
        return "report" if arrived or old in self.had else "leave"

    def _takes_render(self, name: str, data: bytes, base: dict[str, str]) -> bool:
        recorded = self.manifest.get(name) == _hash_bytes(data)
        return recorded and not _differs_from_base(Path(name), base, data)

    def _is_retired(self, name: str, data: bytes, base: dict[str, str]) -> bool:
        """True for a file the template shipped, no longer renders, and nobody edited."""
        if (self.staging / name).is_file():
            return False
        if name in base:
            return _decode(data) == base[name]
        return self.manifest.get(name) == _hash_bytes(data)

    def _retire(self, mode: str, path: Path, name: str, data: bytes) -> None:
        """Spell the new names in a retired file, which no render will ever refresh."""
        text = rename_mentions(data.decode("utf-8", errors="surrogateescape"))
        if mode == "write":
            out = text.encode("utf-8", errors="surrogateescape")
            try:
                path.write_bytes(out)
            except OSError:
                return
            # The base follows, so the file still counts as unedited.
            base, decoded = read_base(self.target), _decode(out)
            if name in base and decoded is not None:
                write_base(self.target, base | {name: decoded})
        verb = "rewrote" if mode == "write" else "would rewrite"
        print(f"{verb} renamed script names in {name} (no longer shipped, unedited)")

    def _merge(self, name: str, base: dict[str, str], ours: str) -> tuple[str, bool] | None:
        """``(text, clean)`` as the upgrade would merge *ours*; None where it merges nothing."""
        fresh, before = self.staging / name, base.get(name)
        if before is None or not fresh.is_file():
            return None
        theirs = _decode(fresh.read_bytes())
        if theirs is None:
            return None
        merged, clean = _three_way_merge(before, ours, theirs)
        if clean:
            merged = _repair_merge(Path(name), merged, ours, self.target)
            clean = not _merge_problem(Path(name), merged)
        return merged, clean

    def _breaks_merge(self, name: str, base: dict[str, str], before: str, after: str) -> bool:
        """True when the template merges into *before* and no longer into *after*."""
        was, now = self._merge(name, base, before), self._merge(name, base, after)
        return was is not None and now is not None and was[1] and not now[1]

    def scan(self, mode: str) -> list[str]:
        """Return ``path:line: old name`` for each stale mention, editing by *mode*.

        ``write`` edits the owner's callers and ``preview`` says which it would, changing
        only the old name in a full ``.agents/`` path. An unedited file the template no
        longer ships is the upgrade's own text, so every file name in it changes.
        ``report`` edits nothing. A file under ``preserve:``, a link and any other file
        that is only read are never edited, nor is one whose template merge the edit
        would turn into a conflict.
        """
        preserve = read_preserve_globs(self.target)
        # Apply has renamed these entries by now; a dry run has not.
        preserve += [rename_mentions(glob) for glob in preserve]
        root = self.target.resolve()
        base = _current_base(self.target)
        keep = functools.partial(self._decide, edit=False)
        stale: list[str] = []
        for path, name in _scan_files(self.target, self.moves):
            data = self._mentioning(path, name)
            if data is None:
                continue
            owned = not _is_preserved(Path(name), preserve)
            linked = path.is_symlink() or not path.resolve().is_relative_to(root)
            if mode != "report" and owned and not linked and self._is_retired(name, data, base):
                self._retire(mode, path, name, data)
                continue
            if mode != "report" and self._takes_render(name, data, base):
                continue
            # Bytes in and out: line endings and everything but the name stay as they were.
            text = data.decode("utf-8", errors="surrogateescape")
            if mode != "report" and _is_caller(name) and owned and not linked:
                text = self._edited(mode, path, name, base, text)
            if mode == "write":
                continue
            if mode == "preview" and owned:
                merged = self._merge(name, base, text)
                if merged is not None and merged[1]:
                    text = merged[0]
            reported = rewrite_script_calls(text, keep, _call_style(name))[1]
            stale += [f"{name}:{line}: {call.old}" for line, call in reported]
        return stale

    def _mentioning(self, path: Path, name: str) -> bytes | None:
        """The bytes of a text file that names an old script and is not simply the render."""
        try:
            if path.stat().st_size > _SCAN_LIMIT:
                return None
            data = path.read_bytes()
        except OSError:
            return None
        text = data.decode("utf-8", errors="surrogateescape")
        if b"\0" in data or rename_mentions(text) == text:
            return None
        fresh = self.staging / name
        return None if fresh.is_file() and data == fresh.read_bytes() else data

    def _edited(self, mode: str, path: Path, name: str, base: dict[str, str], text: str) -> str:
        """Point the calls in *text* at the new names, on disk in ``write``; return the result."""
        edit = functools.partial(self._decide, edit=True)
        moved = rewrite_script_calls(text, edit, _call_style(name))[0]
        if moved == text or self._breaks_merge(name, base, text, moved):
            return text
        try:
            if mode == "write":
                path.write_bytes(moved.encode("utf-8", errors="surrogateescape"))
        except OSError:
            return text
        print(f"{'rewrote' if mode == 'write' else 'would rewrite'} renamed script names in {name}")
        return moved


def _old_script_files(target: Path) -> set[str]:
    """The scripts and hooks on disk, for a project whose record does not list them."""
    return {
        p.relative_to(target).as_posix()
        for kind in ("hooks", "scripts")
        for p in (target / ".agents" / kind).glob("*")
    }


def _report_callers(callers: _Callers, *, applied: bool) -> None:
    """Name what still calls an old script; on a dry run, predict what the run would leave."""
    if not applied:
        callers.moves = _pending_moves(callers.target)
    _print_stale_callers(callers.scan("report" if applied else "preview"))


def _print_stale_callers(stale: list[str]) -> None:
    if not stale:
        return
    shown = "".join(f"  {ref}\n" for ref in stale[:_DEAD_LINKS_SHOWN])
    shown = shown.encode("utf-8", "backslashreplace").decode("utf-8")  # a name that is not UTF-8
    if len(stale) > _DEAD_LINKS_SHOWN:
        shown += f"  ... and {len(stale) - _DEAD_LINKS_SHOWN} more\n"
    sys.stderr.write(
        f"note: {len(stale)} mention(s) still name a script by its old name, and the upgrade"
        f" does not rewrite them; edit them by hand:\n{shown}"
    )


def _migrate_renamed_paths(target: Path) -> _Moves:
    """Move every renamed template path the project still has to its new name (naming standard, 1.2.3).

    The same move-then-re-measure as :func:`_migrate_legacy_tree`: after the move the
    file sits where the render puts it, so the drift engine merges it rather than writing
    the fresh template over a hand-edit. Unmanaged files inside a renamed directory move
    with it. The merge base is re-keyed on disk too, so it does not keep dead names.
    Call only on an apply, past the consent gate.
    """
    moves = _Moves(planned_renames(target))
    if not moves.rows:
        return moves
    from rich.console import Console

    console = Console()
    moves.links = _live_links(target)
    for old, new in moves.rows:
        done = _move_renamed(target, old, new)
        # A file renamed inside a directory that then moves keeps its first name as the key.
        first = {now: was for was, now in moves.files.items()}
        moves.files |= {first.get(was, was): now for was, now in done.items()}
        if done:
            console.print(f"[green]renamed[/green] {old} → {new} ({len(done)} file(s))")
    base = read_base(target)
    if base:
        write_base(target, _rekey_renamed(base))
    # config.yaml is the owner's file, never re-rendered, but its template-written
    # comments name the scripts: the one text edit the rename makes there.
    config = scaffold_record_path(target)
    if config.is_file():
        text = config.read_text(encoding="utf-8")
        if (moved := rename_mentions(text)) != text:
            config.write_text(moved, encoding="utf-8", newline="\n")
    return moves


def scaffold_record_path(target: Path) -> Path:
    """Locate *target*'s scaffold record, tolerating the pre-PI-606 location.

    The `.claude/` -> `.agents/` rename shipped in v1.0.1, moving the record from
    `.claude/config.yaml` to `.agents/config.yaml`. Reading only the new path
    stranded every scaffold from v1.0.0 and earlier: `upgrade` could not find their
    record and declared them never scaffolded, so the one upgrade that most needed
    to run was the only one that could not (PI-813).

    This resolver only *reads*. The record is excluded from the managed drift set,
    so a re-render never recreates it at the new path — `--apply` migrates it with
    an explicit move (`_migrate_legacy_tree`). When neither path exists, the
    canonical one is returned so the error names the location a current project
    should have.
    """
    current = target / _CONFIG_REL
    if current.exists():
        return current
    legacy = target / _LEGACY_CONFIG_REL
    if legacy.exists():
        return legacy
    return current


# Variables that pre-record config files cannot recover; filled with the
# scaffolder's defaults during migration (see read_scaffold_record).
_MIGRATION_DEFAULTS = {
    "project_init_url": "https://github.com/VytCepas/project-init",
    "project_init_repo": "VytCepas/project-init",
    "project_init_repo_url": "https://github.com/VytCepas/project-init.git",
    "project_init_github": "true",
    "project_init_enterprise": "",
    "project_init_host": "github.com",
    "project_init_plugin_version": "0.1.0",
    "project_init_version_prev": "",
    "project_init_digest": "",
}

_LANGUAGE_FLAGS = ("python", "node", "go", "rust")


def _overlay_off_defaults() -> dict[str, str]:
    """Opt-in overlay + governance variables in their "off" state (PI-190).

    Records predating these features (PI-137/PI-145/PI-146, ADR-010 cutover)
    re-render faithfully with them off. One source so migration and backfill
    can't disagree on the ~16 keys they otherwise hand-built identically.
    """
    from project_init.variables import ci_runner_variables

    return {
        "devcontainer": "",
        "mise": "",
        "vscode": "",
        "agents": "claude",
        "codex": "",
        "antigravity": "",
        "cursor": "",
        "amp": "",
        "junie": "",
        "ollama": "",
        "multi_agent": "",
        "other_agents": "",
        "plugin_mode": "",
        "no_plugin": "true",
        "profile": "individual",
        # ADR-031: hard for every profile. A record that predates the field
        # never chose a lower posture, so it gets the default, not advisory.
        "enforcement": "hard",
        "is_enforcement_lowered": "",
        # #1226: a project that never chose keeps GitHub's machines. Moved without a
        # registered runner, its checks would queue and never start.
        **ci_runner_variables("hosted"),
        "no_egress": "",
        "egress_ok": "true",
        # Single trunk: feature PRs target the default branch.
        "base_branch": "main",
        # Delivery model (ADR-015): records predating the delivery question are
        # faithfully "prototype" (no env/CI/release bundle was emitted then).
        "delivery": "prototype",
        "delivery_library": "",
        "delivery_service": "",
        # Deploy overlay (ADR-015): off for records predating the deploy question.
        # Identity fields (PI-899) default empty/static — pre-deploy records
        # never rendered the service block, so these are never consumed there.
        "deploy_app": "",
        "deploy_region": "us-central1",
        "deploy_health_url": "",
        "deploy_target": "none",
        "deploy_enabled": "",
        "deploy_container": "",
        "deploy_registry": "",
        "deploy_cloud_run": "",
        "deploy_fly": "",
        "deploy_k8s": "",
        # IaC overlay (ADR-015): off for records predating the iac question.
        "iac": "none",
        "iac_enabled": "",
        "cloud_oidc": "",
        # Multi-model overlay (ADR-016): off for records predating the question.
        "multi_model": "",
        # AI-governance overlay (ADR-018): off for records predating the question.
        "governance": "",
        # Observability overlay (ADR-019): off for records predating the question.
        "observability": "",
        "want_devcontainer": "",
        "project_owner": "",
        "license": "none",
        "license_mit": "",
        "license_apache": "",
        "license_proprietary": "",
        "python_floor": "3.11",
        # PI-954: pre-954 records carry no container base tag. Default it to the
        # floor, which is what the tag was before an exact pin could reach it.
        "python_image_tag": "3.11",
        # #847: pre-847 records carry no pin variable; empty means "never emit
        # .python-version" — read_scaffold_record recomputes it from the manifest.
        "python_version_pin": "",
        # #714: pre-714 records carry no review_cycles; re-render with the
        # default the wizard explains rather than dropping the key.
        "review_cycles": "2",
        # Co-Authored-By trailer (#888): off for records predating the question —
        # an upgrade must not start emitting a trailer a project never had. A
        # post-#888 record carries its own value, preserved by setdefault.
        "coauthor": "",
        "coauthor_off": "true",
    }


class UpgradeError(Exception):
    """Raised when the project cannot be upgraded (missing/invalid config)."""


@dataclass
class DriftReport:
    """Outcome of comparing a fresh render against the scaffolded project."""

    new: list[Path] = field(default_factory=list)
    changed: list[Path] = field(default_factory=list)
    conflicts: list[Path] = field(default_factory=list)
    merged: list[Path] = field(default_factory=list)  # user+upstream, 3-way auto-merged (#240)
    # Edited locally while the render still equals the recorded base: the template
    # has nothing new for them, so apply leaves them alone (#1033). Not drift.
    local_only: list[Path] = field(default_factory=list)
    no_base: list[Path] = field(default_factory=list)  # conflicts with no recorded base (#1033)
    skipped: list[Path] = field(default_factory=list)  # left drifted by interactive apply (#245)
    # Skipped 'changed' files (unedited old render): their recorded hash must be
    # carried into the new manifest so they stay a clean 'changed' next upgrade,
    # not a dropped-record conflict (#245, Codex review).
    skipped_unedited: list[Path] = field(default_factory=list)
    removed: list[Path] = field(default_factory=list)
    # Recorded, missing, and left missing: the owner deleted them (yard#1169).
    deleted: list[Path] = field(default_factory=list)
    diffs: dict[Path, str] = field(default_factory=dict)
    merge_results: dict[Path, str] = field(default_factory=dict)  # merged text per #240 file
    conflict_reasons: dict[Path, str] = field(default_factory=dict)  # why a clean merge was refused
    rendered: list[Path] = field(default_factory=list)  # full staging render
    migrated: bool = False  # True when no scaffold record existed

    @property
    def has_drift(self) -> bool:
        """True when at least one file differs from the fresh render."""
        return bool(self.new or self.changed or self.conflicts or self.merged or self.removed)


# Canonical implementation lives in scaffold.py (shared with the re-scaffold
# protection path, 2026-07 review C1); keep the local name for existing callers.
_hash_bytes = hash_bytes


# --- 3-way merge base store (#240) -----------------------------------------

# Sidecar holding the exact bytes each managed file was last rendered as — the
# *base* leg for a 3-way merge (base / ours=current file / theirs=new render).
# Kept out of config.yaml so the hand-editable record stays small (#296); a
# single pretty-printed JSON file gives per-file granularity in an upgrade diff
# (#241). Text only — files that don't decode as UTF-8 are omitted and fall back
# to the ``.new`` sibling path on conflict.
_BASE_REL = Path(".agents/.upgrade-base.json")
# The sidecar's pre-PI-606 home, alongside the legacy record (PI-813).
_LEGACY_BASE_REL = Path(".claude/.upgrade-base.json")


def upgrade_base_path(target: Path) -> Path:
    """Locate the merge-base sidecar, tolerating the pre-PI-606 ``.claude/`` home.

    Reading only the new path made a legacy project's sidecar invisible, and
    ``read_base`` swallows that as a plain missing file — so every 3-way merge
    silently lost its base and every user edit degraded into a conflict. The
    failure is invisible precisely because the sidecar is optional (PI-813).
    """
    current = target / _BASE_REL
    if current.exists():
        return current
    legacy = target / _LEGACY_BASE_REL
    if legacy.exists():
        return legacy
    return current


def read_base(target: Path) -> dict[str, str]:
    """Return the recorded ``{rel: rendered-text}`` merge base, or ``{}``.

    The sidecar is hand-editable JSON, so non-string keys/values are filtered
    out — a corrupted entry must not later reach the merge engine as a non-text
    base and crash the upgrade (#240 review).
    """
    path = upgrade_base_path(target)
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(value, dict):
        return {}
    return {k: v for k, v in value.items() if isinstance(k, str) and isinstance(v, str)}


def write_base(target: Path, base: dict[str, str]) -> None:
    """Persist the ``{rel: rendered-text}`` merge base sidecar (sorted, pretty)."""
    if not scaffold_record_path(target).exists():
        return  # not a scaffolded project — nothing to anchor the base to
    path = target / _BASE_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(base, sort_keys=True, indent=2) + "\n"
    path.write_text(text, encoding="utf-8", newline="\n")  # LF on all hosts (PI-362)
    # `.claude/` holds a projected copy; --adopt-base does not re-project (yard#1168).
    copy = target / _LEGACY_BASE_REL
    if copy.is_file() and not copy.is_symlink() and not copy.parent.is_symlink():
        copy.write_text(text, encoding="utf-8", newline="\n")


def _decode(data: bytes) -> str | None:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _git_three_way(base: str, ours: str, theirs: str) -> tuple[str, bool] | None:
    """Merge with ``git merge-file``; ``(merged, clean)`` or None if git absent.

    Merges the upstream (base→theirs) change into the user's file (ours). A clean
    merge exits 0; a conflicted one exits with the conflict count and emits
    ``<<<<<<<``/``>>>>>>>`` markers; anything else is treated as unusable (None),
    falling back to the difflib merge.
    """
    with tempfile.TemporaryDirectory(prefix="project-init-merge-") as d:
        bp, op, tp = Path(d) / "base", Path(d) / "ours", Path(d) / "theirs"
        bp.write_text(base, encoding="utf-8")
        op.write_text(ours, encoding="utf-8")
        tp.write_text(theirs, encoding="utf-8")
        try:
            r = subprocess.run(
                [
                    "git",
                    "merge-file",
                    "-p",
                    "-L",
                    "current",
                    "-L",
                    "base",
                    "-L",
                    "upgrade",
                    str(op),
                    str(bp),
                    str(tp),
                ],
                capture_output=True,
                text=True,
            )
        except OSError:
            return None  # git not installed
        if r.returncode == 0:
            return r.stdout, True
        if 0 < r.returncode < 128:
            return r.stdout, False
        return None  # git error — let the caller fall back


def _line_index_map(base_l: list[str], other_l: list[str]) -> dict[int, int]:
    """Map base line index -> other line index for lines equal in both."""
    sm = difflib.SequenceMatcher(None, base_l, other_l, autojunk=False)
    mapping: dict[int, int] = {}
    for a, b, size in sm.get_matching_blocks():
        for k in range(size):
            mapping[a + k] = b + k
    return mapping


def _resolve_segment(b: list[str], o: list[str], t: list[str]) -> tuple[list[str], bool]:
    """Resolve one between-anchors segment; ``(lines, conflict)``."""
    if o == t:
        return o, False  # both sides made the same edit (or none)
    if o == b:
        return t, False  # ours unchanged here -> take upstream
    if t == b:
        return o, False  # upstream unchanged here -> keep user's edit
    markers = ["<<<<<<< current\n", *o, "=======\n", *t, ">>>>>>> upgrade\n"]
    return markers, True


def _difflib_three_way(base: str, ours: str, theirs: str) -> tuple[str, bool]:
    """Line-level 3-way merge with no git dependency; ``(merged, clean)``.

    Anchors on base lines that survive unchanged in *both* ours and theirs, then
    resolves each segment between anchors: a one-sided edit is taken verbatim, an
    identical two-sided edit collapses, and a genuine overlap is wrapped in
    conflict markers. Conservative — it never silently drops either side.
    """
    base_l = base.splitlines(keepends=True)
    ours_l = ours.splitlines(keepends=True)
    theirs_l = theirs.splitlines(keepends=True)
    om = _line_index_map(base_l, ours_l)
    tm = _line_index_map(base_l, theirs_l)
    stable = sorted(i for i in om if i in tm)
    anchors = [(-1, -1, -1)]
    anchors += [(i, om[i], tm[i]) for i in stable]
    anchors.append((len(base_l), len(ours_l), len(theirs_l)))

    out: list[str] = []
    clean = True
    # Pairwise over consecutive anchors — anchors[1:] is intentionally shorter.
    for (pb, po, pt), (cb, co, ct) in zip(anchors, anchors[1:], strict=False):
        seg, conflict = _resolve_segment(
            base_l[pb + 1 : cb], ours_l[po + 1 : co], theirs_l[pt + 1 : ct]
        )
        out.extend(seg)
        clean = clean and not conflict
        if cb < len(base_l):  # emit the stable anchor line itself
            out.append(base_l[cb])
    return "".join(out), clean


def _dominant_newline(text: str) -> str:
    r"""Return the user file's prevailing line ending (``\r\n`` or ``\n``)."""
    crlf = text.count("\r\n")
    return "\r\n" if crlf and crlf >= (text.count("\n") - crlf) else "\n"


def _three_way_merge(base: str, ours: str, theirs: str) -> tuple[str, bool]:
    """3-way merge via git, falling back to a pure-Python line merge.

    The merge runs on LF-normalized inputs, then the result is restored to the
    user file's dominant line ending — otherwise a clean merge into a CRLF file
    silently rewrites the whole file to LF (git merge-file captured with
    ``text=True`` normalizes newlines), showing up as a full-file diff for
    Windows users (2026-07 review).
    """
    newline = _dominant_newline(ours)
    nb, no, nt = (s.replace("\r\n", "\n") for s in (base, ours, theirs))
    merged, clean = _git_three_way(nb, no, nt) or _difflib_three_way(nb, no, nt)
    if newline == "\r\n":
        merged = merged.replace("\n", "\r\n")
    return merged, clean


_JUSTFILE_NAMES = frozenset({"justfile", ".justfile"})
# A recipe head: the name, then any parameters (`a`, `a="x:y"`, `+a`, `*a`, `$a`), then a
# colon that is not `:=`. Parameters may hold `=` and `:` (yard#1162 #7 review).
_RECIPE_HEAD = re.compile(r"^@?([A-Za-z_][A-Za-z0-9_-]*)(?:\s[^\n]*?)?:(?!=)")
_ASSIGNMENT = re.compile(r"^(?:export\s+)?[A-Za-z_][A-Za-z0-9_-]*\s*:=")
_NOT_RECIPE = ("set ", "alias ", "export ", "import ", "mod ")


def _recipe_name(line: str) -> str | None:
    """The recipe a top-level justfile *line* opens, or None for any other line."""
    if line[:1] in (" ", "\t", "#", "[") or line.startswith(_NOT_RECIPE) or _ASSIGNMENT.match(line):
        return None
    m = _RECIPE_HEAD.match(line)
    return m.group(1) if m else None


def _merge_problem(rel: Path, merged: str) -> str | None:
    """Why a text-clean merge of *rel* is still unusable, or None (yard#1154).

    A line merge is blind to structure: two sides that each add the same TOML table or
    just recipe at different places merge "cleanly" into a file its tool rejects.
    """
    name = rel.name
    if name.endswith(".toml"):
        try:
            tomllib.loads(merged)
        except tomllib.TOMLDecodeError as exc:
            return f"merged TOML does not parse ({exc})"
    elif name in _JUSTFILE_NAMES or name.endswith(".just"):
        seen: set[str] = set()
        for line in merged.splitlines():
            if recipe := _recipe_name(line):
                if recipe in seen:
                    return f"recipe `{recipe}` is defined twice"
                seen.add(recipe)
    return None


_TOML_TABLE = re.compile(r"^\s*\[([^\[\]]+)\]\s*(?:#.*)?$")
_TOML_KEY = re.compile(r"^\s*([A-Za-z0-9_.\"'-]+)\s*=")


def _toml_sections(text: str) -> list[tuple[str | None, list[str]]]:
    """Split TOML *text* into (table name or None for the preamble, its lines incl. header)."""
    sections: list[tuple[str | None, list[str]]] = [(None, [])]
    for line in text.splitlines():
        m = _TOML_TABLE.match(line)
        if m:
            sections.append((m.group(1).strip(), [line]))
        else:
            sections[-1][1].append(line)
    return sections


def _dedupe_keys(table: list[str], own: set[str]) -> list[str]:
    """*table*'s lines with each key once: the project's own line where both sides set it."""
    keep: list[str | None] = list(table)
    seen: dict[str, int] = {}
    for i, line in enumerate(table):
        m = _TOML_KEY.match(line)
        if not m:
            continue
        j = seen.setdefault(m.group(1), i)
        if j == i:
            continue
        if line in own and table[j] not in own:
            keep[j], seen[m.group(1)] = None, i
        else:
            keep[i] = None
    return [ln for ln in keep if ln is not None]


def _fold_toml_tables(merged: str, ours: str) -> str:
    """Fold a table both sides added into its first occurrence (yard#1162 #1).

    A repo whose bunfig.toml already had ``[install]`` got the template's ``[install]``
    appended by the line merge, and TOML rejects a table defined twice. A key both
    define keeps the project's own line.
    """
    own = set(ours.splitlines())
    first: dict[str, list[str]] = {}
    out: list[list[str]] = []
    for name, lines in _toml_sections(merged):
        if name is None or name not in first:
            if name is not None:
                first[name] = lines
            out.append(lines)
            continue
        body = lines[1:]
        while body and not body[-1].strip():
            body.pop()
        table = first[name]
        tail = len(table)
        while tail > 1 and not table[tail - 1].strip():
            tail -= 1
        table[tail:tail] = body
        table[:] = _dedupe_keys(table, own)
    return "\n".join(line for block in out for line in block) + "\n"


def _recipe_blocks(text: str) -> list[tuple[str | None, list[str]]]:
    """Split a justfile into (recipe name or None, lines); a recipe's attributes and comments lead it."""
    blocks: list[tuple[str | None, list[str]]] = [(None, [])]
    lead: list[str] = []
    for line in text.splitlines():
        if name := _recipe_name(line):
            blocks.append((name, [*lead, line]))
            lead = []
        elif line.startswith(("#", "[")) or not line.strip():
            lead.append(line)
        elif line.startswith((" ", "\t")) and blocks[-1][0] is not None and not lead:
            blocks[-1][1].append(line)
        else:
            blocks[-1][1].extend([*lead, line])
            lead = []
    blocks[-1][1].extend(lead)
    return blocks


def _drop_duplicate_recipes(merged: str, ours: str) -> str:
    """Keep the project's own recipe where the template adds one of the same name (yard#1162 #7)."""
    own = {name: "\n".join(lines).strip() for name, lines in _recipe_blocks(ours) if name}
    blocks = _recipe_blocks(merged)
    counts: dict[str, int] = {}
    for name, _ in blocks:
        if name:
            counts[name] = counts.get(name, 0) + 1
    out = []
    for name, lines in blocks:
        if name and counts[name] > 1 and name in own and "\n".join(lines).strip() != own[name]:
            counts[name] -= 1
            continue
        out.append(lines)
    return "\n".join(line for block in out for line in block) + "\n"


def _warn_if_dead_negation(lines: list[str], negation: str, path: str) -> None:
    """Say so when a directory above *path* is excluded: git never looks inside it."""
    parts = path.split("/")
    for line in lines:
        if not line.strip() or line.lstrip().startswith(("#", "!")):
            continue
        if any(
            _gitignore_matches(line, "/".join(parts[:n]), is_dir=True) for n in range(1, len(parts))
        ):
            sys.stderr.write(
                f"warning: .gitignore keeps `{negation.strip()}`, but `{line.strip()}` excludes"
                " a directory above it, so git still ignores the file. Exclude that directory's"
                " contents instead of the directory itself.\n"
            )
            return


def _gitignore_matches(pattern: str, path: str, *, is_dir: bool = False) -> bool:
    """Whether a non-negated .gitignore *pattern* ignores *path* or a directory above it."""
    pat = pattern.strip()
    dir_only = pat.endswith("/")
    pat = pat.rstrip("/")
    anchored = "/" in pat
    rx = (
        re.escape(pat.lstrip("/"))
        .replace(r"\*\*", ".*")
        .replace(r"\*", "[^/]*")
        .replace(r"\?", "[^/]")
    )
    parts = path.split("/")
    for n in range(1, len(parts) + 1):
        if dir_only and n == len(parts) and not is_dir:
            break  # a `dir/` pattern names directories only
        candidates = ["/".join(parts[:n])] if anchored else [parts[n - 1]]
        if any(re.fullmatch(rx, c) for c in candidates):
            return True
    return False


def _keep_live_negations(merged: str, ours: str, target: Path) -> str:
    """Restore a ``!path`` the render dropped while *path* still exists (yard#1162 #6).

    The template stopped un-ignoring ``.vscode/mcp.json`` when it stopped shipping MCP
    servers; a project that keeps its own file would have it ignored again, silently.
    The line goes after the last pattern that ignores the path, since the last match
    wins; with none it goes at the end.
    """
    lines = merged.splitlines()
    have = set(lines)
    restored = False
    for line in ours.splitlines():
        path = line.strip()[1:].strip("/") if line.strip().startswith("!") else ""
        if not path or line in have or not (target / path).exists():
            continue
        hits = [
            i
            for i, ln in enumerate(lines)
            if ln.strip()
            and not ln.lstrip().startswith(("#", "!"))
            and _gitignore_matches(ln, path)
        ]
        lines.insert(hits[-1] + 1 if hits else len(lines), line)
        have.add(line)
        restored = True
        _warn_if_dead_negation(lines, line, path)
    return "\n".join(lines) + "\n" if restored else merged


def _kept_negations(rel: Path, current: bytes, new_bytes: bytes, target: Path) -> str | None:
    """The render of an unedited .gitignore with its live ``!path`` lines kept, or None."""
    if rel.name != ".gitignore":
        return None
    ours, theirs = _decode(current), _decode(new_bytes)
    if ours is None or theirs is None:
        return None
    kept = _keep_live_negations(theirs, ours, target)
    return None if kept == theirs else kept


def _repair_merge(rel: Path, merged: str, ours: str, target: Path) -> str:
    """A text-clean merge with the structure its tool needs; unchanged when nothing applies."""
    if rel.name.endswith(".toml"):
        try:
            tomllib.loads(merged)
        except tomllib.TOMLDecodeError:
            return _fold_toml_tables(merged, ours)
    elif rel.name in _JUSTFILE_NAMES or rel.name.endswith(".just"):
        if _merge_problem(rel, merged):
            return _drop_duplicate_recipes(merged, ours)
    elif rel.name == ".gitignore":
        return _keep_live_negations(merged, ours, target)
    return merged


def _is_preserved(rel: Path, preserve_globs: list[str] | None = None) -> bool:
    # KEEP IN SYNC with scaffold._should_preserve: this is the manifest-time
    # (path-only) view of the same governance/glob/README/preserve-dir policy
    # that _should_preserve applies at render-time (plus its disk-state and
    # config-record checks). If the two disagree about what is "managed", the
    # scaffold that refreshes a file and the upgrade that records it drift apart
    # — the exact README-parked-as-.new bug this classification fixes.
    if rel.as_posix() in _GOVERNANCE_USER_FILES:
        return True
    if _matches_preserve_glob(rel, preserve_globs or []):
        return True
    # Mirror scaffold._should_preserve: READMEs are template-owned and always
    # refreshed, even inside memory/vault (unless a user glob catches them
    # above). They must therefore be *managed* — recorded in the manifest and
    # drift-tracked — or a re-run would find no recorded hash, assume the user
    # owns them, and park every template-side README refresh as a `.new`
    # sibling plus a spurious conflict (2026-07 review).
    if rel.name in _ALWAYS_OVERWRITE:
        return False
    return any(part in _PRESERVE_DIRS for part in rel.parts)


def _strip_record(text: str) -> str:
    """Remove an existing scaffold record block (marker line to EOF)."""
    idx = text.find(_RECORD_MARKER)
    if idx == -1:
        return text
    return text[:idx].rstrip("\n") + "\n"


def write_scaffold_record(  # noqa: PLR0913 — the record's parts, keyword for the optional ones
    target: Path,
    preset_name: str,
    variables: dict[str, str],
    created: list[Path],
    *,
    write_merge_base: bool = True,
    kept: dict[str, str] | None = None,
) -> None:
    """Append/replace the scaffold record block in .agents/config.yaml.

    The manifest hashes the on-disk content of every rendered file so a later
    ``upgrade`` can tell user edits apart from upstream template changes.
    The values are single-line JSON — valid YAML, parseable with stdlib.

    When *write_merge_base* is set (the first-scaffold default), the exact
    rendered text of each managed file is also written to the merge-base sidecar
    (#240) so a later ``upgrade`` can 3-way-merge user edits. ``upgrade --apply``
    passes ``write_merge_base=False`` because it maintains the base itself —
    successfully-merged files must advance to the *new* render, not their
    (post-merge) on-disk bytes.
    """
    config_path = target / _CONFIG_REL
    if not config_path.exists():
        return

    preserve_globs = read_preserve_globs(target)
    manifest: dict[str, str] = dict(kept or {})
    base: dict[str, str] = {}
    for rel in sorted(set(created)):
        # A `.new`/`.new.N` sibling is a user-merge artifact (a render parked
        # next to a file we refused to clobber), not a managed file — recording
        # it would make the next upgrade report it as spurious `removed` drift
        # (PI-535).
        if rel == _CONFIG_REL or _is_preserved(rel, preserve_globs) or _is_sibling(rel):
            continue
        path = target / rel
        if path.is_file():
            data = path.read_bytes()
            manifest[rel.as_posix()] = _hash_bytes(data)
            text = _decode(data)
            if text is not None:
                base[rel.as_posix()] = text
    if write_merge_base:
        write_base(target, base)

    block = (
        f"\n{_RECORD_MARKER}\n"
        "scaffold:\n"
        f"  preset: {preset_name}\n"
        f"  variables: {json.dumps(variables, sort_keys=True)}\n"
        f"  manifest: {json.dumps(manifest, sort_keys=True)}\n"
    )
    text = _strip_record(config_path.read_text(encoding="utf-8"))
    config_path.write_text(text + block, encoding="utf-8", newline="\n")  # LF on all hosts (PI-362)


def _scalar(line: str) -> str:
    """Extract a plain `key: value` scalar, stripping quotes and comments."""
    value = line.split(":", 1)[1].strip()
    if not value.startswith(('"', "'")):
        value = value.split("#", 1)[0].strip()
    return value.strip("\"'")


def _str_map(raw: object) -> dict[str, str] | None:
    """Accept a json.loads result as a record field only if it is flat str->str.

    config.yaml is hand-editable, so json can return a non-dict or a dict with
    non-string keys/values; those are malformed, and returning None here makes
    ``_parse_record_block`` raise ``UpgradeError`` rather than leak a non-str
    value that later crashes code assuming string template variables/hashes
    (Copilot review). Unlike ``read_base`` (which filters bad merge-base
    entries), a record must fail loud — a dropped variable would mis-scaffold.
    """
    if not isinstance(raw, dict):
        return None
    if not all(isinstance(k, str) and isinstance(v, str) for k, v in raw.items()):
        return None
    return dict(raw)


def _record_block_lines(lines: list[str]) -> Iterator[tuple[int, str]]:
    """Yield ``(index, line)`` for each line inside the ``scaffold:`` mapping of the record.

    The one definition of "inside the record", shared by the reader
    (:func:`_record_fields`) and the writer (:func:`_replace_manifest_line`) so a
    write can only ever hit a line the reader read (PI-1137).
    """
    in_block = False
    for i, line in enumerate(lines):
        if line.startswith("scaffold:"):
            in_block = True
            continue
        if not in_block:
            continue
        if line.strip() and not line.startswith(" "):
            return  # the scaffold mapping ended
        yield i, line


def _record_fields(
    lines: list[str],
) -> tuple[str | None, dict[str, str] | None, dict[str, str] | None]:
    """Extract preset/variables/manifest from the lines after the marker."""
    preset = variables = manifest = None
    for _, line in _record_block_lines(lines):
        stripped = line.strip()
        if stripped.startswith("preset:"):
            preset = _scalar(stripped)
        elif stripped.startswith("variables:"):
            variables = _str_map(json.loads(stripped.split(":", 1)[1]))
        elif stripped.startswith("manifest:"):
            manifest = _str_map(json.loads(stripped.split(":", 1)[1]))
    return preset, variables, manifest


def _parse_record_block(text: str) -> tuple[str, dict[str, str], dict[str, str]] | None:
    """Parse the scaffold record block; None when no record marker exists.

    Only lines after the record marker are considered, so an unrelated
    hand-written ``scaffold:`` section is never mistaken for the record.
    A marker with malformed content raises :class:`UpgradeError` instead of
    leaking a JSON traceback.
    """
    idx = text.find(_RECORD_MARKER)
    if idx == -1:
        return None

    try:
        preset, variables, manifest = _record_fields(text[idx:].splitlines())
    except json.JSONDecodeError as e:
        msg = (
            "scaffold record in .agents/config.yaml is corrupted "
            f"({e}). Fix the block or delete everything from the "
            f"'{_RECORD_MARKER}' line down to fall back to migration."
        )
        raise UpgradeError(msg) from e

    if preset and isinstance(variables, dict) and isinstance(manifest, dict):
        return preset, variables, manifest
    msg = (
        "scaffold record in .agents/config.yaml is incomplete or malformed "
        "(needs preset, plus variables and manifest as JSON objects). Fix the "
        f"block or delete everything from the '{_RECORD_MARKER}' line down to "
        "fall back to migration."
    )
    raise UpgradeError(msg)


def _migrate_semantic_config(lines: list[str]) -> tuple[str, dict[str, str], dict[str, str]]:
    """Reconstruct upgrade inputs from a pre-record config.yaml.

    Older scaffolds recorded only the semantic fields. Everything needed for
    a faithful re-render is derived from them; the manifest is empty, so any
    file that differs from the new render is treated as a conflict (never
    silently overwritten).
    """
    fields: dict[str, str] = {}
    section = ""
    for raw in lines:
        if raw.startswith(_RECORD_MARKER):
            break
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        if not raw.startswith(" "):
            key = raw.split(":", 1)[0].strip()
            if ":" in raw and _scalar(raw):
                fields[key] = _scalar(raw)
            section = key
            continue
        if ":" in raw:
            key = raw.split(":", 1)[0].strip()
            fields[f"{section}.{key}"] = _scalar(raw)

    # No `memory:` section → a vault-free `core` project (#466): a pre-#466
    # config ALWAYS wrote a memory block, so an absent stack uniquely identifies
    # core. Defaulting to obsidian-only here would wrongly re-enable memory for a
    # core project whose JSON record was deleted (Copilot review, PR #473).
    # Canonicalised at the point of READ (#958). The recorded stack is exactly
    # where a legacy alias lives, and three separate things downstream derive
    # from it — the tier, the preset name, and the re-recorded `memory_stack`.
    # Un-normalised, `obsidian` gave a blank tier beside a present vault_path,
    # AND a preset name (`obsidian`) that `load_preset` rejects with ValueError,
    # since the stack→preset map below passes unknown names straight through.
    stack = normalize_memory_stack(fields.get("memory.stack", "none"))
    # Memory stacks map 1:1 onto preset names EXCEPT two that have no preset of
    # their own: the vault-free `none` stack (preset is `core` — load_preset("none")
    # would fail), and tier-3 `obsidian-graphify-rag`, which is --memory-only (#505)
    # and falls back to its tier-2 base preset. In both cases the full stack is
    # still recorded as `memory_stack` below, so overlay derivation (and the `rag`
    # gate) re-render the right layers regardless of the preset name.
    _stack_preset = {"none": "core", "obsidian-graphify-rag": "obsidian-graphify"}
    preset_name = _stack_preset.get(stack, stack)
    language = fields.get("language", "none")

    try:
        installed_ids = json.loads(fields.get("mcps.installed", "[]"))
    except json.JSONDecodeError:
        installed_ids = []

    variables: dict[str, str] = {
        "project_name": fields.get("project.name", ""),
        "project_description": fields.get("project.description", ""),
        "created_date": fields.get("project.created", ""),
        "project_init_version": fields.get("project.project_init_version", "0"),
        # Descriptor contract (#498): preserve an explicitly recorded value (a
        # post-field config.yaml that only lost its JSON record), else default to
        # current since staging re-renders current templates. config.yaml stays
        # user-owned and is not re-rendered, so a truly pre-field project simply
        # lacks the line — the orchestrator reads that absence as contract v0.
        "project_init_contract_version": fields.get(
            "project.project_init_contract_version", CONTRACT_VERSION
        ),
        "language": language,
        "memory_stack": stack,
        "installed_mcps": ", ".join(installed_ids) if installed_ids else "none",
        "installed_mcps_yaml": json.dumps(installed_ids),
        "lint_command": fields.get("tooling.lint_command", ""),
        "format_command": fields.get("tooling.format_command", ""),
        "test_command": fields.get("tooling.test_command", ""),
        "graphify": "true" if "graphify" in stack else "",
        "obsidian": "true" if "obsidian" in stack else "",
        "rag": "true" if "rag" in stack else "",
        # #849: pre-record/legacy paths carry no target to probe — emit the
        # conservative unwired gate; read_scaffold_record recomputes from the
        # live rag_endpoint right after.
        "rag_wired": "",
        "rag_unwired": "true" if "rag" in stack else "",
        "memory": "" if stack == "none" else "true",
        "memory_tier": memory_tier(stack),
        # Lifecycle (#476): a pre-record config ALWAYS shipped the GitHub
        # lifecycle (it was force-bundled in base), so reconstruct it as ON —
        # it is an opt-OUT, NOT one of the opt-in overlays defaulted off below.
        "lifecycle_tier": "github",
        "lifecycle": "true",
        "lifecycle_off": "",
        # Docs axis + Renovate gate (#477): pre-record configs always shipped
        # them, so reconstruct ON.
        "want_docs": "true",
        "renovate": "true",
        "justfile": "true" if language != "none" else "",
        # Opt-in overlays + governance postdate pre-record configs — faithful as
        # off; shared with backfill (PI-190). A pre-record config also predates
        # vscode, so vscode_off is simply on.
        **_overlay_off_defaults(),
        "vscode_off": "true",
        "license_holder": fields.get("project.name", ""),
        "project_slug": slugify(fields.get("project.name", "")) or "my-app",
        "created_year": fields.get("project.created", "").split("-")[0],
        **_MIGRATION_DEFAULTS,
    }
    for flag in _LANGUAGE_FLAGS:
        variables[flag] = "true" if language == flag else ""
    from project_init.variables import _LANGUAGE_COMMANDS, package_name, render_run_command

    _, _, _, run_cmd = _LANGUAGE_COMMANDS.get(language, ("", "", "", ""))
    variables["run_command"] = render_run_command(run_cmd, variables["project_slug"])
    # PI-932: the pyproject template names the package directory, so a record
    # that predates the variable must still carry the snake form or a strict
    # re-render dies on an unrendered {{package_name}}. Set here rather than in
    # the dict literal above, which is evaluated before this deferred import.
    variables["package_name"] = package_name(variables["project_slug"])
    variables["not_delivery_service"] = "true"
    return preset_name, variables, {}


def _memory_stack_from_flags(v: dict[str, str]) -> str:
    """Reconstruct the memory stack from recorded gate flags.

    A record written before the ``memory_stack`` variable existed (pre-#466)
    carries the individual gate flags but no stack name. The ladder is a strict
    superset order (none < auto < obsidian-only < obsidian-graphify <
    obsidian-graphify-rag), so the highest recorded gate names the stack.
    """
    if v.get("rag"):
        return "obsidian-graphify-rag"
    if v.get("graphify"):
        return "obsidian-graphify"
    if v.get("obsidian"):
        return "obsidian-only"
    if v.get("memory"):
        return "auto"
    # A recorded-but-falsy `memory` flag is an explicit memory-declined (core)
    # project — honor it as "none" rather than resurrecting a vault. Only a
    # record with NO memory signal at all predates the decomposition (#466),
    # when every project shipped the obsidian-only vault — that is the floor.
    if "memory" in v:
        return "none"
    return "obsidian-only"


def _backfill_variables(variables: dict[str, str]) -> dict[str, str]:
    """Fill variables introduced after *variables* were recorded.

    A record written by an older scaffolder version lacks any template
    variable added since; strict re-rendering would then fail on the
    surviving placeholder. Derive what we can from the recorded values and
    default the rest to their "off" state — faithful, since the feature
    did not exist when the project was scaffolded.
    """
    v = dict(variables)
    # The scaffold ships no MCP servers (operator decision 2026-11-26), so a
    # recorded selection (context7, playwright, ...) is not re-rendered: the
    # generated MCP files drop out of the render and are reported as "no longer
    # rendered (left in place)". config.yaml is user-owned, so the stale record
    # stays there until its owner edits it.
    recorded_mcps = v.get("installed_mcps", "none")
    if recorded_mcps not in ("", "none"):
        sys.stderr.write(
            f"note: this project records MCP servers ({recorded_mcps}) that project-init "
            "no longer ships; generated MCP config files are left in place, not removed "
            "or updated.\n"
        )
    v["installed_mcps"] = "none"
    v["installed_mcps_yaml"] = "[]"
    language = v.get("language", "none")
    # memory_stack itself postdates the earliest records (#466). When it is
    # absent, reconstruct it from the recorded gate flags rather than defaulting
    # flat to obsidian-only — a pre-#466 graphify record has graphify="true" but
    # no stack, and the flat default would drop its graphify overlay while the
    # gate kept rendering graphify prose. It must also be backfilled (below), or
    # config.yaml's `stack: {{memory_stack}}` survives strict re-render (#466).
    stack = v.get("memory_stack") or _memory_stack_from_flags(v)
    # Lifecycle gate (#476): an existing record written before #476 has no
    # lifecycle field — it pre-dates the decomposition, when the GitHub
    # lifecycle was force-bundled — so it backfills ON (lifecycle is opt-OUT).
    # A post-#476 record carries lifecycle_tier; setdefault below preserves an
    # explicit `none`, and re-deriving the gate from the tier keeps them aligned.
    ltier = v.get("lifecycle_tier", "github")
    url = v.get("project_init_url", _MIGRATION_DEFAULTS["project_init_url"])
    recorded_agents = _recorded_agents(v)

    derived: dict[str, str] = {
        # Descriptor contract (#498): a pre-field record backfills to current so
        # the staging strict-render succeeds; a post-field record carries its own
        # value, which the setdefault below preserves.
        "project_init_contract_version": CONTRACT_VERSION,
        # Backfill the stack name itself (#466) so config.yaml's
        # `stack: {{memory_stack}}` renders; setdefault preserves a recorded one.
        "memory_stack": stack,
        "graphify": "true" if "graphify" in stack else "",
        "obsidian": "true" if "obsidian" in stack else "",
        "rag": "true" if "rag" in stack else "",
        # #849: pre-record/legacy paths carry no target to probe — emit the
        # conservative unwired gate; read_scaffold_record recomputes from the
        # live rag_endpoint right after.
        "rag_wired": "",
        "rag_unwired": "true" if "rag" in stack else "",
        # Memory gate (#466): "" only for the vault-free `none` stack. The
        # obsidian/graphify substring checks already yield "" for none.
        "memory": "" if stack == "none" else "true",
        "memory_tier": memory_tier(stack),
        "lifecycle_tier": ltier,
        "lifecycle": "" if ltier == "none" else "true",
        "lifecycle_off": "true" if ltier == "none" else "",
        # Docs axis + Renovate gate (#477): opt-outs, default ON. A pre-#477
        # record predates them (always shipped), so backfill ON; a post-#477
        # record carries explicit values that setdefault below preserves.
        "want_docs": "true",
        "renovate": "true",
        "justfile": "true" if language != "none" else "",
        # Strip the CODEOWNERS "@" prefix, matching _build_variables — else a
        # re-rendered LICENSE reads "Copyright … @acme/team" (PI-181).
        "license_holder": (v.get("project_owner") or v.get("project_name", "")).removeprefix("@"),
        # project_slug + per-agent AGENTS.md gates postdate older records
        # (2026-07 QA); derive them the same way _build_variables does.
        "project_slug": slugify(v.get("project_name", "")) or "my-app",
        "created_year": v.get("created_date", "").split("-")[0],
        "vscode_off": "" if v.get("vscode") else "true",
        # Opt-in overlays + governance default off — they postdate the record;
        # shared with migration (PI-190).
        **_overlay_off_defaults(),
        # Deploy identity (PI-899): AFTER the overlay-off spread, or its
        # deploy_app="" would clobber this (PR #900 review) — a pre-capture
        # service record rendered app from the slug and the static
        # us-central1/empty literals; backfill exactly those so a strict
        # re-render reproduces the old block byte-for-byte.
        "deploy_app": v.get("project_slug", "") or "my-app",
        "deploy_region": "us-central1",
        "deploy_health_url": "",
        # Per-agent AGENTS.md gates (2026-07 QA) postdate older records — derive
        # from the recorded agents list, AFTER the off-defaults spread so the
        # derivation wins over the generic "" (a recorded flag still wins via
        # setdefault below).
        "cursor": "true" if "cursor" in recorded_agents else "",
        "amp": "true" if "amp" in recorded_agents else "",
        "junie": "true" if "junie" in recorded_agents else "",
        **_MIGRATION_DEFAULTS,
        # Host-aware marketplace fields from the recorded repo URL (#248) — last
        # so a real recorded URL wins over the github.com migration default.
        **marketplace_source_vars(url),
    }
    for flag in _LANGUAGE_FLAGS:
        derived[flag] = "true" if language == flag else ""
    for key, value in derived.items():
        v.setdefault(key, value)
    # Normalize the base branch to single-trunk 'main'. Branch-per-env is removed
    # (epic #316), so a record from the short-lived promotion-chain feature may
    # carry e.g. base_branch=dev; left as-is, the re-rendered workflows would
    # target 'dev' while gh_host's base_branch() returns 'main' (PR #330 review).
    v["base_branch"] = "main"
    # Derive want_devcontainer (#319): the devcontainer templates now gate on it,
    # so an existing project that opted into --devcontainer (or is a service) must
    # still render the devcontainer on re-render. Derived, not setdefault'd.
    v["want_devcontainer"] = (
        "true" if (v.get("devcontainer") or v.get("delivery") == "service") else ""
    )
    v["not_delivery_service"] = "" if v.get("delivery") == "service" else "true"
    from project_init.variables import _LANGUAGE_COMMANDS, package_name, render_run_command

    _, _, _, run_cmd = _LANGUAGE_COMMANDS.get(language, ("", "", "", ""))
    v.setdefault("run_command", render_run_command(run_cmd, v.get("project_slug", "")))
    # PI-932, same reason as the migration path above.
    v.setdefault("package_name", package_name(v.get("project_slug", "")))
    return v


def _recorded_agents(variables: dict[str, str]) -> list[str]:
    """The recorded agents list as names (backfill helper; default claude-only)."""
    return [a.strip() for a in variables.get("agents", "claude").split(",") if a.strip()]


def _migrate_agents(variables: dict[str, str]) -> dict[str, str]:
    """Migrate a recorded agents list for removed/renamed surfaces (PI-386).

    Gemini CLI was removed; map a recorded ``gemini`` agent to ``antigravity``
    (the Google surface that reads the same ``.agents/`` tree) so an existing
    scaffold upgrades to the live surface instead of silently losing it. Also
    drops the stale ``gemini`` template flag.
    """
    raw = variables.get("agents", "claude")
    migrated: list[str] = []
    for part in (a.strip() for a in raw.split(",")):
        if not part:
            continue
        name = "antigravity" if part == "gemini" else part
        if name not in migrated:
            migrated.append(name)
    out = dict(variables)
    out["agents"] = ",".join(migrated)
    out.pop("gemini", None)
    return out


_TOOLING_KEYS = ("lint_command", "format_command", "test_command", "run_command")
_TOOLING_HEADER_RE = re.compile(r"^tooling:[ \t]*(?:#.*)?$")
_TOOLING_FIELD_RE = re.compile(r"^[ \t]+(\w+):(?:[ \t]+(.*))?$")


def _yaml_scalar(raw: str) -> str | None:
    """One flow scalar as YAML reads it: plain, 'single' or "double" quoted, then a comment.

    None for a form this reader does not judge (a block scalar, an unclosed quote), so
    the caller keeps what it had rather than guess. Stdlib only: project-init carries
    no YAML dependency at run time.
    """
    value = _strip_yaml_comment(raw)
    if value in ("", "~", "null", "Null", "NULL"):
        return ""  # YAML null: no command, not the word "null"
    if value[:1] in ("|", ">", "&", "*", "!", "[", "{"):
        return None
    if value[:1] == "'":
        if len(value) < 2 or not value.endswith("'"):  # noqa: PLR2004 — two quotes
            return None
        return value[1:-1].replace("''", "'")
    if value[:1] == '"':
        try:
            decoded = json.loads(value)
        except json.JSONDecodeError:
            return None
        return decoded if isinstance(decoded, str) else None
    return value


def _visible_tooling(text: str) -> dict[str, str]:
    """The owner's ``tooling:`` commands from config.yaml's visible section (yard#1162 #27).

    The record keeps the commands from scaffold time, so a repo whose owner later wrote
    ``lint_command: 'just lint'`` still rendered a CI job with no lint or test step. A key
    the owner wrote wins, ``""`` included: the visible line is the owner's decision and
    the record only a copy of an older one. An absent key keeps the record's value.
    """
    found: dict[str, str] = {}
    inside = False
    for line in text.partition(_RECORD_MARKER)[0].splitlines():
        if _TOOLING_HEADER_RE.match(line):
            inside = True
            continue
        if not inside or not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line[:1].isspace():
            break  # the next top-level key ends the block
        m = _TOOLING_FIELD_RE.match(line)
        if m and m.group(1) in _TOOLING_KEYS:
            value = _yaml_scalar(m.group(2) or "")
            if value is not None:
                found[m.group(1)] = value
    return found


def read_scaffold_record(target: Path) -> tuple[str, dict[str, str], dict[str, str], bool]:
    """Return (preset_name, variables, manifest, migrated) for *target*."""
    config_path = scaffold_record_path(target)
    if not config_path.exists():
        msg = (
            f"{config_path} not found — this directory was not scaffolded by "
            "project-init (or the record was deleted)."
        )
        raise UpgradeError(msg)
    try:
        text = config_path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        # A non-UTF-8 config.yaml would otherwise surface as a raw traceback,
        # since run_upgrade only catches UpgradeError (2026-07 review).
        msg = f"{config_path} is not valid UTF-8 — cannot read the scaffold record ({exc})."
        raise UpgradeError(msg) from exc
    except OSError as exc:
        # Unreadable for any other reason (permissions, a directory at the path):
        # same treatment, or it escapes run_upgrade's handler as a raw traceback.
        msg = f"{config_path} cannot be read — cannot load the scaffold record ({exc})."
        raise UpgradeError(msg) from exc
    parsed = _parse_record_block(text)
    if parsed is not None:
        preset_name, variables, manifest = parsed
        variables = _migrate_agents(_backfill_variables(variables))
        variables.update(_visible_tooling(text))
        migrated = False
    else:
        # No record marker: either a genuine pre-record scaffold (expected) or a
        # config.yaml whose record block was destroyed. Migration mode handles
        # both, but the latter deserves a signal instead of a silent guess
        # (2026-07 QA) — the record is recoverable from git.
        sys.stderr.write(
            f"note: {config_path} carries no scaffold record marker — inferring the "
            "config from the file's contents (migration mode). If this project was "
            "scaffolded by a recent project-init, the record may have been "
            "corrupted; restore .agents/config.yaml from git instead.\n"
        )
        preset_name, variables, manifest = _migrate_semantic_config(text.splitlines())
        variables = _migrate_agents(_backfill_variables(variables))
        migrated = True

    # Single source of truth for the requires-python floor (PI-799, #847): the
    # same extractor the CLI uses for its --python-version conflict check, so
    # the two can never drift. A declared requires-python — or, when pyproject
    # is silent, an existing .python-version pin — overrides the recorded floor.
    from project_init.variables import _declared_python_floor

    floor = _declared_python_floor(target)
    if floor:
        variables["python_floor"] = floor
    # #847: the emitted .python-version pin tracks the floor when this tool
    # owns the file (recorded manifest) — and, on a Python project, when no pin
    # exists at all, so an upgrade can propose the new file to older scaffolds
    # (PR #860 review). An existing UNMANAGED pin stays untouched: empty here
    # means "never contend for a file the project owns itself".
    owns_pin = ".python-version" in manifest
    no_pin = target is not None and not (target / ".python-version").exists()
    variables["python_version_pin"] = (
        variables.get("python_floor", "")
        if variables.get("python") and (owns_pin or no_pin)
        else ""
    )
    # PI-954: recompute the container base tag from the same live sources, so an
    # upgrade over a project that has since pinned an exact patch re-renders the
    # Dockerfile against that patch instead of a floating x.y tag.
    from project_init.variables import _pinned_python_patch

    variables["python_image_tag"] = _pinned_python_patch(target) or variables.get(
        "python_floor", ""
    )
    # #849: the rag.md rule gates on the live rag_endpoint value — recompute so
    # wiring RAG (or a legacy record with no gate variables) re-renders right.
    from project_init.variables import rag_gate_variables

    variables.update(rag_gate_variables(variables.get("memory_stack", ""), target))
    # yard#1105: a record written before the fix holds a bare login; the upgrade re-records it.
    variables["project_owner"] = owner_handle(variables.get("project_owner", ""))

    return preset_name, variables, manifest, migrated


def read_recorded_manifest(target: Path) -> dict[str, str]:
    """Recorded content hashes for *target*, ``{}`` when absent or unreadable.

    A tolerant sibling of :func:`read_scaffold_record` for callers (the
    re-scaffold protection path, 2026-07 review C1) that need the manifest as a
    best-effort signal rather than a hard precondition.
    """
    config_path = target / _CONFIG_REL
    try:
        text = config_path.read_text(encoding="utf-8", errors="ignore")
        parsed = _parse_record_block(text)
    except (OSError, UpgradeError):
        return {}
    return (parsed[2] or {}) if parsed else {}


def _unified_diff(rel: Path, old: bytes, new: bytes, old_label: str = "current") -> str:
    try:
        old_lines = old.decode("utf-8").splitlines(keepends=True)
        new_lines = new.decode("utf-8").splitlines(keepends=True)
    except UnicodeDecodeError:
        return f"(binary file {rel} differs)\n"
    return "".join(
        difflib.unified_diff(
            old_lines, new_lines, fromfile=f"{old_label}/{rel}", tofile=f"upgrade/{rel}"
        )
    )


def _colorize_diff(diff: str) -> Text:
    """A unified-diff string as a rich ``Text`` with +/-/@@ lines styled (#545).

    Added lines are green, removed red, hunk headers (``@@``) cyan, and the
    file-header lines (``---``/``+++``) bold. Returning a ``Text`` (not markup)
    means diff content is treated literally — a ``[red]`` inside a changed line
    is never mis-parsed — which is why the old plain path passed
    ``markup=False``. Colour degrades automatically: a plain ``Console()``
    drops styling when the sink is not a TTY or ``NO_COLOR`` is set, so piped
    and CI output stay clean.
    """
    from rich.text import Text

    text = Text()
    for line in diff.splitlines(keepends=True):
        if line.startswith("+++") or line.startswith("---"):
            style = "bold"
        elif line.startswith("+"):
            style = "green"
        elif line.startswith("-"):
            style = "red"
        elif line.startswith("@@"):
            style = "cyan"
        else:
            style = ""
        text.append(line, style=style)
    return text


def _render_staging(
    preset_name: str, variables: dict[str, str], staging: Path, detect_root: Path | None = None
) -> list[Path]:
    preset = load_preset(preset_name)
    # Agent overlays (PI-137) are layers appended at scaffold time, not part of
    # the preset definition — re-derive them from the recorded agents via the
    # same helper the scaffolder uses, so upgrade can't render a different layer
    # set (PI-189).
    extra = overlay_layers(
        variables.get("agents", "claude"),
        no_plugin=bool(variables.get("no_plugin")),
        # Derive memory overlays from the recorded stack (#466) so an obsidian
        # project re-renders its vault overlay and a `none` project does not.
        memory_stack=variables.get("memory_stack", "obsidian-only"),
        # Lifecycle overlay (#476): backfill guarantees the gate var (ON for
        # pre-#476 records), so re-render ships the lifecycle layer iff recorded.
        lifecycle=bool(variables.get("lifecycle")),
        multi_model=bool(variables.get("multi_model")),
        governance=bool(variables.get("governance")),
        observability=bool(variables.get("observability")),
    )
    if extra:
        preset = {**preset, "layers": list(preset["layers"]) + extra}
    # detect_root: generated inventories (AIBOM CCR routes) must inspect the
    # real project's config, not the pristine template copy in staging —
    # otherwise --apply replaces detected routes with template defaults.
    return scaffold(staging, preset, variables, strict=True, detect_root=detect_root)


def _classify_conflict(  # noqa: PLR0913 — the drift engine's per-file state
    report: DriftReport,
    rel: Path,
    base: dict[str, str],
    current: bytes,
    new_bytes: bytes,
    target: Path,
) -> None:
    """A user-edited file that upstream also changed: 3-way merge or conflict (#240).

    With a recorded base for the file and all three legs decodable as text, a
    clean merge of non-overlapping edits lands in ``merged``; a genuine overlap
    stays a ``conflict`` (its merge_results text carries the markers). Without a
    base (pre-#240 record) or for binary content, it falls back to ``conflict``
    with no merge_results, i.e. the old ``.new`` sibling behaviour.
    """
    base_text = base.get(rel.as_posix())
    ours, theirs = _decode(current), _decode(new_bytes)
    if base_text is None or ours is None or theirs is None:
        report.conflicts.append(rel)
        if base_text is None and theirs is not None:
            report.no_base.append(rel)
        report.diffs[rel] = _unified_diff(rel, current, new_bytes)
        return
    if base_text == theirs:
        # Template side unchanged since the base: the merge is `ours` verbatim.
        report.local_only.append(rel)
        return
    # Preview the template's own delta (base -> render), not local -> render,
    # which shows every local line as deleted even when the merge keeps it.
    report.diffs[rel] = _unified_diff(rel, base_text.encode("utf-8"), new_bytes, "base")
    merged, clean = _three_way_merge(base_text, ours, theirs)
    if clean:
        merged = _repair_merge(rel, merged, ours, target)
    if clean and (problem := _merge_problem(rel, merged)):
        # A broken file must not land in place: park it as a conflict for a human (yard#1154).
        clean = False
        report.conflict_reasons[rel] = problem
    report.merge_results[rel] = merged
    (report.merged if clean else report.conflicts).append(rel)


def _differs_from_base(rel: Path, base: dict[str, str], current: bytes) -> bool:
    """True when *rel* has a recorded base render and the file no longer matches it.

    The base is the text this tool last rendered, so it outranks a manifest hash
    that can be re-recorded over a local edit (#1109). No base entry -> False.
    """
    base_text = base.get(rel.as_posix())
    return base_text is not None and _decode(current) != base_text


def _record_unedited(
    report: DriftReport, rel: Path, current: bytes, new_bytes: bytes, target: Path
) -> None:
    """An unedited managed file takes the render, keeping only a live ``!path`` (yard#1162 #6)."""
    kept = _kept_negations(rel, current, new_bytes, target)
    if kept is not None:
        report.merge_results[rel] = kept
        report.merged.append(rel)
    else:
        report.changed.append(rel)
    report.diffs[rel] = _unified_diff(rel, current, new_bytes)


def compute_drift(  # noqa: C901, PLR0913 — one branch per drift outcome
    target: Path,
    staging: Path,
    rendered: list[Path],
    manifest: dict[str, str],
    base: dict[str, str] | None = None,
    *,
    restore: frozenset[str] | None = None,
) -> DriftReport:
    """Compare the staged re-render against the project tree.

    With *restore* given, a recorded file that is missing is reported as ``deleted`` and
    not as ``new``, unless *restore* names it (or ``deleted``). ``add``/``remove`` omit it.
    """
    report = DriftReport(rendered=list(rendered))
    rendered_set = {rel.as_posix() for rel in rendered}
    preserve_globs = read_preserve_globs(target)
    base = base or {}
    recorded_paths: set[str] = set()
    if restore is not None:
        # A file still at its pre-rename path is about to move, not deleted.
        recorded_paths = (set(manifest) | set(base)) - set(_pending_moves(target).values())

    for rel in sorted(rendered):
        if rel == _CONFIG_REL or _matches_preserve_glob(rel, preserve_globs):
            continue
        dest = target / rel
        # Seeded once, then the owner's (never drift against the pristine render); in memory/, only such a file is offered.
        seeded = rel.as_posix() in SEED_ONCE_FILES
        if dest.exists() if seeded else _is_preserved(rel, preserve_globs):
            continue
        new_bytes = (staging / rel).read_bytes()
        if not dest.exists():
            gone = rel.as_posix() in recorded_paths and not {"deleted", rel.as_posix()} & (
                restore or set()
            )
            (report.deleted if gone else report.new).append(rel)
            continue
        if dest.is_dir():
            # A directory sits where the template renders a file (a file/dir
            # type collision): reading it would raise IsADirectoryError. Report
            # it as a conflict the user must resolve, rather than crashing the
            # whole upgrade (2026-07 review).
            report.conflicts.append(rel)
            report.diffs[rel] = f"(cannot upgrade {rel}: a directory exists at this path)\n"
            continue
        current = dest.read_bytes()
        if current == new_bytes:
            continue
        recorded = manifest.get(rel.as_posix())
        if (
            recorded is not None
            and _hash_bytes(current) == recorded
            and not _differs_from_base(rel, base, current)
        ):
            _record_unedited(report, rel, current, new_bytes, target)
        else:
            _classify_conflict(report, rel, base, current, new_bytes, target)

    for rel_str in sorted(manifest):
        rel = Path(rel_str)
        if (
            rel_str not in rendered_set
            and (target / rel_str).exists()
            and not _is_preserved(rel, preserve_globs)
        ):
            report.removed.append(rel)
    return report


def _pending_moves(target: Path) -> dict[str, str]:
    """``{where it is: where it goes}`` for files an earlier layout or name still holds."""
    moves: dict[str, str] = {}
    if is_legacy_layout(target):
        for path in (target / ".claude").rglob("*"):
            rel = path.relative_to(target).as_posix()
            now = ".agents/" + rel.removeprefix(".claude/")
            moves[rel] = renamed(now) or now
    for old, _new in planned_renames(target):
        root = target / old
        for path in [root, *(root.rglob("*") if root.is_dir() else [])]:
            rel = path.relative_to(target).as_posix()
            if moved := renamed(rel):
                moves[rel] = moved
    return moves


def _copy_rendered(src: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dest)


def _mirror_mode(src: Path, dest: Path) -> None:
    """Carry *src*'s executable bit onto *dest* (#240 review).

    A conflict-marked merge is written with ``write_text`` (it is generated
    text, not a copy of the render), which would otherwise drop the executable
    bit a script render carries — surprising the user when they promote the
    ``.new`` sibling.
    """
    if src.stat().st_mode & 0o111:
        dest.chmod(dest.stat().st_mode | 0o111)


# Visible `project:` fields injected into the human config on upgrade when a
# pre-existing config lacks them (config.yaml is not re-rendered on upgrade, so
# otherwise they live only in the hidden record). (key, comment) — the value
# comes from the recorded/backfilled variables. Inserted after the
# project_init_version line, in declaration order. The contract version leads so
# a pre-field project actually advances past v0 on `upgrade --apply` (#498,
# ADR-025) — an orchestrator reads the visible YAML, not the hidden record.
# One indented `key: …` line inside the `project:` block; multi-line values do
# not occur there. The indent is captured, not fixed at two spaces, so a config a
# formatter reindented is still recognised — else every field reads as missing
# and gets a duplicate default that can shadow the user's value (PI-880 review).
_PROJECT_FIELD_RE = re.compile(r"^(\s+)([A-Za-z_]\w*):")


# The `project:` block of a config's human section: from its header to the next
# top-level key, or to the end when `project:` is the last key there. Shared, so
# the field reader and the plugin-version refresh always read the same span.
_PROJECT_BLOCK_RE = re.compile(r"(?ms)^project:\n(.*?)(?=^\S|\Z)")


def _project_field_lines(head: str) -> dict[str, str]:
    """Map each top-level `project:` field key to its full source line, in order.

    *head* is a config's human section (above the scaffold-record marker); only
    the `project:` block is scanned, so top-level keys like `language:` — and the
    record's own JSON below — are ignored.
    """
    block = _PROJECT_BLOCK_RE.search(head)
    if not block:
        return {}
    fields: dict[str, str] = {}
    for line in block.group(1).splitlines():
        m = _PROJECT_FIELD_RE.match(line)
        if m:
            fields[m.group(2)] = line
    return fields


_UPDATES_BLOCK = (
    "\n\nupdates:\n"
    "  # Addition-group consent state (#249): declined IDs, suppressed on future\n"
    "  # `upgrade --apply` unless the upstream addition changes materially.\n"
    "  declined_additions: {}\n"
)


# The derived `memory:` descriptor block: from its `memory:` header through the
# blank line up to the next top-level key (`mcps:`). Absent entirely when memory
# is `none`. `mcps:` always follows it in config.yaml.tmpl.
_MEMORY_SECTION_RE = re.compile(r"(?ms)^memory:\n.*?(?=^mcps:)")


def _memory_section(text: str) -> str:
    """The `memory:` descriptor block in *text*, or '' if memory is absent."""
    m = _MEMORY_SECTION_RE.search(text)
    return m.group(0) if m else ""


# The `rag_endpoint:` line inside the memory block: key, value (up to a
# comment), optional trailing comment. The template always renders the value
# EMPTY — setup-rag.sh instructs the user to hand-set it (ADR-026).
_RAG_ENDPOINT_RE = re.compile(r"(?m)^(\s*rag_endpoint:)([^#\n]*)(#.*)?$")


def _carry_rag_endpoint(old_mem: str, new_mem: str) -> str:
    """Preserve a hand-set ``memory.rag_endpoint`` across the block splice.

    The staged render always has an empty ``rag_endpoint:`` (it is not a
    template variable), so splicing the block wholesale would silently reset
    the endpoint the user recorded per setup-rag.sh — breaking the ADR-025
    descriptor the field exists for (2026-07 review). Carry the old line over
    when the user set a value and the fresh render left it empty.
    """
    old_m = _RAG_ENDPOINT_RE.search(old_mem)
    new_m = _RAG_ENDPOINT_RE.search(new_mem)
    if not old_m or not new_m:
        return new_mem
    if not old_m.group(2).strip() or new_m.group(2).strip():
        return new_mem
    return new_mem[: new_m.start()] + old_m.group(0) + new_mem[new_m.end() :]


def _sync_memory_block(text: str, staging: Path) -> str:
    """Refresh the derived `memory:` descriptor from the freshly rendered config.

    config.yaml is never re-rendered wholesale on upgrade/concern-toggle (it
    carries hand-edited fields like project_key and safety.allow), so a memory
    tier change would otherwise leave the visible `memory:` block (tier, stack,
    paths) stale while the hidden scaffold record is correct — an orchestrator
    reading the visible descriptor would get a lie (PI-537 #1). Splice in just
    that block from the staging render; every other line is untouched. Handles
    add (none→tier), change (tier→tier), and remove (tier→none).
    """
    staged_config = staging / _CONFIG_REL
    if not staged_config.is_file():
        return text
    new_mem = _memory_section(staged_config.read_text(encoding="utf-8"))
    old_mem = _memory_section(text)
    if old_mem == new_mem:
        return text
    if old_mem:  # change or remove (new_mem may be '')
        if new_mem:
            new_mem = _carry_rag_endpoint(old_mem, new_mem)
            if old_mem == new_mem:
                return text
        return text.replace(old_mem, new_mem, 1)
    # add: insert the block immediately before the `mcps:` key
    return re.sub(r"(?m)^mcps:", lambda _m: new_mem + "mcps:", text, count=1)


_CI_BLOCK = (
    "ci:\n"
    "  # Where a root orchestrator can read this project's build status when CI is\n"
    "  # NOT the forge's own (Jenkins, Buildkite, Drone, a self-hosted runner).\n"
    "  # Empty = the orchestrator falls back to `gh`/`glab`.\n"
    '  status_url: ""\n'
    '  # Optional dot-path to the status value inside that JSON (e.g. "data.outcome").\n'
    '  status_field: ""\n'
    "\n"
)

# The template renders `ci:` just above `hooks:`; both are unconditional in a
# fresh scaffold. A config old enough to lack `ci:` also predates `hooks:`, so
# anchoring on `hooks:` alone silently no-ops exactly when the splice is needed
# (PI-880). Fall back to `updates:` (guaranteed present by the field pass that
# runs first) so the block still lands, keeping template order (ci before both).
_CI_ANCHOR_RE = re.compile(r"(?m)^(?:hooks|updates):")


def _ensure_ci_block(text: str) -> str:
    """Backfill the optional `ci:` descriptor block into a pre-#828 config (PI-828).

    Idempotent, and it never rewrites an existing block: a hand-set
    ``status_url`` is the entire point of the field, so a config that already
    declares ``ci:`` is left exactly as its owner wrote it. config.yaml is
    excluded from drift comparison (it holds hand-edited fields), so without
    this splice the block would only ever reach *fresh* scaffolds and existing
    projects could never declare a non-forge CI endpoint.
    """
    head, sep, tail = text.partition(_RECORD_MARKER)
    if re.search(r"(?m)^ci:", head):
        return text
    anchor = _CI_ANCHOR_RE.search(head)
    if anchor:
        head = head[: anchor.start()] + _CI_BLOCK + head[anchor.start() :]
    else:
        head = head.rstrip("\n") + "\n\n" + _CI_BLOCK
    return head + sep + tail


# SCOPE MUST MATCH config.yaml.tmpl AND AGENTS.md (#968). This block is what an
# UPGRADED repo gets, and it described an unscoped stand-down while a fresh
# scaffold described a scoped one — the exact two-surfaces-disagree defect #968
# exists to close, reintroduced on the path #968 did not touch. Caught in review
# on PR #971, not by a test, which is why one exists now.
_CONTEXT_BLOCK = (
    "# Detect-and-defer boundary marker (PI-901; the ambient-layer marker\n"
    "# contract). project = this project governs itself on PROJECT matters —\n"
    "# workflow, conventions, tooling — and an ambient/global agent layer stands\n"
    "# down for those. SCOPED, NOT TOTAL: its safety and verification rules still\n"
    "# apply wherever AGENTS.md is silent, because a scaffold does not restate\n"
    "# them and an unscoped stand-down would delete rather than replace them.\n"
    "# user = opt out. Not `governance:` — that name is already a boolean.\n"
    "# `scope:` is the key; the older `context: repo|ambient` means\n"
    "# the same and stays readable.\n"
    "scope: project\n"
    "\n"
)

# The template renders `scope:` immediately above `project:`, and `project:` is
# the one top-level key present in EVERY config ever emitted (it predates the
# descriptor contract itself). That is deliberate: the `ci:` splice anchored on a
# key younger than the configs it had to reach and silently no-opped exactly when
# it was needed (PI-880).
_CONTEXT_ANCHOR_RE = re.compile(r"(?m)^project:")

# Every spelling of a top-level marker key that YAML accepts, under either name:
# `scope` or the legacy `context`. A bare `^context:` misses
# `context : ambient` and `"context": ambient` — both valid — and the splice
# would then insert a SECOND logical marker key, or add `scope: project` to a
# repo whose `context: ambient` opt-out the upgrade must not override. Duplicate-key-
# tolerant readers keep whichever comes last (the inserted `repo`), silently
# revoking the opt-out; stricter ones reject the descriptor outright (PR #902
# review). Still anchored at column 0: `context` is top-level, and one indented
# under another block is a different key that happens to share a name.
# KEEP IN STEP with the ambient layer's own marker reader, which reads the
# same key — a spelling the writer preserves but the reader misses is an
# opt-out that survives upgrade and is then ignored.
_CONTEXT_KEY_RE = re.compile(
    r"""(?m)^(?:context|"context"|'context'|scope|"scope"|'scope')[ \t]*:"""
)


def _ensure_context_key(text: str) -> str:
    """Backfill the detect-and-defer marker into a pre-PI-901 config (PI-901).

    config.yaml is never re-rendered wholesale on upgrade, so the template line
    alone would only ever reach *fresh* scaffolds — every already-scaffolded
    project would stay unmarked and the layer above it could not tell that the
    repo governs itself. Idempotent, and it never rewrites an existing value:
    ``context: ambient`` (or ``scope: user``) is the owner's deliberate opt-out
    and an upgrade that reset it would silently revoke a decision. A config on
    the legacy ``context:`` key is left on it: both spellings are read.
    """
    head, sep, tail = text.partition(_RECORD_MARKER)
    if _CONTEXT_KEY_RE.search(head):
        return text
    anchor = _CONTEXT_ANCHOR_RE.search(head)
    if anchor:
        head = head[: anchor.start()] + _CONTEXT_BLOCK + head[anchor.start() :]
    else:
        head = _CONTEXT_BLOCK + head
    return head + sep + tail


def _raise_enforcement(variables: dict[str, str], explicit: str | None = None) -> dict[str, str]:
    """Lift a recorded posture to ``hard`` unless it was lowered explicitly (ADR-031).

    Before ADR-031 the individual and standalone profiles recorded
    ``enforcement: advisory`` by default, so a recorded ``advisory`` alone is
    an omission, not a choice. Only ``is_enforcement_lowered`` — written by an
    explicit ``--enforcement advisory`` (*explicit*, now or on an earlier run)
    — keeps it; an explicit ``hard`` clears it.
    """
    v = dict(variables)
    v.setdefault("is_enforcement_lowered", "")
    if explicit is not None:
        v["is_enforcement_lowered"] = "true" if explicit == "advisory" else ""
    if v["is_enforcement_lowered"]:
        v["enforcement"] = "advisory"
        return v
    if v.get("enforcement", "hard") != "hard":
        sys.stderr.write(
            "note: enforcement is now hard for every profile (ADR-031); this project "
            f"recorded '{v.get('enforcement')}' by default, so the upgrade raises it. "
            "Run .agents/scripts/setup-github.sh to apply branch protection and the "
            "owner-binding ruleset. To keep advisory, run the upgrade with "
            "--enforcement advisory, which records the choice.\n"
        )
    v["enforcement"] = "hard"
    return v


def _refresh_enforcement_line(text: str, variables: dict[str, str]) -> str:
    """Rewrite the visible ``project.enforcement`` to the recorded value (ADR-031).

    gh-host.sh's gh_enforcement() reads this line, not the scaffold record, so
    an upgrade that raised the record but left the line advisory would change
    nothing the scripts do. Scoped to the ``project:`` block like the plugin
    version line; the trailing comment survives.
    """
    value = variables.get("enforcement")
    if not value:
        return text
    head, sep, tail = text.partition(_RECORD_MARKER)
    block = _PROJECT_BLOCK_RE.search(head)
    if not block:
        return text
    body = _ENFORCEMENT_LINE_RE.sub(lambda m: f"{m.group(1)}{value}", block.group(1), count=1)
    if not variables.get("is_enforcement_lowered"):
        # An `upgrade --enforcement hard` clears the record; a visible marker
        # left behind would claim a lowering that no longer exists.
        body = _ENFORCEMENT_LOWERED_LINE_RE.sub("", body)
    head = head[: block.start(1)] + body + head[block.end(1) :]
    return head + sep + tail


def _refresh_ci_runner_line(text: str, variables: dict[str, str]) -> str:
    """Rewrite the visible ``project.ci_runner`` to the recorded value (#1226)."""
    head, sep, tail = text.partition(_RECORD_MARKER)
    block = _PROJECT_BLOCK_RE.search(head)
    value = variables.get("ci_runner")
    if not value or not block:
        return text
    body = _CI_RUNNER_LINE_RE.sub(lambda m: f"{m.group(1)}{value}", block.group(1), count=1)
    return head[: block.start(1)] + body + head[block.end(1) :] + sep + tail


def _refresh_plugin_version_line(text: str, variables: dict[str, str]) -> str:
    """Rewrite the visible ``project_init_plugin_version`` to the recorded value.

    ``_ensure_visible_project_fields`` only ADDS a missing line and never touches
    one that exists, so the visible plugin version was written once at scaffold
    time and then frozen, while the scaffold record's ``variables`` copy advanced
    on every upgrade (projects-orchestrator#212). This makes the value a
    tool-managed line, like ``project_init_version``, so the two copies are
    written from one value.

    Scoped to the ``project:`` block, the same span ``_project_field_lines``
    reads, so a same-named key elsewhere in a hand-edited config is neither
    rewritten nor allowed to shadow the real one. Only the value changes: the
    trailing comment survives.
    """
    head, sep, tail = text.partition(_RECORD_MARKER)
    block = _PROJECT_BLOCK_RE.search(head)
    if not block:
        return text
    body = block.group(1)
    # The payload digest (yard#995) is tool-managed the same way.
    # Quoted: a hex digest of digits only would read back as a YAML number.
    for key, line_re, fmt in (
        ("project_init_plugin_version", _PLUGIN_VERSION_LINE_RE, "{}"),
        ("project_init_digest", _DIGEST_LINE_RE, '"{}"'),
    ):
        if value := variables.get(key):
            new = fmt.format(value)
            body = line_re.sub(lambda m, v=new: f"{m.group(1)}{v}", body, count=1)
    head = head[: block.start(1)] + body + head[block.end(1) :]
    return head + sep + tail


def _ensure_visible_project_fields(text: str, staging: Path) -> str:
    """Surface every `project:` field a fresh scaffold renders (#259, #498, PI-880).

    The source of truth is the staging render of *this project's own* variables,
    not a hand-kept field list — so a field added upstream since the scaffold was
    created (e.g. ``review_cycles``, ``monitor_ignore_checks``) reaches an
    existing project too, and the upgraded config carries the same project fields
    a fresh one would. Idempotent, and it only ever ADDS: a field the user
    already has (possibly hand-edited) is left untouched.

    Operates on the human section only (above the scaffold-record marker) so
    injected lines survive ``write_scaffold_record``'s strip-and-re-append.
    Missing fields are inserted together, in template order, after the
    ``project_init_version`` line; the ``updates`` consent placeholder is
    appended if the config predates it.
    """
    head, sep, tail = text.partition(_RECORD_MARKER)
    staged_config = staging / _CONFIG_REL
    if staged_config.is_file():
        staged_head = staged_config.read_text(encoding="utf-8").partition(_RECORD_MARKER)[0]
        have = _project_field_lines(head)
        # Match the config's own project-block indent (a formatter may not use two
        # spaces) so injected lines never mix indentation and break the YAML.
        sample = next(iter(have.values()), "  x")
        indent = sample[: len(sample) - len(sample.lstrip())]
        missing = [
            indent + line.lstrip()
            for key, line in _project_field_lines(staged_head).items()
            if key not in have
        ]
        if missing:
            block = "\n".join(missing)
            head = _VERSION_LINE_RE.sub(lambda m: f"{m.group(0)}\n{block}", head, count=1)
    if "declined_additions:" not in head:
        head = head.rstrip("\n") + _UPDATES_BLOCK
    return head + sep + tail


def apply_drift(
    target: Path,
    staging: Path,
    report: DriftReport,
    preset_name: str,
    variables: dict[str, str],
) -> None:
    """Apply changes; 3-way-merge user edits (#240); conflicts become ``.new``.

    new/changed files are overwritten with the render. A ``merged`` file (user
    edit + non-overlapping upstream change) is written with the auto-merged
    content. A genuine ``conflict`` keeps the user's file and drops the new
    render — or, when a 3-way merge was attempted and overlapped, the
    conflict-marked merge — as a ``.new`` sibling, never overwriting silently.
    """
    base = read_base(target)
    recorded = _rekey_renamed(read_recorded_manifest(target))
    for rel in report.new + report.changed:
        _copy_rendered(staging / rel, target / rel)
    for rel in report.merged:
        # Clean 3-way merge: write the combined content in place.
        dest = target / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(
            report.merge_results[rel], encoding="utf-8", newline="\n"
        )  # LF on all hosts (PI-362)
    for rel in report.conflicts:
        # Prefer the conflict-marked merge (shows the overlap) when one exists,
        # else the raw new render. Either way the user's file is left intact.
        if rel in report.merge_results:
            sibling = _new_sibling(target / rel, report.merge_results[rel].encode("utf-8"))
            sibling.parent.mkdir(parents=True, exist_ok=True)
            sibling.write_text(
                report.merge_results[rel], encoding="utf-8", newline="\n"
            )  # LF on all hosts (PI-362)
            _mirror_mode(staging / rel, sibling)
        else:
            _copy_rendered(staging / rel, _new_sibling(target / rel, (staging / rel).read_bytes()))

    # Targeted config.yaml updates: the human-readable version line, the derived
    # memory descriptor (which a concern toggle changes), then the scaffold record
    # (variables + a manifest reflecting post-apply state).
    config_path = target / _CONFIG_REL
    if config_path.exists():
        text = config_path.read_text(encoding="utf-8")
        text = _VERSION_LINE_RE.sub(rf"\g<1>{variables['project_init_version']}", text, count=1)
        text = _refresh_plugin_version_line(text, variables)
        text = _refresh_enforcement_line(text, variables)
        text = _refresh_ci_runner_line(text, variables)
        text = _ensure_visible_project_fields(text, staging)
        text = _ensure_context_key(text)
        text = _ensure_ci_block(text)
        text = _sync_memory_block(text, staging)
        config_path.write_text(text, encoding="utf-8", newline="\n")  # LF on all hosts (PI-362)

    # Only files whose on-disk content now equals the render are recorded —
    # conflicted/merged files stay user-owned, so the next upgrade flags them
    # again (and the merge base below lets that flag become a clean re-merge).
    applied = [
        rel
        for rel in report.rendered
        if (target / rel).is_file() and (target / rel).read_bytes() == (staging / rel).read_bytes()
    ]
    # Carry the recorded hash of skipped-but-unedited files forward: they still
    # hold their old render, so re-hashing the on-disk bytes preserves the entry
    # and keeps them a clean 'changed' (not a dropped-record conflict) next time.
    manifest_files = applied + [rel for rel in report.skipped_unedited if (target / rel).is_file()]
    # A deleted file stays in the record, or the next upgrade would offer it as new.
    kept = {
        r.as_posix(): recorded[r.as_posix()] for r in report.deleted if r.as_posix() in recorded
    }
    write_scaffold_record(
        target, preset_name, variables, manifest_files, write_merge_base=False, kept=kept
    )

    # The base advances to the new render for files now matching it (applied or
    # already unchanged) plus cleanly merged ones — making the new render the
    # pristine baseline. This both backfills unchanged files for a project that
    # predated the sidecar (#240, Codex review) and is correct when interactive
    # apply (#245) skipped some drifted files: a skipped file is neither in
    # ``applied`` nor ``merged``, so it keeps its old base and is re-offered.
    preserve_globs = read_preserve_globs(target)
    for rel in [*applied, *report.merged]:
        if rel == _CONFIG_REL or _is_preserved(rel, preserve_globs):
            continue
        decoded = _decode((staging / rel).read_bytes())
        if decoded is not None:
            base[rel.as_posix()] = decoded
    write_base(target, base)
    _seed_naming_baseline(target, staging, report)


def _print_clean_or_all_skipped(console: Console, report: DriftReport) -> None:
    """Report the no-drift case, distinguishing two outcomes.

    A truly clean tree prints "No drift"; an interactive run that skipped every
    drifted file leaves the project drifted (#245 review), so it must say so
    rather than claim "No drift" when there still is.
    """
    if report.skipped:
        console.print(
            f"[yellow]Skipped all {len(report.skipped)} drifted file(s)[/yellow] — "
            "left as-is; re-offered on the next upgrade:"
        )
        for rel in report.skipped:
            console.print(f"  {rel}")
        return
    if report.local_only:
        console.print("[green]No template drift[/green] — only local edits, listed below.")
        return
    if report.deleted:
        console.print("[green]No template drift[/green] — only deleted files, listed below.")
        return
    console.print("[green]No drift — project matches the current templates.[/green]")


def _print_local_only(console: Console, report: DriftReport) -> None:
    """List files edited locally whose template side has not changed (#1033)."""
    if not report.local_only:
        return
    console.print(
        f"\n[bold]local edits only[/bold] ({len(report.local_only)}) — template unchanged "
        "since the recorded base; --apply leaves them alone:"
    )
    for rel in report.local_only:
        console.print(f"  {rel}")


_ENFORCEMENT_PATHS = (
    ".agents/hooks/",
    ".github/hooks/",
    "gates/",
    ".agents/settings.json",
    ".codex/hooks.json",
    ".github/workflows/ci.yml",
    ".gitleaks.toml",
    ".github/CODEOWNERS",
)


def _print_deleted(deleted: list[Path]) -> None:
    """List the recorded files left missing, with the way to get each back (yard#1169)."""
    if not deleted:
        return
    # Plain print: a wrapped path cannot be pasted back.
    print(
        f"\ndeleted by you ({len(deleted)}) — recorded, missing, and left that way. Restore with"
        " --apply and the flag shown, or all of them with --accept-new deleted:"
    )
    for rel in deleted:
        print(f"  --accept-new {rel.as_posix()}")
    guards = [
        rel.as_posix()
        for rel in deleted
        if rel.as_posix().startswith(_ENFORCEMENT_PATHS) and rel.suffix != ".baseline"
    ]
    if guards:
        sys.stderr.write(
            "warning: enforcement file(s) are missing and were NOT restored; whatever calls"
            " them does not enforce:\n" + "".join(f"  {g}\n" for g in guards)
        )


def _print_migration_notes(prev: str | None, current: str | None) -> None:
    """Surface curated changelog/migration notes for the version span (#244).

    Connects file drift to release intent: shows what changed between the
    project's recorded version and the target, with any "action required" note
    called out prominently. Deterministic — notes are read from the packaged
    ``migration_notes`` module, never fetched.
    """
    from project_init.migration_notes import notes_for_span

    notes = notes_for_span(prev, current)
    if not notes:
        return
    from rich.console import Console

    console = Console()
    # Fall back to just the target version when the span can't be described
    # (missing/unparseable prev). Format from the parsed tuple so a recorded "v"
    # prefix or "-rc" suffix can't leak as "vv1.2.3" (Copilot review) — notes is
    # non-empty, so current is guaranteed parseable here.
    # notes is non-empty, so current is guaranteed parseable. Assert the
    # invariant rather than masking a break behind a `or (0,0,0)` fallback that
    # would silently format as "v0.0.0" (Codex review).
    parsed = _parse_version(current)
    assert parsed is not None, f"non-empty notes imply a parseable current: {current!r}"
    span = _describe_version_span(prev, current) or f"v{'.'.join(map(str, parsed))}"
    console.print(f"\n[bold]Upgrade notes[/bold] — {span}:")
    for version, entry in notes:
        console.print(f"\n  [cyan]v{version}[/cyan] — {entry['summary']}")
        if entry.get("action_required"):
            console.print(
                f"  [bold yellow]⚠ action required:[/bold yellow] {entry['action_required']}"
            )


def _print_report(
    report: DriftReport,
    applied: bool,  # noqa: FBT001 — existing positional callers
    renames: list[tuple[str, str]] | None = None,
) -> None:
    from rich.console import Console

    console = Console()
    if not applied:
        _print_planned_renames(renames or [])
    if report.migrated:
        console.print(
            "[yellow]No scaffold record found — reconstructed inputs from the"
            " semantic config fields (pre-record scaffold). Without recorded"
            " hashes every modified file is treated as a conflict.[/yellow]"
        )
    if not report.has_drift:
        _print_clean_or_all_skipped(console, report)
        _print_local_only(console, report)
        _print_deleted(report.deleted)
        return

    sections = (
        ("new", report.new, "would be created" if not applied else "created"),
        ("changed", report.changed, "would be updated" if not applied else "updated"),
        (
            "merged",
            report.merged,
            "locally edited — would 3-way merge with the new render"
            if not applied
            else "locally edited — 3-way merged with the new render in place",
        ),
        (
            "conflicts",
            report.conflicts,
            "locally edited — would be written as .new siblings"
            if not applied
            else "locally edited — rendered as .new siblings",
        ),
        ("skipped", report.skipped, "left drifted by interactive choice — re-offered next upgrade"),
        ("removed", report.removed, "no longer rendered (left in place)"),
    )
    for label, paths, note in sections:
        if not paths:
            continue
        console.print(f"\n[bold]{label}[/bold] ({len(paths)}) — {note}:")
        for rel in paths:
            why = _why_by_hand(report, rel) if label == "conflicts" else None
            console.print(f"  {rel}" + (f" [red]({why}; merge by hand)[/red]" if why else ""))

    _print_local_only(console, report)
    _print_diffs(console, report)
    _print_deleted(report.deleted)

    if not applied:
        console.print("\nRun [bold]project-init upgrade --apply[/bold] to apply.")


def _why_by_hand(report: DriftReport, rel: Path) -> str | None:
    """What a person must know before moving *rel*'s ``.new`` file over the project's own."""
    if reason := report.conflict_reasons.get(rel):
        return reason
    is_marked = re.search(r"^<{7} ", report.merge_results.get(rel, ""), re.MULTILINE)
    return "the .new holds <<<<<<< markers" if is_marked else None


def _print_diffs(console: Console, report: DriftReport) -> None:
    """Per-file diffs, then the adopt-base fix for conflicts with no base (#1033)."""
    for rel in report.changed + report.merged + report.conflicts:
        diff = report.diffs.get(rel)
        if diff:
            # Title from the diff itself: an undecodable based conflict still
            # carries a current -> render diff (#1033, PR #1041 review).
            based = diff.startswith(f"--- base/{rel}")
            title = "template change since base" if based else "drift"
            console.print(f"\n[bold]--- {title}: {rel} ---[/bold]")
            console.print(_colorize_diff(diff))

    if report.no_base:
        console.print(
            f"\n[yellow]{len(report.no_base)} conflict(s) have no merge base recorded[/yellow]"
            " — the only diff available is local vs render, and without a base every"
            " --apply writes a .new again. If the local content is what you want to keep,"
            " record the current render as its base (the file is not touched):"
        )
        for rel in report.no_base:
            console.print(f"  project-init upgrade --adopt-base {rel}", markup=False)


# --- Opt-in consent for new additions (#249) -------------------------------

# Ordered (path-prefix, group-id, rationale); first match wins, else "misc".
# Groups bundle new files by feature/overlay so the owner accepts or declines a
# meaningful unit instead of individual paths (ADR-013).
_ADDITION_GROUP_RULES: tuple[tuple[tuple[str, ...], str, str], ...] = (
    ((".devcontainer",), "devcontainer", "Dev container (Codespaces / remote agents)"),
    ((".vscode",), "vscode", "Shared VS Code config"),
    ((".github", "workflows"), "github-workflows", "CI / CD workflows"),
    (
        ("gates",),
        "naming-gate",
        "Naming standard gate: ratchet script + seeded baseline ",
    ),
    (("vendor", "naming"), "naming-gate", "Naming standard gate: vendored package"),
    ((".github",), "github", "GitHub repo config (templates, CODEOWNERS, …)"),
    ((".agents", "skills"), "claude-skills", "Claude Code skills"),
    ((".agents", "hooks"), "claude-hooks", "Claude Code hooks"),
    ((".agents", "agents"), "claude-agents", "Claude Code agent specs"),
    ((".agents", "docs"), "claude-docs", "In-repo docs (.agents/docs)"),
    (
        (".agents", "memory"),
        "user-rules",
        "The table of what the user said that still holds, read in every session",
    ),
    ((".agents",), "claude-core", "Claude Code core config"),
    ((".codex",), "codex-agent", "Codex agent wiring"),
    # (a second (".agents",) rule — "agents-dir" — was unreachable behind
    # claude-core and removed; PR #860 review)
    (("docs",), "docs", "Project documentation site"),
    ((".python-version",), "python-pin", "Python version pin (#847: single-source floor)"),
    (
        ("conftest.py",),
        "test-contract",
        "Test contract: hermetic HOME, summary line, `-n auto` worker cap (PI-1044)",
    ),
)


def _classify_addition(rel: Path) -> tuple[str, str]:
    """Map a new file to its addition group ``(id, rationale)``."""
    parts = rel.parts
    for prefix, gid, rationale in _ADDITION_GROUP_RULES:
        if parts[: len(prefix)] == prefix:
            return gid, rationale
    return "misc", "Miscellaneous new files"


def _addition_groups(new_paths: list[Path], staging: Path) -> dict[str, dict[str, Any]]:
    """Bucket new files into addition groups, each with a content hash."""
    groups: dict[str, dict[str, Any]] = {}
    for rel in sorted(new_paths):
        gid, rationale = _classify_addition(rel)
        groups.setdefault(gid, {"paths": [], "rationale": rationale})["paths"].append(rel)
    for group in groups.values():
        digest = hashlib.sha256()
        for rel in group["paths"]:
            # Length-delimit path + content so different per-file splits can't
            # collide (e.g. "ab"+"c" vs "a"+"bc" would otherwise match).
            content = (staging / rel).read_bytes()
            digest.update(f"{rel.as_posix()}\0{len(content)}\0".encode())
            digest.update(content)
        group["hash"] = digest.hexdigest()[:12]
    return groups


_DECLINED_RE = re.compile(r"^(\s*declined_additions:\s*)(.*)$", re.MULTILINE)


def _read_declined(target: Path) -> dict[str, str]:
    """Read the recorded ``{group-id: hash}`` of declined additions."""
    config_path = target / _CONFIG_REL
    if not config_path.exists():
        return {}
    match = _DECLINED_RE.search(config_path.read_text(encoding="utf-8"))
    if not match:
        return {}
    # config.yaml is hand-editable: extract just the {...} object so a trailing
    # inline YAML comment doesn't break JSON parsing (and silently drop declines).
    obj = re.search(r"\{.*\}", match.group(2))
    if not obj:
        return {}
    try:
        value = json.loads(obj.group(0))
    except json.JSONDecodeError:
        return {}
    return value if isinstance(value, dict) else {}


def _write_declined(target: Path, declined: dict[str, str]) -> None:
    """Persist the ``{group-id: hash}`` of declined additions into config.yaml."""
    config_path = target / _CONFIG_REL
    if not config_path.exists():
        return
    text = config_path.read_text(encoding="utf-8")
    payload = json.dumps(declined, sort_keys=True)
    if _DECLINED_RE.search(text):
        text = _DECLINED_RE.sub(lambda m: f"{m.group(1)}{payload}", text, count=1)
    else:
        text = text.rstrip("\n") + f"\n\nupdates:\n  declined_additions: {payload}\n"
    config_path.write_text(text, encoding="utf-8", newline="\n")  # LF on all hosts (PI-362)


def _resolve_addition_consent(
    target: Path,
    groups: dict[str, dict[str, Any]],
    accept_new: list[str],
    decline_new: list[str],
) -> dict[str, Any]:
    """Classify each addition group as accepted / declined / undecided.

    A previously-declined group stays declined only while its content hash is
    unchanged; a materially changed group resurfaces as undecided (ADR-013).
    """
    recorded = _read_declined(target)
    # Warn on a group id that matches no addition group (typo or stale name):
    # silently dropping it (the `if g in groups` filter) left the gate re-blocking
    # with no hint the flag value was wrong (PI review 2026-07). "all" is a valid
    # wildcard, not a group id, so it never warns.
    known = set(groups)
    unknown = [g for g in (*accept_new, *decline_new) if g != "all" and g not in known]
    if unknown:
        import sys

        valid = ", ".join(sorted(known)) or "(none)"
        sys.stderr.write(
            f"note: ignoring unknown addition group id(s): {', '.join(unknown)}. Valid: {valid}\n"
        )
    accepted = set(groups) if "all" in accept_new else {g for g in accept_new if g in groups}
    declined_flag = set(groups) if "all" in decline_new else {g for g in decline_new if g in groups}
    still_declined = {gid for gid in groups if recorded.get(gid) == groups[gid]["hash"]}
    declined_now = (declined_flag | still_declined) - accepted
    undecided = set(groups) - accepted - declined_now
    return {
        "accepted": accepted,
        "declined_now": declined_now,
        "undecided": undecided,
        "declined_map": {gid: groups[gid]["hash"] for gid in declined_now},
    }


def _wrong_accepts(
    restore: frozenset[str], report: DriftReport, recorded: set[str], target: Path
) -> str:
    """An error for each ``--accept-new`` path that names nothing known; ``""`` when none does.

    A recorded file that is already there gets a note: the same command may be run twice.
    """
    ids = {"all", "deleted", "misc", *(gid for _prefix, gid, _why in _ADDITION_GROUP_RULES)}
    back = {rel.as_posix() for rel in report.new} & recorded
    errors = ""
    for value in sorted(restore - ids - back):
        if value in recorded and (target / value).is_file():
            sys.stderr.write(f"note: --accept-new {value}: already there, nothing to restore\n")
        elif "/" in value or "." in value or value in recorded:
            errors += (
                f"error: --accept-new {value}: not a deleted file the upgrade can restore, and"
                " not an addition group. Run without --apply to list both.\n"
            )
    return errors


def _print_addition_gate(groups: dict[str, dict[str, Any]], undecided: set[str]) -> None:
    """Print the consent gate that blocks --apply until new groups are decided."""
    from rich.console import Console

    console = Console()
    console.print(
        "\n[bold yellow]New additions need a decision before --apply[/bold yellow] (#249):"
    )
    for gid in sorted(undecided):
        group = groups[gid]
        console.print(f"  [cyan]{gid}[/cyan] — {group['rationale']} ({len(group['paths'])} files)")
        for rel in group["paths"]:
            console.print(f"      {rel}")
    console.print(
        "\nDecide per group, then re-run with --apply:\n"
        "  --accept-new <id>    (or --accept-new all)\n"
        "  --decline-new <id>   (or --decline-new all)"
    )


# Canonical parser lives in scaffold.py (2026-07 review — de-triplicated).
_parse_version = parse_version


def _describe_version_span(prev: str | None, current: str | None) -> str:
    """Human description of the version span an upgrade crosses (#250)."""
    p, c = _parse_version(prev), _parse_version(current)
    if not p or not c or p == c:
        return ""
    # Format from the parsed tuple so a recorded "v" prefix or a "-rc" suffix
    # can't produce "vv1.2.3" or leak pre-release noise.
    pv, cv = ".".join(map(str, p)), ".".join(map(str, c))
    if c < p:
        return f"v{pv} → v{cv} (downgrade)"
    level = "major" if c[0] > p[0] else "minor" if c[1] > p[1] else "patch"
    return f"v{pv} → v{cv} ({level} update)"


def _print_addition_summary(
    groups: dict[str, dict[str, Any]], gate: dict[str, Any], span: str = ""
) -> None:
    """Frame addition groups as opt-in recommendations (#249/#250).

    Pull-and-recommend: new additions are surfaced with the version span they
    arrived in and are *never* auto-applied — the owner adopts or skips each.
    """
    from rich.console import Console

    console = Console()
    header = "recommended additions" if span else "addition groups"
    suffix = f" — {span}" if span else ""
    console.print(f"\n[bold]{header}{suffix}[/bold] (#250):")
    console.print(
        "[dim]Recommendations only — adopt with --accept-new <id>, skip with "
        "--decline-new <id> (or all); never auto-applied.[/dim]"
    )
    for gid in sorted(groups):
        if gid in gate["declined_now"]:
            status = "declined"
        elif gid in gate["accepted"]:
            status = "accepted"
        else:
            status = "undecided"
        group = groups[gid]
        console.print(
            f"  [cyan]{gid}[/cyan] [{status}] — {group['rationale']} ({len(group['paths'])} files)"
        )


# --- Clean-tree guard for --apply (#242) -----------------------------------

# Exit code when --apply is blocked by a dirty git work tree. Distinct from the
# addition-consent gate (2) so callers can tell the two preconditions apart.
_DIRTY_TREE_EXIT = 3


def _git_worktree_status(target: Path) -> str | None:
    """Return *target*'s porcelain work-tree status, or None when not under git.

    ``""`` means a clean subtree, a non-empty string means dirty, and None means
    *target* is not inside a git work tree (or git is unavailable) — callers
    read None as "cannot guard, and no git-based undo to offer". Scoped to
    *target* (``-- .``) so unrelated changes elsewhere in a monorepo do not
    block an upgrade that only writes here.
    """
    try:
        inside = subprocess.run(
            ["git", "-C", str(target), "rev-parse", "--is-inside-work-tree"],
            capture_output=True,
            text=True,
        )
    except OSError:
        return None  # git not installed
    if inside.returncode != 0 or inside.stdout.strip() != "true":
        return None
    status = subprocess.run(
        ["git", "-C", str(target), "status", "--porcelain", "--", "."],
        capture_output=True,
        text=True,
    )
    if status.returncode != 0:
        return None
    return status.stdout


def _git_prefix(target: Path) -> str:
    """Return ``git`` for an in-place target, else ``git -C <target>``.

    Printed restore/diff/commit hints must act on the upgraded subtree only —
    the guard checks the target with ``-- .``, so a clean subdir can pass even
    when sibling paths in the wider repo are dirty (#242 review). A bare
    ``git restore .`` from the repo root would then discard those untouched
    siblings; the ``-C <target>`` form keeps each command scoped to what the
    upgrade actually changed.
    """
    try:
        if target == Path.cwd():
            return "git"
    except OSError:
        pass
    return f"git -C {target}"


def _enforce_clean_tree(
    status: str | None,
    *,
    allow_dirty: bool,
    target: Path,
    reinvoke: str = "project-init upgrade --apply",
    override_flag: str = "--force",
) -> int | None:
    """Gate ``--apply`` on a clean work tree (#242); print guidance.

    Return an exit code to abort with, or None to proceed. A clean tree means
    the apply lands as the only uncommitted change, so it is trivially
    reviewable and revertible (see _print_undo_hint). Printed git commands are
    scoped to *target* so they never touch dirty repo siblings the guard left
    alone. *reinvoke*/*override_flag* name the caller's own command and dirty-
    tree flag so `add`/`remove` guidance doesn't point at `upgrade` (#528 QA).
    """
    from rich.console import Console

    console = Console()
    if status is None:
        console.print(
            "[yellow]note:[/yellow] target is not a git repository, or git "
            "status could not be determined — applying without a clean-tree "
            "guard and no git-based undo. If it should be a git repo, "
            "initialize and commit first."
        )
        return None
    if not status.strip():
        return None
    if allow_dirty:
        console.print(
            f"[yellow]{override_flag}:[/yellow] proceeding on a dirty work tree; "
            "your uncommitted changes and the apply will be intermixed in "
            "[bold]git diff[/bold]."
        )
        return None
    gx = _git_prefix(target)
    console.print(
        "[bold red]Apply blocked[/bold red] — the git work tree has "
        "uncommitted changes. Commit or stash them first so the apply lands "
        "as a single, reviewable, revertible diff:\n"
        f"  [bold]{gx} add . && {gx} commit[/bold]   (or [bold]{gx} stash[/bold])\n"
        f"then re-run [bold]{reinvoke}[/bold]. Override with "
        f"[bold]{override_flag}[/bold] (not recommended)."
    )
    return _DIRTY_TREE_EXIT


def _print_undo_hint(status: str | None, target: Path) -> None:
    """Show how to review or revert a just-applied upgrade (#242).

    *status* is the pre-apply work-tree state from _git_worktree_status: a clean
    tree (``""``) makes a scoped ``git restore`` safe; a dirty tree means
    --force was used and the upgrade is intermixed with the user's earlier
    edits, so only a review hint is shown. None (not git) prints nothing. Git
    commands are scoped to *target* so the restore can't touch dirty repo
    siblings the guard left alone.
    """
    from rich.console import Console

    console = Console()
    if status is None:
        return
    gx = _git_prefix(target)
    if not status.strip():
        console.print(
            f"\n[dim]↩ Undo this upgrade:[/dim] review with [bold]{gx} diff[/bold], "
            f"then discard edits with [bold]{gx} restore .[/bold] and delete any "
            f"newly added files listed by [bold]{gx} status[/bold]."
        )
    else:
        console.print(
            f"\n[dim]↩ Review this upgrade with [bold]{gx} diff[/bold][/dim] — it is "
            "intermixed with your earlier uncommitted changes, so do not "
            "blanket-restore."
        )


# --- Per-file interactive apply (#245) -------------------------------------

# Drift categories the interactive walk covers — new files keep the separate
# addition-consent gate (#249), so they are deliberately not prompted here.
_INTERACTIVE_LABELS = (
    ("changed", "update with the new render"),
    ("merged", "apply the 3-way auto-merge"),
    ("conflicts", "write the .new conflict sibling"),
)


def _interactive_select(report: DriftReport) -> None:
    """Walk each changed/merged/conflicting file, keeping only chosen ones (#245).

    Mutates *report* in place: a skipped file is removed from its category (and
    from ``merge_results``) so :func:`apply_drift` never touches it — it stays
    drifted and is re-offered next upgrade. ``new``/``removed`` are untouched.
    Per file the user picks [u]pdate / [s]kip / [d]iff (diff re-prompts).
    """
    from rich.console import Console
    from rich.prompt import Prompt

    console = Console()
    console.print(
        "\n[bold]Interactive apply[/bold] (#245) — per file: "
        "[bold]u[/bold]pdate · [bold]s[/bold]kip · [bold]d[/bold]iff"
    )
    for label, action in _INTERACTIVE_LABELS:
        paths = getattr(report, label)
        kept: list[Path] = []
        for rel in paths:
            choice = "d"
            while choice == "d":
                choice = Prompt.ask(
                    f"  [cyan]{label}[/cyan] {rel} — {action}?",
                    choices=["u", "s", "d"],
                    default="u",
                )
                if choice == "d":
                    _show_interactive_diff(console, report, rel)
            if choice == "u":
                kept.append(rel)
            else:
                console.print(f"    [dim]skipped {rel}[/dim]")
                report.merge_results.pop(rel, None)
                report.skipped.append(rel)
                # A skipped 'changed' file is unedited and stays at its recorded
                # render, so its manifest entry must survive (#245, Codex review);
                # merged/conflict skips are user-edited and stay unrecorded.
                if label == "changed":
                    report.skipped_unedited.append(rel)
        paths[:] = kept


def _show_interactive_diff(console: Console, report: DriftReport, rel: Path) -> None:
    """Print the drift (and any merge result) for one file during the walk."""
    diff = report.diffs.get(rel)
    if diff:
        console.print(_colorize_diff(diff))
    merged = report.merge_results.get(rel)
    if merged is not None:
        console.print(f"\n[dim]--- 3-way merge result for {rel} ---[/dim]")
        console.print(merged, markup=False, highlight=False)
    if not diff and merged is None:
        console.print("    [dim](no textual diff available)[/dim]")


def _adoption_target(target: Path, raw: str) -> Path:
    """*raw* as a target-relative path; absolute paths must lie inside *target*."""
    path = Path(raw)
    if path.is_absolute():
        try:
            return path.resolve().relative_to(target.resolve())
        except ValueError:
            return path
    return Path(path.as_posix().removeprefix("./"))


def _adoptable_render(
    target: Path, staging: Path, rel: Path, rendered_set: set[str], preserve_globs: list[str]
) -> tuple[str | None, str]:
    """``(render text, "")`` when *rel* can take a merge base, else ``(None, reason)``."""
    if rel.is_absolute() or rel.as_posix() not in rendered_set:
        return None, "not a file the templates render for this project"
    if rel == _CONFIG_REL or _is_preserved(rel, preserve_globs):
        return None, "not upgrade-managed (config or preserved), nothing to adopt"
    if not (target / rel).is_file():
        return (
            None,
            f"missing locally — `upgrade --apply --accept-new {rel.as_posix()}` restores it",
        )
    text = _decode((staging / rel).read_bytes())
    if text is None:
        return None, "binary render, which has no text merge base"
    return text, ""


def adopt_base(
    target: Path, staging: Path, rendered: list[Path], paths: list[str], *, legacy_layout: bool
) -> int:
    """Record the current render of each path as its merge base; files untouched (#1033).

    The supported form of the "write the render, --apply, restore" workaround:
    afterwards the local content counts as ``ours`` against an up-to-date base,
    so the next apply leaves it alone and later template changes 3-way merge.
    All-or-nothing: one unadoptable path records nothing. Returns an exit code.
    """
    if legacy_layout:
        sys.stderr.write(
            "error: --adopt-base needs the current .agents/ layout; run "
            "`project-init upgrade --apply` once to migrate, then adopt.\n"
        )
        return 1
    rendered_set = {rel.as_posix() for rel in rendered}
    preserve_globs = read_preserve_globs(target)
    base = read_base(target)
    errors: list[str] = []
    adopted: list[Path] = []
    for raw in paths:
        rel = _adoption_target(target, raw)
        text, why = _adoptable_render(target, staging, rel, rendered_set, preserve_globs)
        if text is None:
            errors.append(f"{raw}: {why}")
        else:
            base[rel.as_posix()] = text
            adopted.append(rel)
    if errors:
        for err in errors:
            sys.stderr.write(f"error: --adopt-base {err}\n")
        sys.stderr.write("error: no merge base recorded (all-or-nothing).\n")
        return 1
    write_base(target, base)
    for rel in adopted:
        print(f"adopted base: {rel} (file unchanged; local edits now merge against it)")
        stale = target / f"{rel.as_posix()}.new"
        if stale.exists():
            print(f"  note: {stale.relative_to(target)} is left over from an earlier conflict")
    return 0


def _replace_manifest_line(text: str, manifest: dict[str, str]) -> str:
    """*text* with the record's ``manifest:`` line rewritten to *manifest*; nothing else moves.

    Finds the line through :func:`_record_block_lines`, the reader's own walk, so
    any indent works. It raises :class:`UpgradeError` unless exactly one line
    matches: a silent no-op would let a flag print success and change nothing.
    """
    idx = text.find(_RECORD_MARKER)
    head, tail = text[:idx], text[idx:]
    lines = tail.splitlines(keepends=True)
    hits = [i for i, line in _record_block_lines(lines) if line.strip().startswith("manifest:")]
    if len(hits) != 1:
        msg = (
            f"scaffold record has {len(hits)} `manifest:` lines in .agents/config.yaml "
            "(expected exactly 1); fix the block by hand, nothing was changed."
        )
        raise UpgradeError(msg)
    i = hits[0]
    line = lines[i]
    eol = line[len(line.rstrip("\r\n")) :]
    indent = line[: len(line) - len(line.lstrip())]
    lines[i] = f"{indent}manifest: {json.dumps(manifest, sort_keys=True)}{eol}"
    return head + "".join(lines)


def _manifest_adoption_hashes(
    target: Path, manifest: dict[str, str], base: dict[str, str], paths: list[str]
) -> tuple[dict[str, str], list[str]]:
    """``({rel: current hash}, refusals)`` for the *paths* a manifest adoption names.

    A path with no merge-base entry is refused: ``upgrade --apply`` would read the
    recorded hash as "unedited" and overwrite the edit (#1109). The base, not the
    manifest hash, is what makes an edit survive an apply, and it cannot be set to
    the local bytes (local == base reads as unedited too), so ``--adopt-base``
    must record it first.
    """
    hashes: dict[str, str] = {}
    errors: list[str] = []
    for raw in paths:
        rel = _adoption_target(target, raw)
        key = rel.as_posix()
        if rel.is_absolute() or key not in manifest:
            errors.append(f"{raw}: not in scaffold.manifest (not a file the scaffolder recorded)")
        elif not (target / rel).is_file():
            errors.append(
                f"{raw}: missing locally — `upgrade --apply --accept-new {key}` restores it"
            )
        elif key not in base:
            errors.append(
                f"{raw}: no merge base, so a later `upgrade --apply` would overwrite the edit; "
                f"run `project-init upgrade --adopt-base {raw}` first (binary files have no "
                "merge base and cannot be adopted)"
            )
        else:
            hashes[key] = _hash_bytes((target / rel).read_bytes())
    return hashes, errors


def _adopt_manifest(target: Path, paths: list[str]) -> int:
    """Record the CURRENT bytes of each path as its ``scaffold.manifest`` hash (PI-1137).

    The route for a deliberate local edit: a drift check that compares the working
    tree to the manifest (fleet's) then reads clean. It needs no template render, and
    it rewrites exactly one line of ``.agents/config.yaml`` — the named paths' values
    on the ``manifest:`` line, at whatever indent the parser reads it — so no file, no other config key and no other manifest
    entry changes. The merge base is left alone on purpose: a local edit stays
    different from its base, so ``upgrade --apply`` still 3-way merges it instead of
    treating it as an unedited file to overwrite (#1109). A path with no base is
    refused, because without one the edit would be overwritten.
    All-or-nothing: one unadoptable path records nothing. Returns an exit code.
    """
    config_path = scaffold_record_path(target)
    try:
        text = config_path.read_text(encoding="utf-8")
        parsed = _parse_record_block(text)
    except (OSError, UnicodeDecodeError, UpgradeError) as e:
        sys.stderr.write(f"error: --adopt-manifest cannot read the scaffold record: {e}\n")
        return 1
    if parsed is None:
        sys.stderr.write(
            f"error: --adopt-manifest needs a scaffold record in {config_path}; run "
            "`project-init upgrade --apply` once to write it, then adopt.\n"
        )
        return 1
    manifest = parsed[2]
    base = read_base(target)
    hashes, errors = _manifest_adoption_hashes(target, manifest, base, paths)
    if errors:
        for err in errors:
            sys.stderr.write(f"error: --adopt-manifest {err}\n")
        sys.stderr.write("error: no manifest entry changed (all-or-nothing).\n")
        return 1
    changed = {key: h for key, h in hashes.items() if manifest[key] != h}
    if changed:
        try:
            new_text = _replace_manifest_line(text, {**manifest, **changed})
        except UpgradeError as e:
            sys.stderr.write(f"error: --adopt-manifest {e}\n")
            return 1
        config_path.write_text(new_text, encoding="utf-8", newline="\n")
    for key in sorted(hashes):
        state = "recorded" if key in changed else "already matched"
        print(f"adopted manifest: {key} ({state}; file unchanged)")
    return 0


def _manifest_forget_keys(
    target: Path, manifest: dict[str, str], paths: list[str]
) -> tuple[set[str], list[str]]:
    """``({keys to drop}, refusals)`` for the *paths* a manifest forget names."""
    drop: set[str] = set()
    errors: list[str] = []
    for raw in paths:
        rel = _adoption_target(target, raw)
        key = rel.as_posix()
        path = target / rel
        if rel.is_absolute() or key not in manifest:
            errors.append(f"{raw}: not in scaffold.manifest (not a file the scaffolder recorded)")
        elif path.is_symlink() and not path.exists():
            # dangling: still on disk (exists() follows it and says False), but --adopt-manifest
            # cannot hash it either, so name the way out instead of pointing at that flag
            errors.append(
                f"{raw}: a dangling symlink is still on disk — remove it (or restore the file "
                f"with `upgrade --apply --accept-new {key}`), then run this again"
            )
        elif path.is_symlink() or path.exists():
            errors.append(f"{raw}: still present — use --adopt-manifest for an edited file")
        else:
            drop.add(key)
    return drop, errors


def _forget_manifest(target: Path, paths: list[str]) -> int:
    """Drop each path's ``scaffold.manifest`` entry for a file the repo removed on purpose (PI-1137).

    The deletion counterpart of ``_adopt_manifest``: a renamed or retired scaffold file
    otherwise reads as ``missing`` drift forever. Only the ``manifest:`` line changes.
    Refuses a path the manifest does not list and a path still on disk (that one is
    ``--adopt-manifest``'s). All-or-nothing. Returns an exit code.
    """
    config_path = scaffold_record_path(target)
    try:
        text = config_path.read_text(encoding="utf-8")
        parsed = _parse_record_block(text)
    except (OSError, UnicodeDecodeError, UpgradeError) as e:
        sys.stderr.write(f"error: --forget-manifest cannot read the scaffold record: {e}\n")
        return 1
    if parsed is None:
        sys.stderr.write(f"error: --forget-manifest needs a scaffold record in {config_path}.\n")
        return 1
    manifest = parsed[2]
    drop, errors = _manifest_forget_keys(target, manifest, paths)
    if errors:
        for err in errors:
            sys.stderr.write(f"error: --forget-manifest {err}\n")
        sys.stderr.write("error: no manifest entry changed (all-or-nothing).\n")
        return 1
    try:
        new_text = _replace_manifest_line(
            text, {k: v for k, v in manifest.items() if k not in drop}
        )
    except UpgradeError as e:
        sys.stderr.write(f"error: --forget-manifest {e}\n")
        return 1
    config_path.write_text(new_text, encoding="utf-8", newline="\n")
    for key in sorted(drop):
        print(f"forgot manifest: {key} (removed on purpose; no file touched)")
    return 0


def _carry_baselines(target: Path, moves: _Moves) -> None:
    """Move the naming and doc baselines' lines across the paths this upgrade renamed (1.2.3).

    Without it the repo's own naming gate turns red on the upgrade that fixed the names:
    every finding at an old path is STALE and every moved file is judged NEW. It runs on
    an upgrade with no renames too, since a newer vendored judge leaves STALE lines alone.
    The doc gate judges docs/ only, so a record moved there from .agents/docs/ is new to it.
    """
    from project_init import naming_gate

    for script, rel in naming_gate.CARRIED_GATES:
        ok, msg = naming_gate.carry_renames(target, moves.files.values(), script, rel)
        if ok:
            sys.stdout.write(f"{msg}\n")
        elif msg != "no such gate":
            sys.stderr.write(
                f"note: {rel} NOT carried across the renames: {msg}\n"
                f"  Run `sh {script}` and update {rel} by hand.\n"
            )


def _seed_naming_baseline(target: Path, staging: Path, report: DriftReport) -> None:
    """Seed each ratchet gate's baseline (naming, toolchain, doc) from the upgraded repo's current findings.

    Runs only when this upgrade just added the baseline (still the pristine
    render), so an owner's hand-trimmed baseline is never overwritten and the gate
    is not red on day one. The script itself refuses a baseline that has rows.
    """
    from project_init import naming_gate

    laid = [p.relative_to(staging) for p in staging.rglob("*") if p.is_file()]
    for script, rel in naming_gate.SEEDED_GATES:
        dest = target / rel
        if rel not in report.new or not dest.is_file():
            continue
        if dest.read_bytes() != (staging / rel).read_bytes():
            continue
        ok, msg = naming_gate.seed_baseline(target, script, laid)
        if ok:
            sys.stdout.write(f"{msg}\n")
        else:
            sys.stderr.write(
                f"note: {rel} NOT seeded: {msg}\n"
                f"  The gate stays red/UNCHECKED until `sh {script} --seed` succeeds.\n"
            )


def _remeasure(
    target: Path,
    staging: Path,
    rendered: list[Path],
    manifest: dict[str, str],
    restore: frozenset[str],
) -> DriftReport:
    """Drift against the tree as it stands now, with the merge base under current keys."""
    base = _current_base(target)
    return compute_drift(target, staging, rendered, manifest, base, restore=restore)


def _migrate_moved_paths(
    target: Path,
    legacy_layout: bool,  # noqa: FBT001 — mirrors run_upgrade's own flag
    report: DriftReport,
    remeasure: Callable[[], DriftReport],
    rewrite_callers: Callable[[], object],
) -> tuple[DriftReport, _Moves]:
    """Move a project's files to where the render now puts them, then re-measure drift.

    Runs past the consent gate and before apply_drift (PI-813, PI-816), and both edges
    are load-bearing:
      - AFTER the gate, because a gated run returns 2 having applied nothing, and a run
        that applies nothing must not move the user's files either.
      - BEFORE apply_drift, or every moved file looks like a brand-new render and the
        fresh template is written over the user's copy — which is how the memory tier
        was lost (memory/MEMORY.md IS a template output, so "carry only unmanaged
        files" still clobbered it).
    Hence the re-measure rather than migrating up at the render: drift was measured
    against the pre-move tree, where the managed files sat elsewhere. Re-measuring turns
    them from "new" (overwrite) into "changed/merged" (3-way merge against the recorded
    base), which is what preserves user edits. Two moves use it: a pre-PI-606 ``.claude/``
    tree into ``.agents/``, then the naming-standard renames (which a legacy tree also needs).
    """
    if legacy_layout:
        _migrate_legacy_tree(target)
        _rekey_legacy_record(target)
    moves = _migrate_renamed_paths(target)
    rewrite_callers()
    report, migrated = remeasure(), report.migrated
    report.migrated = migrated
    return report, moves


def _print_planned_renames(renames: list[tuple[str, str]]) -> None:
    """On a dry run, say which paths an apply would rename (naming standard, 1.2.3)."""
    if renames:
        print(f"{len(renames)} path(s) renamed to the naming standard (applied on --apply):")
        for old, new in renames:
            print(f"  {old} -> {new}")


def _stamp_versions(variables: dict[str, str]) -> dict[str, str]:
    """The record's version fields set to what this run delivers."""
    from project_init import __plugin_version__, __version__

    variables = dict(variables)
    # Record the version span before bumping (#248/#250): version_prev is the
    # version we are upgrading FROM.
    variables["project_init_version_prev"] = variables.get("project_init_version", "")
    variables["project_init_version"] = __version__
    # Backfill fields added after older projects were scaffolded so the strict
    # re-render never crashes (configs predating #247/#248).
    variables.setdefault("profile", "individual")
    # The plugin payload tracks the running scaffolder (ADR-010): bump it
    # unconditionally, like project_init_version above. A setdefault is dead
    # here — _backfill_variables has already seeded the migration default
    # ("0.1.0"), which would stamp a stale plugin version into the visible
    # project fields on --apply (2026-07 review).
    variables["project_init_plugin_version"] = __plugin_version__
    # What this run delivers (yard#995): the version above does not move between releases.
    variables["project_init_digest"] = payload_digest()

    return variables


def run_upgrade(  # noqa: C901, PLR0913, PLR0915 — CLI entry point; options map 1:1 to flags
    target: Path,
    *,
    apply: bool,
    no_plugin: bool = False,
    accept_new: list[str] | None = None,
    decline_new: list[str] | None = None,
    interactive: bool = False,
    adopt: list[str] | None = None,
    enforcement: str | None = None,
    ci_runner: str | None = None,
) -> int:
    """Entry point for the upgrade subcommand; returns a process exit code.

    *enforcement* (``--enforcement``) sets the posture explicitly: ``advisory``
    records ``is_enforcement_lowered``, ``hard`` clears it (ADR-031). Omitted, a
    recorded explicit lowering is kept and anything else becomes ``hard``.

    *ci_runner* (``--ci-runner``) moves a private repo's checks to its own
    runners or back (#1226). Omitted, the recorded choice stands.

    *adopt* (``--adopt-base``) records the current render of those paths as
    their merge base in ``.agents/.upgrade-base.json`` and exits; the adopted
    files themselves are not compared or written.

    *no_plugin* switches the project to the fallback mode on this run:
    the re-render carries copied hooks/skills and local settings wiring,
    surfacing as new/changed files in the report.

    *interactive* (with *apply*) walks each changed/merged/conflicting file and
    lets the user update or skip it (#245); skipped files are left drifted.

    The clean-tree guard and post-apply undo hint (#242) live in the CLI layer
    (_upgrade_main), not here, so programmatic callers manage their own safety.
    """
    # Read BEFORE anything moves — the migration is what makes it stop being true,
    # and _migrate_legacy_tree must not run on a current project (there .claude/ is
    # a generated mirror of .agents/, not user content).
    legacy_layout = is_legacy_layout(target)
    try:
        preset_name, variables, manifest, migrated = read_scaffold_record(target)
    except UpgradeError as e:
        sys.stderr.write(f"error: {e}\n")
        return 1

    if no_plugin and not variables.get("no_plugin"):
        sys.stderr.write(
            "note: switching to the no-plugin fallback — copied hooks/skills "
            "and local wiring will appear as new/changed files.\n"
        )
        variables = {**variables, "no_plugin": "true", "plugin_mode": ""}

    variables = _raise_enforcement(_stamp_versions(variables), enforcement)
    if ci_runner is not None:
        from project_init.variables import ci_runner_variables

        variables = {**variables, **ci_runner_variables(ci_runner)}

    staging_root = Path(tempfile.mkdtemp(prefix="project-init-upgrade-"))
    staging = staging_root / "render"
    try:
        try:
            rendered = _render_staging(preset_name, variables, staging, detect_root=target)
        except Exception as e:  # noqa: BLE001 — any render failure is fatal here
            sys.stderr.write(f"error: re-render failed: {e}\n")
            return 1
        if adopt:
            return adopt_base(target, staging, rendered, adopt, legacy_layout=legacy_layout)

        # Renamed template paths (naming standard, 1.2.3) are measured under their new names from
        # the start, so a rename is never mistaken for a brand-new file.
        # The script paths the project held before anything moves, for its callers.
        had = set(manifest) | set(read_base(target))
        # The gate reads the record as written: an old-layout tree is all new to it.
        listed = set(_rekey_renamed(manifest))
        if legacy_layout:
            manifest = _from_legacy(manifest)
            had = set(_from_legacy(dict.fromkeys(had, "")))
        had |= _old_script_files(target)
        manifest, renames = _rekey_renamed(manifest), planned_renames(target)
        recorded = set(manifest) | set(_current_base(target))
        restore = frozenset(PurePosixPath(a).as_posix() for a in accept_new or [])
        report = _remeasure(target, staging, rendered, manifest, restore)
        report.migrated = migrated
        if wrong := _wrong_accepts(restore, report, recorded, target):
            sys.stderr.write(wrong)
            return 1
        # Opt-in consent for new additions (#249): bucket genuinely-new files
        # into groups and require an accept/decline decision before --apply
        # touches them. A file in the recorded manifest that is merely missing is
        # a restoration the user already consented to — not gated.
        # A deleted file the owner asked back for needs no second decision.
        asked = recorded if "deleted" in restore else recorded & restore
        genuinely_new = [rel for rel in report.new if rel.as_posix() not in listed | asked]
        groups = _addition_groups(genuinely_new, staging)
        group_ids = [g for g in restore if g != "deleted" and g not in recorded]
        gate = _resolve_addition_consent(target, groups, group_ids, decline_new or [])
        # Surface the version-span changelog/action-required notes (#244) BEFORE
        # the addition gate: a direct --apply that stops at the gate must still
        # show the upgrade warnings, not hide them until a re-run (Codex review).
        _print_migration_notes(
            variables.get("project_init_version_prev"),
            variables.get("project_init_version"),
        )
        if apply and gate["undecided"]:
            _print_addition_gate(groups, gate["undecided"])
            return 2
        # Run apply even with zero file drift: the config version line and the
        # scaffold record must still refresh to the current tool version.
        if apply:
            report, moves = _migrate_moved_paths(
                target,
                legacy_layout,
                report,
                lambda: _remeasure(target, staging, rendered, manifest, restore),
                lambda: _Callers(target, had, staging, manifest).scan("write"),
            )
            suppressed = {p for gid in gate["declined_now"] for p in groups[gid]["paths"]}
            report.new = [rel for rel in report.new if rel not in suppressed]
            # Per-file interactive walk (#245): drop the files the user skips so
            # apply_drift only touches the chosen ones. New-file additions keep
            # the group-level consent gate above, so they are not re-prompted.
            if interactive and (report.changed or report.merged or report.conflicts):
                _interactive_select(report)
            apply_drift(target, staging, report, preset_name, variables)
            # Re-project .claude/ from the now-updated target .agents/ (#627).
            # apply_drift only writes the `rendered` set, which never includes
            # the derived .claude/ projection — without this an upgraded project
            # keeps a stale (or absent) .claude/ and Claude Code loads old config.
            # first_scaffold=False: the target's .claude/ is our own projection.
            _generate_claude_projection(
                target,
                first_scaffold=False,
                plugin_mode=bool(variables.get("plugin_mode")),
            )
            _write_declined(target, gate["declined_map"])
            _carry_baselines(target, moves)
            _print_dead_links(target, moves)
        _print_report(report, applied=apply, renames=renames)
        _report_callers(_Callers(target, had, staging, manifest), applied=apply)
        if groups:
            span = _describe_version_span(
                variables.get("project_init_version_prev"),
                variables.get("project_init_version"),
            )
            _print_addition_summary(groups, gate, span)
    finally:
        shutil.rmtree(staging_root, ignore_errors=True)
    return 0
