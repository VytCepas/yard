"""harbor#967: every scaffold and upgrade carries harbor's naming gate, as a ratchet.

The gate is ``gates/naming-check.sh`` judging with the vendored package in
``vendor/naming/``. These tests run the real script on real scaffolds:

* a fresh ``project-init`` scaffold has the gate and passes on its own tree
  (the template's own findings are baselined at scaffold time);
* red check: plant a bad name -> NEW, red; remove it -> green; delete a baselined
  file -> STALE, red; every outcome is the script's exit code, not a text match
  on the script;
* with neither a vendored package nor a harbor checkout the gate says UNCHECKED
  and exits 3, and an edited vendored file is red, never a pass;
* an upgrade of a repo that predates the gate adds it with a baseline seeded from
  the repo's current findings, so it is not red on day one;
* a project with names of its own keeps its forms: next month's file passes, a form that
  is new to its folder is red, and what the scaffold laid itself makes no form (harbor#1961).
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from project_init.__main__ import main
from project_init.scaffold import scaffold
from project_init.upgrade import run_upgrade, write_scaffold_record
from tests.helpers import make_variables, memory_preset

pytestmark = pytest.mark.skipif(
    shutil.which("git") is None, reason="the naming gate reads the tree through git"
)

_GATE = ["sh", "gates/naming-check.sh"]
_PLANTED = "Planted_Case.md"


def _gate(target: Path, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
    e = {**os.environ, **env}
    return subprocess.run(
        [*_GATE, *args],
        cwd=target,
        capture_output=True,
        text=True,
        check=False,
        timeout=180,
        env=e,
    )


def _rows(target: Path) -> list[str]:
    text = (target / "gates/naming.baseline").read_text(encoding="utf-8")
    return [ln for ln in text.splitlines() if ln and not ln.startswith("#")]


def _add(root: Path, *files: str) -> None:
    for rel in files:
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text("x\n", encoding="utf-8")


def _scaffolded(target: Path) -> Path:
    """What the real CLI path makes of *target* (it seeds the baseline)."""
    rc = main(
        [
            str(target),
            "--non-interactive",
            "--preset",
            "obsidian-only",
            "--name",
            "naming-gate-test",
            "--description",
            "naming gate",
            "--language",
            "python",
        ]
    )
    assert rc == 0
    return target


@pytest.fixture(scope="module")
def fresh_scaffold(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _scaffolded(tmp_path_factory.mktemp("naming") / "fresh")


# What a small shop had before the gate: forms of its own, and two names that are none.
_BEFORE = (
    *(f"data/till_{month:02}.tab" for month in range(7, 12)),
    "data/shops.tab",
    *(f"shops/{shop}/Shop.toml" for shop in ("aldona", "beata")),
    *(f"docs/{page}.md" for page in ("delivery", "returns", "prices")),
    "docs/OldPrices.md",
    "docs/OldHours.md",
    "till.py",
)


@pytest.fixture(scope="module")
def adopted_scaffold(tmp_path_factory: pytest.TempPathFactory) -> Path:
    target = tmp_path_factory.mktemp("naming") / "adopted"
    _add(target, *_BEFORE)
    return _scaffolded(target)


def _with_words_of_its_own(repo: Path) -> None:
    """The gate then holds *repo* to the standard's lists of words and file endings as well."""
    (repo / "naming-words.tsv").write_text("id\tnote\n", encoding="utf-8")
    (repo / "gates/naming.baseline").write_text("", encoding="utf-8")
    assert _gate(repo, "--seed").returncode == 0


def _private(scaffold_dir: Path, tmp_path: Path) -> Path:
    work = tmp_path / "repo"
    shutil.copytree(scaffold_dir, work, symlinks=True)
    subprocess.run(["git", "init", "-q"], cwd=work, check=True)
    return work


@pytest.fixture
def repo(fresh_scaffold: Path, tmp_path: Path) -> Path:
    """A private git copy of the fresh scaffold, so one test cannot touch another."""
    return _private(fresh_scaffold, tmp_path)


@pytest.fixture
def old_repo(adopted_scaffold: Path, tmp_path: Path) -> Path:
    """The same of a project that was there before the scaffold."""
    return _private(adopted_scaffold, tmp_path)


class TestFreshScaffold:
    def test_ships_the_gate_the_vendored_package_and_the_recipe(self, fresh_scaffold: Path):
        for rel in (
            "gates/baseline-match.sh",
            "gates/naming-check.sh",
            "gates/naming.baseline",
            "vendor/naming/lint-name.sh",
            "vendor/naming/standard-vendor.sh",
            "vendor/naming/MANIFEST.tsv",
            "vendor/naming/registry/registers.tsv",
        ):
            assert (fresh_scaffold / rel).is_file(), rel
        assert os.access(fresh_scaffold / "gates/naming-check.sh", os.X_OK)
        just = (fresh_scaffold / "justfile").read_text(encoding="utf-8")
        assert "\nnaming:\n" in just

    @pytest.mark.skipif(shutil.which("just") is None, reason="just not installed")
    def test_lint_runs_the_gate(self, fresh_scaffold: Path):
        r = subprocess.run(
            ["just", "--dry-run", "lint"],
            cwd=fresh_scaffold,
            capture_output=True,
            text=True,
            check=False,
        )
        assert r.returncode == 0, r.stderr
        assert "just naming" in r.stderr + r.stdout

    def test_passes_on_its_own_tree(self, repo: Path):
        r = _gate(repo)
        assert r.returncode == 0, r.stdout + r.stderr
        assert "0 new, 0 stale" in r.stdout

    @pytest.mark.skipif(shutil.which("just") is None, reason="just not installed")
    def test_just_naming_is_green(self, repo: Path):
        r = subprocess.run(
            ["just", "naming"], cwd=repo, capture_output=True, text=True, check=False, timeout=180
        )
        assert r.returncode == 0, r.stdout + r.stderr


class TestRatchet:
    def test_planted_bad_name_is_red_then_green_when_removed(self, repo: Path):
        planted = repo / _PLANTED
        planted.write_text("x\n", encoding="utf-8")
        red = _gate(repo)
        assert red.returncode == 1, red.stdout + red.stderr
        assert "NEW" in red.stdout
        assert _PLANTED in red.stdout
        planted.unlink()
        green = _gate(repo)
        assert green.returncode == 0, green.stdout + green.stderr

    def test_a_file_named_with_an_alias_is_red(self, repo: Path):
        # yard#1202: the filter meant for name.alias-expired (the registry's own) dropped these too
        planted = repo / "docs" / "colour-note.md"
        planted.parent.mkdir(exist_ok=True)
        planted.write_text("x\n", encoding="utf-8")
        red = _gate(repo)
        assert red.returncode == 1, red.stdout + red.stderr
        assert "name.alias\tdocs/colour-note.md" in red.stdout, red.stdout

    def test_an_ordinary_test_file_is_no_finding(self, repo: Path):
        # The families of `test-path` are the standard's own; a project's first test is not in one.
        first = repo / "tests" / "test_app.py"
        first.parent.mkdir(exist_ok=True)
        first.write_text("def test_app():\n    assert True\n", encoding="utf-8")
        plain = _gate(repo)
        assert plain.returncode == 0, plain.stdout + plain.stderr
        kept = _gate(repo, NAMING_TEST_PATH="1")
        assert kept.returncode == 1
        assert "name.test-path\ttests/test_app.py" in kept.stdout

    def test_a_baselined_test_path_row_is_not_stale(self, repo: Path):
        base = repo / "gates/naming.baseline"
        row = "name.test-path\ttests/test_app.py\n"
        base.write_text(base.read_text(encoding="utf-8") + row, encoding="utf-8")
        assert _gate(repo).returncode == 0

    def test_fixing_a_baselined_finding_is_red_until_its_row_is_deleted(self, repo: Path):
        rows = _rows(repo)
        victim = ".github/pull_request_template.md"
        mine = [r for r in rows if r.endswith(f"\t{victim}")]
        assert mine, f"the scaffold baselines {victim}"
        (repo / victim).unlink()
        stale = _gate(repo)
        assert stale.returncode == 1, stale.stdout + stale.stderr
        assert "STALE" in stale.stdout and victim in stale.stdout
        base = repo / "gates/naming.baseline"
        base.write_text(
            "".join(f"{ln}\n" for ln in base.read_text().splitlines() if ln not in mine),
            encoding="utf-8",
        )
        assert _gate(repo).returncode == 0

    def test_upgrade_carry_drops_a_stale_row_outside_any_rename_but_adds_no_new(self, repo: Path):
        # A newer vendored judge resolves findings at paths no upgrade renamed: their rows go
        # STALE, and an upgrade that kept them would leave the repo's own gate red.
        from project_init import naming_gate

        base = repo / "gates/naming.baseline"
        gone = "name.case\tno/such/Path.md"
        base.write_text(base.read_text(encoding="utf-8") + f"{gone}\n", encoding="utf-8")
        (repo / _PLANTED).write_text("x\n", encoding="utf-8")
        assert _gate(repo).returncode == 1
        ok, msg = naming_gate.carry_renames(repo, [])
        assert ok, msg
        assert gone not in base.read_text(encoding="utf-8")
        still = _gate(repo)
        assert still.returncode == 1 and _PLANTED in still.stdout, "a NEW finding stays red"
        ok, msg = naming_gate.carry_renames(repo, [_PLANTED])
        assert ok, msg
        assert f"name.case\t{_PLANTED}" in _rows(repo), "a row has no reason in it"
        assert _gate(repo).returncode == 0

    def test_a_missing_baseline_is_red_not_a_pass(self, repo: Path):
        (repo / "gates/naming.baseline").unlink()
        r = _gate(repo)
        assert r.returncode == 1
        assert "no baseline" in r.stderr

    def test_seed_refuses_to_overwrite_a_baseline_with_rows(self, repo: Path):
        before = (repo / "gates/naming.baseline").read_bytes()
        r = _gate(repo, "--seed")
        assert r.returncode == 2
        assert (repo / "gates/naming.baseline").read_bytes() == before

    def test_exemption_row_silences_a_name_the_repo_owns(self, repo: Path):
        (repo / _PLANTED).write_text("x\n", encoding="utf-8")
        assert _gate(repo).returncode == 1
        # Same columns as the vendored registry/exemptions.tsv.
        shipped = (repo / "naming-exemptions.tsv").read_text(encoding="utf-8")
        (repo / "naming-exemptions.tsv").write_text(
            shipped + "# repo-owned exemptions\n"
            f"repo-0001\tname.case\t{_PLANTED}\tworld-name\tnever\ta name a client's tool requires\n"
            f"repo-0002\tname.separator\t{_PLANTED}\tworld-name\tnever\tthe same name\n",
            encoding="utf-8",
        )
        r = _gate(repo)
        assert r.returncode == 0, r.stdout + r.stderr

    def test_an_exemptions_file_with_no_rows_still_reaches_the_verdict(self, repo: Path):
        # grep -v over a header-only file matches nothing and exits 1; under `set -e` that must not end the gate.
        # a header-only file beside the shipped rows is not the case: replace it, keep the baseline honest
        nb = repo / "gates/naming.baseline"
        with nb.open("a", encoding="utf-8") as fh:
            fh.write(
                "name.extension\tgates/toolchain.baseline\nname.extension\tgates/doc.baseline\n"
            )
        (repo / "naming-exemptions.tsv").write_text(
            "# repo-owned exemptions\nid\trule\tsubject\tkind\tremove_by\treason\n",
            encoding="utf-8",
        )
        r = _gate(repo)
        assert r.returncode == 0, r.stdout + r.stderr
        assert "naming-check:" in r.stdout + r.stderr

    def test_the_box_private_term_overlay_is_not_read(self, repo: Path, tmp_path: Path):
        # CI has no private overlay; a word it registers on the box must not hide a NEW name there.
        (repo / "naming-words.tsv").write_text("id\tnote\n", encoding="utf-8")
        private = tmp_path / "private"
        private.mkdir()
        cols = (
            "id\tclass\tpref\tbroader\tvsm\tstability\tsuccessor\tsrc\talt\tdepends_on\tdefinition"
        )
        row = "zzqterm\tclient\tzzqterm\t-\t-\tstable\t-\t-\t-\t-\ta fixture client"
        (private / "terms.tsv").write_text(f"# fixture overlay\n{cols}\n{row}\n", encoding="utf-8")
        planted = repo / "zzqterm-notes.md"
        planted.write_text("x\n", encoding="utf-8")
        r = _gate(repo, HARBOR_SCOPE_PRIVATE=str(private))
        assert r.returncode == 1, r.stdout + r.stderr
        assert "zzqterm-notes.md" in r.stdout


class TestWhatIsNoFinding:
    def test_an_ordinary_word_or_ending_is_one_only_where_the_repo_registers_words(
        self, repo: Path
    ):
        # The standard's lists are its own: `packlists.py` and a Rust file are names like any other here.
        _add(repo, "src/packlists.py", "src/parser.rs")
        plain = _gate(repo)
        assert plain.returncode == 0, plain.stdout + plain.stderr
        (repo / "naming-words.tsv").write_text("id\tnote\n", encoding="utf-8")
        red = _gate(repo).stdout
        assert "name.word-unregistered\tsrc/packlists.py" in red
        assert "name.extension\tsrc/parser.rs" in red
        assert "a row in naming-words.tsv" in red
        (repo / "naming-words.tsv").write_text("id\tnote\npacklists\tours\n", encoding="utf-8")
        assert "packlists" not in _gate(repo).stdout

    def test_a_name_that_begins_with_a_number_is_one_only_there_too(self, repo: Path):
        # A month, a page of the web server, a tool's counter: not names that a project chooses.
        _add(repo, "letters/2026-10/ona.txt", "report-2026-10.md", "404.html")
        _add(
            repo,
            "migrations/0001_initial.py",
            "backup/2026-11-20.tar.gz",
            "days/2026-11-21/till.txt",
        )
        plain = _gate(repo)
        assert plain.returncode == 0, plain.stdout + plain.stderr
        (repo / "naming-words.tsv").write_text("id\tnote\n", encoding="utf-8")
        red = _gate(repo).stdout
        for rel in ("letters/2026-10", "404.html", "migrations/0001_initial.py"):
            assert f"name.word\t{rel}" in red, rel
        for rel in ("backup/2026-11-20.tar.gz", "days/2026-11-21"):
            assert f"name.date\t{rel}" in red, rel

    @pytest.mark.parametrize(
        ("rel", "named"),
        [
            ("notes--2026-10.md", "notes--2026-10.md"),
            ("2026-10-.md", "2026-10-.md"),
            ("-404.html", "-404.html"),
            (".-404.html", ".-404.html"),
            ("a--b/2026-10.md", "a--b"),
            ("till-2026-11-20.md", "till-2026-11-20.md"),
            ("Utils2.py", "Utils2.py"),
            ("2026-10/newFile_FINAL.py", "2026-10/newFile_FINAL.py"),
        ],
    )
    def test_what_is_wrong_with_a_name_beside_its_number_stays_red(
        self, repo: Path, rel: str, named: str
    ):
        _add(repo, rel)
        red = _gate(repo)
        assert red.returncode == 1, red.stdout + red.stderr
        assert f"\t{named}\t" in red.stdout, red.stdout

    def test_a_form_of_empty_words_holds_and_one_of_numbers_is_done(self, repo: Path):
        # Both have the rule name.word: a baseline seeded while numbers were findings, and what is seeded today.
        _add(repo, "data/2026-10.tab", "data/2026-11.tab", "old/a--b.txt", "old/c--d.txt")
        with (repo / "gates/naming.baseline").open("a", encoding="utf-8") as fh:
            fh.write("name.word\tdata/*.tab\nname.word\t404.html\nname.word\told/*.txt\n")
        once = _gate(repo)
        assert "0 new, 1 stale" in once.stdout, once.stdout
        assert "name.word\tdata/*.tab" in once.stdout.partition("STALE")[2]
        _add(repo, "new/e--f.txt")
        assert "1 new, 1 stale" in _gate(repo).stdout

    def test_a_render_that_waits_to_be_merged(self, repo: Path):
        # An upgrade lays `README.md.new` beside README.md; merging it must not leave a stale row.
        _add(repo, "README.md.new", "README.md.new.1")
        with (repo / "gates/naming.baseline").open("a", encoding="utf-8") as fh:
            fh.write("name.case\tREADME.md.new\n")
        waits = _gate(repo)
        assert waits.returncode == 0, waits.stdout + waits.stderr
        (repo / "README.md.new").unlink()
        (repo / "README.md.new.1").unlink()
        assert _gate(repo).returncode == 0
        _add(repo, "Notes.md.new")
        assert "Notes.md.new" in _gate(repo).stdout, "with no file beside it it is a name"


class TestFormsOfAProjectFromBefore:
    def test_the_baseline_holds_its_forms_and_the_names_that_are_none(self, old_repo: Path):
        rows = set(_rows(old_repo))
        assert {
            "name.separator\tdata/*.tab",
            "name.case\tshops/*/Shop.toml",
            "name.case\tdocs/OldPrices.md",
            "name.case\tdocs/OldHours.md",
        } <= rows
        assert not [r for r in rows if "till_" in r]
        green = _gate(old_repo)
        assert green.returncode == 0, green.stdout + green.stderr

    def test_the_next_one_of_a_form_passes_and_a_new_form_is_red_with_its_reason(
        self, old_repo: Path
    ):
        _add(old_repo, "data/till_12.tab", "shops/gintele/Shop.toml", "docs/telephone.md")
        passes = _gate(old_repo)
        assert passes.returncode == 0, passes.stdout + passes.stderr
        bad = ("docs/NewPrices.md", "data/New.tab", "shops/gintele/Hours.toml", "Utils2.py")
        for name in bad:
            _add(old_repo, name)
            red = _gate(old_repo)
            assert red.returncode == 1, name
            assert f"  name.case\t{name}\tuppercase in" in red.stdout, red.stdout
            (old_repo / name).unlink()

    def test_a_form_is_stale_when_the_last_file_of_it_is_gone(self, old_repo: Path):
        months = sorted((old_repo / "data").glob("till_*.tab"))
        for month in months[:-1]:
            month.unlink()
        assert _gate(old_repo).returncode == 0
        months[-1].unlink()
        stale = _gate(old_repo)
        assert stale.returncode == 1
        assert "  name.separator\tdata/*.tab" in stale.stdout.partition("STALE")[2]

    def test_a_row_follows_its_file_to_another_folder_once(self, old_repo: Path):
        (old_repo / "archive").mkdir()
        (old_repo / "docs/OldPrices.md").rename(old_repo / "archive/OldPrices.md")
        moved = _gate(old_repo)
        assert moved.returncode == 0, moved.stdout + moved.stderr
        _add(old_repo, "shops/OldPrices.md")
        second = _gate(old_repo)
        assert second.returncode == 1, "one row covers one file"
        assert "1 new, 0 stale" in second.stdout
        (old_repo / "shops/OldPrices.md").unlink()
        (old_repo / "archive/OldPrices.md").unlink()
        assert "0 new, 1 stale" in _gate(old_repo).stdout

    def test_what_the_scaffold_laid_makes_no_form(self, repo: Path):
        # `.agents/CAPABILITIES.md` and its copy in `.claude/` are two files of one form, both the scaffold's.
        rows = _rows(repo)
        assert "name.case\t.agents/CAPABILITIES.md" in rows
        assert not [r for r in rows if "*" in r]

    def test_without_the_matcher_nothing_is_judged(self, old_repo: Path):
        (old_repo / "gates/baseline-match.sh").unlink()
        r = _gate(old_repo)
        assert r.returncode == 3, r.stdout + r.stderr
        assert "gates/baseline-match.sh is missing" in r.stderr

    @pytest.mark.parametrize("broken", ["", "exit 7\n"], ids=["empty", "stops"])
    def test_a_matcher_with_no_answer_has_not_found_nothing(self, old_repo: Path, broken: str):
        _add(old_repo, "Utils2.py")
        (old_repo / "gates/baseline-match.sh").write_text(broken, encoding="utf-8")
        r = _gate(old_repo)
        assert r.returncode == 3, r.stdout + r.stderr
        assert "gates/baseline-match.sh gave no answer" in r.stderr

    def test_a_seed_that_fails_leaves_the_baseline_alone(self, old_repo: Path):
        baseline = old_repo / "gates/naming.baseline"
        baseline.write_text("", encoding="utf-8")
        r = _gate(old_repo, "--seed", "no-such-list")
        assert r.returncode == 3, r.stdout + r.stderr
        assert not baseline.read_text(encoding="utf-8")


class TestAnotherRoot:
    """NAMING_ROOT judges another tree with its own exemptions and baseline, the judge staying put."""

    def _other(self, tmp_path: Path) -> tuple[Path, Path]:
        other = tmp_path / "other"
        other.mkdir()
        (other / "notes.md").write_text("x\n", encoding="utf-8")
        subprocess.run(["git", "init", "-q"], cwd=other, check=True)
        baseline = tmp_path / "other.baseline"
        baseline.write_text("", encoding="utf-8")
        return other, baseline

    def test_judges_that_root_red_then_green(self, repo: Path, tmp_path: Path):
        other, baseline = self._other(tmp_path)
        env = {"NAMING_ROOT": str(other), "NAMING_BASELINE": str(baseline)}
        green = _gate(repo, **env)
        assert green.returncode == 0, green.stdout + green.stderr
        assert "0 finding(s) now" in green.stdout, "the gate's own tree is not what was judged"
        (other / _PLANTED).write_text("x\n", encoding="utf-8")
        red = _gate(repo, **env)
        assert red.returncode == 1, red.stdout + red.stderr
        assert _PLANTED in red.stdout
        (other / _PLANTED).unlink()
        assert _gate(repo, **env).returncode == 0

    def test_reads_that_roots_exemptions(self, repo: Path, tmp_path: Path):
        other, baseline = self._other(tmp_path)
        (other / _PLANTED).write_text("x\n", encoding="utf-8")
        (other / "naming-exemptions.tsv").write_text(
            f"o-0001\tname.case\t{_PLANTED}\tworld-name\tnever\tthe other root owns it\n"
            f"o-0002\tname.separator\t{_PLANTED}\tworld-name\tnever\tthe same name\n",
            encoding="utf-8",
        )
        r = _gate(repo, NAMING_ROOT=str(other), NAMING_BASELINE=str(baseline))
        assert r.returncode == 0, r.stdout + r.stderr

    def test_a_root_that_is_not_a_directory_is_a_usage_error(self, repo: Path, tmp_path: Path):
        r = _gate(repo, NAMING_ROOT=str(tmp_path / "absent"))
        assert r.returncode == 2, r.stdout + r.stderr
        assert "NAMING_ROOT" in r.stderr


class TestUnchecked:
    def test_no_vendored_package_and_no_source_checkout_is_unchecked_exit_3(
        self, repo: Path, tmp_path: Path
    ):
        shutil.rmtree(repo / "vendor")
        r = _gate(repo, NAMING_SOURCE=str(tmp_path / "no-source"))
        assert r.returncode == 3, r.stdout + r.stderr
        assert "UNCHECKED" in r.stderr

    def test_a_scaffold_that_is_not_a_repository_yet_is_judged_not_skipped(
        self, fresh_scaffold: Path, tmp_path: Path
    ):
        work = tmp_path / "nogit"
        shutil.copytree(fresh_scaffold, work, symlinks=True)
        assert not (work / ".git").exists()
        env = {"GIT_CEILING_DIRECTORIES": str(tmp_path)}
        green = _gate(work, **env)
        assert green.returncode == 0, green.stdout + green.stderr
        (work / _PLANTED).write_text("x\n", encoding="utf-8")
        red = _gate(work, **env)
        assert red.returncode == 1, red.stdout + red.stderr
        assert _PLANTED in red.stdout

    def test_an_edited_vendored_file_is_red(self, repo: Path):
        lint = repo / "vendor/naming/registry/terms.tsv"
        lint.write_text(lint.read_text(encoding="utf-8") + "# tampered\n", encoding="utf-8")
        r = _gate(repo)
        assert r.returncode == 1, r.stdout + r.stderr
        assert "MANIFEST" in r.stderr


class TestUpgradeAddsTheGate:
    def _predates_gate(self, tmp_path: Path) -> Path:
        """A repo scaffolded before the gate existed, with a finding of its own."""
        target = tmp_path / "old"
        v = make_variables()
        created = scaffold(target, memory_preset("obsidian-only"), v, strict=True)
        gate_files = {
            p
            for p in created
            if p.parts[0] in ("gates", "vendor") or p.as_posix() == "naming-exemptions.tsv"
        }
        assert gate_files, "the template ships no gate files"
        write_scaffold_record(
            target, "obsidian-only", v, [c for c in created if c not in gate_files]
        )
        shutil.rmtree(target / "gates")
        shutil.rmtree(target / "vendor")
        (target / ".python-version").write_text("3.11\n")  # park the #847 proposal
        (target / "Legacy_Notes.md").write_text("x\n", encoding="utf-8")
        subprocess.run(["git", "init", "-q"], cwd=target, check=True)
        return target

    def test_upgrade_adds_the_gate_with_a_seeded_baseline_and_is_green(self, tmp_path: Path):
        target = self._predates_gate(tmp_path)
        assert run_upgrade(target, apply=True, accept_new=["naming-gate"]) == 0
        assert (target / "gates/naming-check.sh").is_file()
        assert (target / "vendor/naming/MANIFEST.tsv").is_file()
        assert any(r.endswith("\tLegacy_Notes.md") for r in _rows(target)), (
            "the repo's own finding is baselined"
        )
        r = _gate(target)
        assert r.returncode == 0, r.stdout + r.stderr
        # And it is a real gate there too: a new bad name goes red.
        (target / _PLANTED).write_text("x\n", encoding="utf-8")
        assert _gate(target).returncode == 1

    def test_a_declined_group_adds_nothing_and_a_second_upgrade_keeps_the_baseline(
        self, tmp_path: Path
    ):
        target = self._predates_gate(tmp_path)
        assert run_upgrade(target, apply=True, decline_new=["naming-gate"]) == 0
        assert not (target / "gates").exists()
        assert run_upgrade(target, apply=True, accept_new=["naming-gate"]) == 0
        seeded = (target / "gates/naming.baseline").read_bytes()
        assert run_upgrade(target, apply=True) == 0
        assert (target / "gates/naming.baseline").read_bytes() == seeded


def test_repo_overlay_registers_forget(tmp_path: Path) -> None:
    """PI-1137: `forget` (the --forget-manifest verb) is a registered word of this repo.

    Judges a scratch root holding only a ``forget-x.sh`` file and this repo's own
    naming-words.tsv with the vendored lint, as the real gate does for a root overlay.
    """
    repo = Path(__file__).resolve().parents[3]
    lint = repo / "templates/base/vendor/naming/lint-name.sh"

    def warnings(root: Path) -> str:
        subprocess.run(["git", "init", "-q", str(root)], check=True)
        (root / "forget-x.sh").write_text("")
        subprocess.run(["git", "-C", str(root), "add", "."], check=True)
        done = subprocess.run(
            ["sh", str(lint), "--root", str(root)], capture_output=True, text=True, check=False
        )
        return done.stdout + done.stderr

    bare = tmp_path / "bare"
    bare.mkdir()
    assert "`forget` is in no registry" in warnings(bare)  # the probe can fail

    overlaid = tmp_path / "overlaid"
    overlaid.mkdir()
    shutil.copy(repo / "naming-words.tsv", overlaid / "naming-words.tsv")
    assert "`forget` is in no registry" not in warnings(overlaid)


class TestSiblingBaselinesExactPaths:
    """yard#1154 review Y1: only the root gates/ baselines are exempt, not a nested look-alike."""

    def test_a_nested_gates_doc_baseline_is_still_judged(self, repo: Path):
        _with_words_of_its_own(repo)
        nested = repo / "services/api/gates"
        nested.mkdir(parents=True)
        (nested / "doc.baseline").write_text("x\n", encoding="utf-8")
        red = _gate(repo)
        assert red.returncode == 1, red.stdout + red.stderr
        assert "services/api/gates/doc.baseline" in red.stdout


class TestSiblingBaselines:
    """yard#1154: the toolchain and doc baselines are exempt by a registered row, not a filter."""

    def test_their_baselines_are_exempt_by_the_repo_exemptions_file(self, repo: Path):
        # the fixture's seeded naming.baseline may already list them: drop those rows so only
        # the exemption rows can keep the gate green
        _with_words_of_its_own(repo)
        nb = repo / "gates/naming.baseline"
        kept = [
            ln
            for ln in nb.read_text(encoding="utf-8").splitlines()
            if "gates/toolchain.baseline" not in ln and "gates/doc.baseline" not in ln
        ]
        nb.write_text("\n".join(kept) + "\n", encoding="utf-8")
        r = _gate(repo)
        assert r.returncode == 0, r.stdout + r.stderr
        (repo / "naming-exemptions.tsv").unlink()
        red = _gate(repo)
        assert red.returncode == 1 and "gates/doc.baseline" in red.stdout
        (repo / "naming-exemptions.tsv").write_text("id\trule\tsubject\tkind\tremove_by\treason\n")
        (repo / "gates/other.baseline").write_text("# seed\n", encoding="utf-8")
        assert _gate(repo).returncode == 1  # an unregistered name is still judged
