"""yard#1169: an upgrade keeps the owner's callers working, and keeps what the owner deleted deleted.

A project is scaffolded, then aged in place: chosen scripts go back to their pre-rename
names on disk, in the record and in the merge base.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from project_init.__main__ import main
from project_init.upgrade import read_base, read_recorded_manifest, run_upgrade

_CONFIG = Path(".agents/config.yaml")
_BASE = Path(".agents/.upgrade-base.json")
_AGED = {
    ".agents/scripts/lint-context-budget.sh": ".agents/scripts/lint_context_budget.sh",
    ".agents/scripts/generate-code-map.py": ".agents/scripts/gen_code_map.py",
}


@pytest.fixture(scope="module")
def pristine(tmp_path_factory: pytest.TempPathFactory) -> Path:
    target = tmp_path_factory.mktemp("callers") / "proj"
    args = ["--preset", "obsidian-only", "--non-interactive", "--name", "callers"]
    assert main([str(target), *args, "--description", "d", "--language", "python"]) == 0
    return target


@pytest.fixture
def proj(pristine: Path, tmp_path: Path) -> Path:
    target = tmp_path / "proj"
    shutil.copytree(pristine, target, symlinks=True)
    return target


def _age(target: Path) -> None:
    for new, old in _AGED.items():
        (target / new).rename(target / old)
    for rel in (_CONFIG, _BASE, Path("justfile")):
        data = (target / rel).read_bytes()
        for new, old in _AGED.items():
            data = data.replace(Path(new).name.encode(), Path(old).name.encode())
        (target / rel).write_bytes(data)


def _upgrade(target: Path, **kwargs: object) -> None:
    assert run_upgrade(target, apply=True, **kwargs) == 0


def _tree(target: Path) -> dict[str, bytes]:
    return {
        p.relative_to(target).as_posix(): p.read_bytes()
        for p in sorted(target.rglob("*"))
        if p.is_file() and "__pycache__" not in p.parts
    }


def _put(target: Path, rel: str, body: bytes) -> Path:
    path = target / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body)
    return path


def _workflow(target: Path, body: bytes) -> Path:
    return _put(target, ".github/workflows/own.yml", body)


# --- callers of a renamed script ------------------------------------------

_OWN_RECIPE = (
    b"\n# owner\tline  \nmine:\n"
    b"\tbash ./.agents/scripts/lint_context_budget.sh\n"
    b'\tpython "$CLAUDE_PROJECT_DIR"/.agents/scripts/gen_code_map.py\n'
    b"\techo my-gen_code_map.py gen_code_map.py.bak gen_code_map_py"
)


def test_a_kept_justfile_calls_the_new_names_and_keeps_every_other_byte(proj: Path) -> None:
    _age(proj)
    before = (proj / "justfile").read_bytes() + _OWN_RECIPE
    (proj / "justfile").write_bytes(before)
    _upgrade(proj)
    # The path behind a variable is left alone; only the scaffold's own paths change.
    expected = before.replace(b"scripts/lint_context_budget.sh", b"scripts/lint-context-budget.sh")
    expected = expected.replace(
        b"python .agents/scripts/gen_code_map.py", b"python .agents/scripts/generate-code-map.py"
    )
    assert (proj / "justfile").read_bytes() == expected


def test_only_the_path_changes_in_a_workflow(proj: Path) -> None:
    _age(proj)
    wf = _workflow(proj, b"run: sh .agents/scripts/gen_code_map.py\r\nx: 1  \r\nlast")
    _upgrade(proj)
    assert wf.read_bytes() == b"run: sh .agents/scripts/generate-code-map.py\r\nx: 1  \r\nlast"


@pytest.mark.parametrize(
    "line",
    [
        b"run: python gen_code_map.py",
        b"run: python tools/gen_code_map.py",
        b"run: cd .agents/scripts && ./gen_code_map.py",
        b'run: python "$HOME"/.agents/scripts/gen_code_map.py',
        b'run: python "$HOME/bin/".agents/scripts/gen_code_map.py',
        b'run: python "$CLAUDE_PROJECT_DIR"/.agents/scripts/gen_code_map.py',
        b"see: https://example.com/tools/gen_code_map.py",
        b"see: https://example.com/.agents/scripts/gen_code_map.py",
        b"see: 'https://example.com/get?file=.agents/scripts/gen_code_map.py'",
        b"run: cd other && python .agents/scripts/gen_code_map.py",
        b"run: make --directory other .agents/scripts/gen_code_map.py",
    ],
)
def test_a_reference_that_cannot_be_rewritten_is_named_with_its_line(
    proj: Path, capsys: pytest.CaptureFixture[str], line: bytes
) -> None:
    _age(proj)
    body = b"name: own\n" + line + b"\n"
    wf = _workflow(proj, body)
    _upgrade(proj)
    assert wf.read_bytes() == body
    assert ".github/workflows/own.yml:2: gen_code_map.py" in capsys.readouterr().err


_CALL = "python .agents/scripts/gen_code_map.py"


@pytest.mark.parametrize(
    ("rel", "body", "line"),
    [
        (
            ".github/workflows/own.yml",
            f"steps:\n  - run: {_CALL}\n    working-directory: sub\n",
            2,
        ),
        (".github/workflows/own.yml", f"steps:\n  - run: |\n      cd sub\n      {_CALL}\n", 4),
        ("justfile", f"set working-directory := 'sub'\nm:\n  {_CALL}\n", 3),
        ("justfile", f"[working-directory: 'sub']\nm:\n  {_CALL}\n", 3),
        (".github/hooks/own", f"#!/bin/sh\ncd sub\n{_CALL}\n", 3),
    ],
)
def test_a_path_under_another_working_directory_is_named_not_rewritten(
    proj: Path, capsys: pytest.CaptureFixture[str], rel: str, body: str, line: int
) -> None:
    _age(proj)
    path = _put(proj, rel, body.encode())
    _upgrade(proj)
    assert path.read_text() == body
    assert f"{rel}:{line}: gen_code_map.py" in capsys.readouterr().err


def test_a_hook_that_changes_to_the_repo_root_is_still_rewritten(proj: Path) -> None:
    _age(proj)
    head = '#!/bin/sh\ncd "$(git rev-parse --show-toplevel)"\n'
    hook = _put(proj, ".github/hooks/own", f"{head}{_CALL}\n".encode())
    _upgrade(proj)
    assert hook.read_text() == f"{head}python .agents/scripts/generate-code-map.py\n"


@pytest.mark.parametrize(
    ("glob", "rel"), [("justfile", "justfile"), (".github/*", ".github/CODEOWNERS")]
)
def test_a_preserved_file_is_never_edited_and_is_named(
    proj: Path, capsys: pytest.CaptureFixture[str], glob: str, rel: str
) -> None:
    _age(proj)
    body = b"mine:\n\tsh .agents/scripts/lint_context_budget.sh\n"
    _put(proj, rel, body)
    config = (proj / _CONFIG).read_text()
    (proj / _CONFIG).write_text(f'preserve: ["{glob}"]\n' + config)
    _upgrade(proj)
    assert (proj / rel).read_bytes() == body
    assert f"{rel}:2: lint_context_budget.sh" in capsys.readouterr().err


@pytest.mark.parametrize(
    "rel",
    [
        "Makefile",
        "ci.just",
        ".github/actions/x/action.yml",
        ".pre-commit-config.yaml",
        "web/package.json",
        "CODEOWNERS",
        "scripts/own.sh",
        "tools/own",
        ".agents/scripts/own.sh",
        ".agents/hooks/own.sh",
    ],
)
def test_a_stale_mention_elsewhere_is_named_and_left(
    proj: Path, capsys: pytest.CaptureFixture[str], rel: str
) -> None:
    _age(proj)
    body = b"\nsh .agents/scripts/lint_context_budget.sh\n"
    _put(proj, rel, body)
    _upgrade(proj)
    assert (proj / rel).read_bytes() == body
    assert f"{rel}:2: lint_context_budget.sh" in capsys.readouterr().err


def test_a_kept_shipped_script_naming_a_renamed_sibling_is_named(
    proj: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _age(proj)
    rel = ".agents/scripts/push-branch.sh"
    body = b'#!/bin/sh\n. "$SCRIPT_DIR/gen_code_map.py"\n'
    _put(proj, rel, body)
    _upgrade(proj)
    assert (proj / rel).read_bytes() == body
    assert f"{rel}:2: gen_code_map.py" in capsys.readouterr().err


def test_the_report_of_stale_mentions_is_bounded(
    proj: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _age(proj)
    _put(proj, "Makefile", b"x .agents/scripts/gen_code_map.py\n" * 200)
    _upgrade(proj)
    err = capsys.readouterr().err
    assert err.count("Makefile:") == 50
    assert "and 150 more" in err


def test_a_linked_caller_is_not_written_through(
    proj: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _age(proj)
    shared = tmp_path / "shared.yml"
    shared.write_bytes(b"run: sh .agents/scripts/lint_context_budget.sh\n")
    wf = proj / ".github/workflows/own.yml"
    wf.parent.mkdir(parents=True, exist_ok=True)
    wf.symlink_to(shared)
    _upgrade(proj)
    assert shared.read_bytes() == b"run: sh .agents/scripts/lint_context_budget.sh\n"
    assert ".github/workflows/own.yml:1: lint_context_budget.sh" in capsys.readouterr().err


def test_a_caller_behind_a_linked_directory_is_named_and_left(
    proj: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _age(proj)
    body = b"sh .agents/scripts/lint_context_budget.sh\n"
    outside = _put(tmp_path / "shared", "own", body)
    shutil.rmtree(proj / ".github/hooks")
    (proj / ".github/hooks").symlink_to(outside.parent)
    _upgrade(proj)
    assert outside.read_bytes() == body
    assert ".github/hooks/own:1: lint_context_budget.sh" in capsys.readouterr().err


def test_a_second_upgrade_changes_nothing_more(proj: Path) -> None:
    _age(proj)
    with (proj / "justfile").open("ab") as fh:
        fh.write(_OWN_RECIPE)
    (proj / ".agents/scripts/lint_context_budget.sh").write_bytes(b"#!/bin/sh\necho mine\n")
    (proj / ".github/workflows/ci.yml").unlink()
    _upgrade(proj)
    first = _tree(proj)
    _upgrade(proj)
    assert _tree(proj) == first
    # The renamed-and-edited script kept the owner's text under its new name.
    assert (
        proj / ".agents/scripts/lint-context-budget.sh"
    ).read_bytes() == b"#!/bin/sh\necho mine\n"


def _findings(captured: pytest.CaptureResult[str]) -> tuple[set[str], set[str]]:
    rewrites = re.findall(r"(?:would rewrite|rewrote) renamed script names in (\S+)", captured.out)
    return set(rewrites), set(re.findall(r"^  (\S+:\d+: \S+)$", captured.err, re.MULTILINE))


def test_a_dry_run_writes_nothing_and_lists_what_the_real_run_does(
    proj: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _age(proj)
    with (proj / "justfile").open("ab") as fh:
        fh.write(_OWN_RECIPE)
    _workflow(proj, b"run: sh .agents/scripts/gen_code_map.py\nrun: gen_code_map.py\n")
    _put(proj, "Makefile", b"x:\n\tsh .agents/scripts/lint_context_budget.sh\n")
    capsys.readouterr()
    before = _tree(proj)
    assert run_upgrade(proj, apply=False) == 0
    captured = capsys.readouterr()
    assert _tree(proj) == before
    assert "deleted by you" not in captured.out
    _upgrade(proj)
    real = _findings(capsys.readouterr())
    assert _findings(captured) == real
    assert real[0] == {"justfile", ".github/workflows/own.yml"}
    assert "Makefile:2: lint_context_budget.sh" in real[1]


# --- files the owner deleted ------------------------------------------------

_WF = ".github/workflows/validate-pr.yml"


def test_a_deleted_file_stays_deleted_and_the_report_says_how_to_restore_it(
    proj: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (proj / _WF).unlink()
    for accept in ([], [], ["all"]):
        _upgrade(proj, accept_new=accept)
        out = capsys.readouterr().out
        assert not (proj / _WF).exists()
        assert _WF in out
        assert f"--accept-new {_WF}" in out
        assert _WF in read_recorded_manifest(proj)


@pytest.mark.parametrize("accept", [_WF, "./" + _WF, "deleted"])
def test_accepting_a_deleted_file_restores_it(proj: Path, accept: str) -> None:
    original = (proj / _WF).read_bytes()
    (proj / _WF).unlink()
    _upgrade(proj, accept_new=[accept])
    assert (proj / _WF).read_bytes() == original


@pytest.mark.parametrize("wrong", ["nope/typo.yml", "nope.md", ".github/workflows"])
@pytest.mark.parametrize("apply", [True, False])
def test_a_wrong_accept_path_fails_and_says_so(
    proj: Path,
    capsys: pytest.CaptureFixture[str],
    wrong: str,
    apply: bool,  # noqa: FBT001
) -> None:
    (proj / _WF).unlink()
    before = _tree(proj)
    assert run_upgrade(proj, apply=apply, accept_new=[wrong]) == 1
    assert f"--accept-new {wrong}: not a deleted file" in capsys.readouterr().err
    assert _tree(proj) == before


def test_an_edited_file_deleted_after_an_upgrade_stays_deleted(proj: Path) -> None:
    with (proj / _WF).open("a") as fh:
        fh.write("# mine\n")
    _upgrade(proj)
    assert _WF not in read_recorded_manifest(proj)  # an edited file leaves the manifest
    assert _WF in read_base(proj)
    (proj / _WF).unlink()
    _upgrade(proj)
    assert not (proj / _WF).exists()


def test_a_deleted_guard_is_named_on_stderr(proj: Path, capsys: pytest.CaptureFixture[str]) -> None:
    hook = ".agents/hooks/prod_guard.py"
    (proj / hook).unlink()
    _upgrade(proj)
    assert not (proj / hook).exists()
    err = capsys.readouterr().err
    assert "enforcement" in err
    assert hook in err


def test_the_enforcement_warning_names_ci_secret_scan_and_owners(
    proj: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    guards = [".github/workflows/ci.yml", ".gitleaks.toml", ".github/CODEOWNERS"]
    for rel in guards:
        (proj / rel).unlink()
    _upgrade(proj)
    err = capsys.readouterr().err
    assert [g for g in guards if f"  {g}\n" not in err] == []


def test_a_file_new_in_this_version_still_waits_for_a_decision(proj: Path) -> None:
    (proj / _WF).unlink()
    for rel in (_CONFIG, _BASE):
        data = (proj / rel).read_bytes()
        (proj / rel).write_bytes(data.replace(_WF.encode(), b"never/recorded.yml"))
    assert run_upgrade(proj, apply=True) == 2
    assert not (proj / _WF).exists()


def test_a_renamed_script_the_owner_deleted_stays_deleted(
    proj: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _age(proj)
    (proj / ".agents/scripts/gen_code_map.py").unlink()
    _workflow(proj, b"run: python .agents/scripts/gen_code_map.py\n")
    _upgrade(proj)
    assert not (proj / ".agents/scripts/generate-code-map.py").exists()
    captured = capsys.readouterr()
    assert "--accept-new .agents/scripts/generate-code-map.py" in captured.out
    assert "own.yml:1: gen_code_map.py" in captured.err  # its caller is named


def test_a_justfile_kept_as_a_conflict_is_still_pointed_at_the_new_names(proj: Path) -> None:
    _age(proj)
    before = b"mine:\n\tbash .agents/scripts/lint_context_budget.sh\n"
    (proj / "justfile").write_bytes(before)
    _upgrade(proj)
    assert (proj / "justfile.new").is_file()
    assert (
        proj / "justfile"
    ).read_bytes() == b"mine:\n\tbash .agents/scripts/lint-context-budget.sh\n"


def test_a_code_map_under_its_old_name_renders_the_same_on_both_runs(proj: Path) -> None:
    (proj / ".agents/docs/CODE_MAP.md").write_text("# map\n")
    _upgrade(proj)
    first = _tree(proj)
    _upgrade(proj)
    assert _tree(proj) == first
    assert "`.agents/docs/code-map.md`" in (proj / "AGENTS.md").read_text()


# --- the old .claude/ layout -------------------------------------------------

_LEGACY_CALL = b"mine:\n\tsh .claude/scripts/lint_context_budget.sh\n"


def _to_legacy(target: Path) -> None:
    _age(target)
    shutil.rmtree(target / ".claude", ignore_errors=True)
    (target / ".agents").rename(target / ".claude")
    for rel in (".claude/config.yaml", ".claude/.upgrade-base.json"):
        data = (target / rel).read_bytes()
        (target / rel).write_bytes(data.replace(b'".agents/', b'".claude/'))
    (target / "justfile").write_bytes(_LEGACY_CALL)
    (target / ".claude/hooks/prod_guard.py").unlink()


def test_the_old_layout_keeps_calls_honest_and_deleted_files_deleted(
    proj: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _to_legacy(proj)
    before = _tree(proj)
    assert run_upgrade(proj, apply=False) == 0
    dry = capsys.readouterr()
    assert _tree(proj) == before
    assert "justfile:2: lint_context_budget.sh" in dry.err
    assert "--accept-new .agents/scripts/lint-context-budget.sh" not in dry.out
    _upgrade(proj, accept_new=["all"])
    assert (proj / "justfile").read_bytes() == _LEGACY_CALL
    assert "justfile:2: lint_context_budget.sh" in capsys.readouterr().err
    assert not (proj / ".agents/hooks/prod_guard.py").exists()
    assert not (proj / ".claude/hooks/prod_guard.py").exists()
    assert (proj / ".agents/scripts/lint-context-budget.sh").is_file()
    _upgrade(proj, accept_new=["all"])
    assert not (proj / ".agents/hooks/prod_guard.py").exists()


# --- second review ------------------------------------------------------------


def test_a_rewrite_never_turns_a_clean_merge_into_a_conflict(
    proj: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    hooks = ".github/hooks/pre-push"
    pairs = {
        "start-issue.sh": "start_issue.sh",
        "create-pr-without-issue.sh": "create_nojira_pr.sh",
    }
    for new, old in pairs.items():
        (proj / ".agents/scripts" / new).rename(proj / ".agents/scripts" / old)
    for rel in (str(_CONFIG), str(_BASE), hooks):
        data = (proj / rel).read_bytes()
        for new, old in pairs.items():
            data = data.replace(new.encode(), old.encode())
        (proj / rel).write_bytes(data)
    (proj / hooks).write_bytes((proj / hooks).read_bytes() + b"# owner line\n")
    _upgrade(proj)
    assert not (proj / f"{hooks}.new").exists()
    text = (proj / hooks).read_text()
    assert "start-issue.sh or create-pr-without-issue.sh" in text
    assert "# owner line" in text


def test_accepting_an_existing_recorded_file_is_a_note(
    proj: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (proj / _WF).unlink()
    _upgrade(proj, accept_new=[_WF])
    (proj / ".github/workflows/ci.yml").unlink()
    capsys.readouterr()
    _upgrade(proj, accept_new=[_WF, ".github/workflows/ci.yml"])
    assert f"--accept-new {_WF}: already there" in capsys.readouterr().err
    assert (proj / ".github/workflows/ci.yml").is_file()


@pytest.mark.parametrize(
    "rel",
    [
        "backend/justfile",
        "Dockerfile",
        "contracts/fresh.tsv",
        "lefthook.yml",
        "docs/how-to/own.md",
        "src/run.ts",
        "own-tool",
        ".claude/commands/own.md",
    ],
)
def test_a_stale_mention_in_any_text_file_is_named(
    proj: Path, capsys: pytest.CaptureFixture[str], rel: str
) -> None:
    _age(proj)
    _put(proj, rel, b"sh .agents/scripts/gen_code_map.py\n")
    _upgrade(proj)
    assert f"{rel}:1: gen_code_map.py" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("rel", "body"),
    [
        ("CHANGELOG.md", b"gen_code_map.py\n"),
        ("poetry.lock", b"gen_code_map.py\n"),
        ("vendor/naming/registry/renames.tsv", b"gen_code_map.py\n"),
        ("logo.bin", b"\0gen_code_map.py\n"),
    ],
)
def test_history_locks_and_binaries_are_not_reported(
    proj: Path, capsys: pytest.CaptureFixture[str], rel: str, body: bytes
) -> None:
    _age(proj)
    _put(proj, rel, body)
    _upgrade(proj)
    assert rel not in capsys.readouterr().err


def test_in_a_git_project_ignored_files_are_not_read(
    proj: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    subprocess.run(["git", "init", "-q", str(proj)], check=True)
    _age(proj)
    _put(proj, "build/out.sh", b"gen_code_map.py\n")
    with (proj / ".gitignore").open("a") as fh:
        fh.write("build/\n")
    _put(proj, "tools/mine.sh", b"gen_code_map.py\n")
    _upgrade(proj)
    err = capsys.readouterr().err
    assert "tools/mine.sh:1:" in err
    assert "build/out.sh" not in err


@pytest.mark.parametrize(
    "body",
    [
        f"run: |\n  uv run --directory other \\\n    {_CALL}\n",
        f"run: |\n  env -C other \\\n    {_CALL}\n",
        f"run: ssh host {_CALL}\n",
        f"run: docker run -w /srv/other img {_CALL}\n",
        f"run: >\n  uv run --directory other\n  {_CALL}\n",
        "steps:\n  - uses: actions/checkout@v4\n    with:\n      repository: a/b\n"
        f"  - run: {_CALL}\n",
        f"steps:\n  - uses: actions/checkout@v4\n    with:\n      path: sub\n  - run: {_CALL}\n",
    ],
)
def test_anything_but_the_plain_case_is_named_not_rewritten(
    proj: Path, capsys: pytest.CaptureFixture[str], body: str
) -> None:
    _age(proj)
    wf = _workflow(proj, body.encode())
    _upgrade(proj)
    assert wf.read_text() == body
    assert "own.yml:" in capsys.readouterr().err


def test_a_dry_run_lists_mentions_in_an_edited_script_that_is_renamed(
    proj: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _age(proj)
    script = ".agents/scripts/gen_code_map.py"
    with (proj / script).open("a") as fh:
        fh.write("# then lint_context_budget.sh\n")
    capsys.readouterr()
    assert run_upgrade(proj, apply=False) == 0
    dry = _findings(capsys.readouterr())
    _upgrade(proj)
    real = _findings(capsys.readouterr())
    assert dry == real
    assert any(ref.startswith(".agents/scripts/generate-code-map.py:") for ref in real[1])


def test_the_bound_cuts_prose_first_and_never_a_workflow(
    proj: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _age(proj)
    _put(proj, ".agents/scripts/own.sh", b"gen_code_map.py\n" * 60)
    _put(proj, "docs/aaa.md", b"gen_code_map.py\n")
    _workflow(proj, b"run: gen_code_map.py\n")
    _upgrade(proj)
    err = capsys.readouterr().err
    assert ".github/workflows/own.yml:1:" in err
    assert "docs/aaa.md" not in err


def test_a_case_only_rename_is_reported_under_its_new_name_in_a_git_project(
    proj: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _age(proj)
    memory = proj / ".agents/memory"
    (memory / "schema.md").rename(memory / "SCHEMA.md")
    (memory / "SCHEMA.md").write_text("run gen_code_map.py\n")
    subprocess.run(["git", "init", "-q", str(proj)], check=True)
    subprocess.run(["git", "-C", str(proj), "add", "-A"], check=True)
    capsys.readouterr()
    assert run_upgrade(proj, apply=False) == 0
    dry = _findings(capsys.readouterr())
    _upgrade(proj)
    assert _findings(capsys.readouterr()) == dry
    assert ".agents/memory/schema.md:1: gen_code_map.py" in dry[1]


def test_a_tracked_name_that_is_not_utf8_does_not_stop_the_upgrade(proj: Path) -> None:
    _age(proj)
    subprocess.run(["git", "init", "-q", str(proj)], check=True)
    git = ["git", "-C", str(proj)]
    subprocess.run([*git, "add", "-A"], check=True)
    blob = subprocess.run(
        [*git, "hash-object", "-w", "--stdin"], input=b"x", capture_output=True, check=True
    ).stdout.strip()
    # Through the index: some disks refuse to create such a name.
    rows = b"".join(b"100644 %s\t%s\0" % (blob, name) for name in (b"caf\xe9.txt", b"caf\xe9.md"))
    subprocess.run([*git, "update-index", "-z", "--index-info"], input=rows, check=True)
    justfile = proj / "justfile"
    assert "gen_code_map.py" in justfile.read_text()
    _upgrade(proj)
    assert "gen_code_map.py" not in justfile.read_text()


@pytest.mark.parametrize("ignored", ["the project", "its justfile"])
def test_callers_git_ignores_are_still_rewritten(proj: Path, ignored: str) -> None:
    _age(proj)
    with (proj / "justfile").open("a") as fh:
        fh.write("\nown-map:\n    python .agents/scripts/gen_code_map.py\n")
    root = proj.parent if ignored == "the project" else proj
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    with (root / ".gitignore").open("a") as fh:
        fh.write("/proj/\n" if ignored == "the project" else "/justfile\n")
    _upgrade(proj)
    assert "gen_code_map.py" not in (proj / "justfile").read_text()


@pytest.mark.parametrize(
    "body",
    [
        b"    - uses: actions/checkout@v4\n      with: {repository: a/b}\n"
        b"    - run: python .agents/scripts/gen_code_map.py\n",
        b"    - run: git clone https://example.test/a.git . && python .agents/scripts/gen_code_map.py\n",
    ],
)
def test_a_call_in_another_repository_is_reported_not_rewritten(
    proj: Path, capsys: pytest.CaptureFixture[str], body: bytes
) -> None:
    _age(proj)
    own = _workflow(proj, body)
    _upgrade(proj)
    assert own.read_bytes() == body
    assert ".github/workflows/own.yml:" in capsys.readouterr().err
