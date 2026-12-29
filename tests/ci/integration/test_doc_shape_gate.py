"""harbor#1434, #1435: every scaffold carries the docs front matter shape, the generated-by header and their lint.

The judges are ``vendor/naming/doc-shape.sh`` and ``vendor/naming/doc-fresh-verify.sh`` (vendored from the standard),
run through ``gates/doc-check.sh``. These tests run the real scripts on a real scaffold:

* a scaffold made with an owner passes the lint strict, and its freshness verify is green;
* red check: a doc without front matter, a kind that disagrees with its folder, and a doc with no owner are each
  red under ``--strict`` and green once fixed; a generated file with the header and no ``fresh-checks.tsv`` row,
  and a row whose file lacks the header, are red;
* the shipped ``just docs-check`` recipe is wired into ``lint``.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from project_init.__main__ import main

_GATE = ["sh", "gates/doc-check.sh"]


def _gate(target: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [*_GATE, *args], cwd=target, capture_output=True, text=True, check=False, timeout=180
    )


@pytest.fixture(scope="module")
def fresh_scaffold(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A scaffold made by the real CLI path, with an owner so its docs carry one."""
    target = tmp_path_factory.mktemp("docshape") / "fresh"
    rc = main(
        [
            str(target),
            "--non-interactive",
            "--preset",
            "obsidian-only",
            "--name",
            "doc-shape-test",
            "--description",
            "doc shape",
            "--language",
            "python",
            "--owner",
            "@fixture-owner",
        ]
    )
    assert rc == 0
    return target


@pytest.fixture
def repo(fresh_scaffold: Path, tmp_path: Path) -> Path:
    """A private copy of the fresh scaffold, so one test cannot touch another."""
    work = tmp_path / "repo"
    shutil.copytree(fresh_scaffold, work, symlinks=True)
    return work


class TestFreshScaffold:
    def test_ships_the_gate_the_judges_and_the_table(self, fresh_scaffold: Path):
        for rel in (
            "gates/doc-check.sh",
            "vendor/naming/doc-shape.sh",
            "vendor/naming/doc-fresh-verify.sh",
            "contracts/fresh-checks.tsv",
            "docs/how-to/index.md",
        ):
            assert (fresh_scaffold / rel).is_file(), rel
        just = (fresh_scaffold / "justfile").read_text(encoding="utf-8")
        assert "\ndocs-check:\n" in just
        assert "    just docs-check\n" in just

    def test_the_index_pages_carry_the_shape(self, fresh_scaffold: Path):
        text = (fresh_scaffold / "docs/how-to/index.md").read_text(encoding="utf-8")
        assert text.startswith("---\nkind: how-to\nowner: @fixture-owner\nstatus: current\n---\n")

    def test_passes_strict_on_its_own_tree(self, repo: Path):
        r = _gate(repo, "--strict")
        assert r.returncode == 0, r.stdout + r.stderr

    def test_the_freshness_verify_is_green(self, repo: Path):
        r = subprocess.run(
            ["sh", "vendor/naming/doc-fresh-verify.sh"],
            cwd=repo,
            capture_output=True,
            text=True,
            check=False,
            timeout=180,
        )
        assert r.returncode == 0, r.stdout + r.stderr
        assert "vendor/naming/MANIFEST.tsv is current" in r.stdout + r.stderr


class TestRed:
    def test_a_doc_without_front_matter_is_red_then_green(self, repo: Path):
        doc = repo / "docs/how-to/bare.md"
        doc.write_text("# Bare\n", encoding="utf-8")
        red = _gate(repo, "--strict")
        assert red.returncode == 1, red.stdout + red.stderr
        assert "docs/how-to/bare.md" in red.stdout + red.stderr
        doc.write_text(
            "---\nkind: how-to\nowner: @fixture-owner\nstatus: draft\n---\n\n# Bare\n",
            encoding="utf-8",
        )
        assert _gate(repo, "--strict").returncode == 0

    def test_a_kind_that_disagrees_with_its_folder_is_red(self, repo: Path):
        (repo / "docs/how-to/wrong.md").write_text(
            "---\nkind: explanation\nowner: @fixture-owner\nstatus: draft\n---\n", encoding="utf-8"
        )
        red = _gate(repo, "--strict")
        assert red.returncode == 1, red.stdout + red.stderr
        assert "doc.kind-folder" in red.stdout + red.stderr

    def test_a_doc_with_no_owner_is_red(self, repo: Path):
        (repo / "docs/how-to/orphan.md").write_text(
            "---\nkind: how-to\nstatus: draft\n---\n", encoding="utf-8"
        )
        red = _gate(repo, "--strict")
        assert red.returncode == 1, red.stdout + red.stderr
        assert "no owner" in red.stdout + red.stderr

    def test_a_finding_is_red_without_strict_until_baselined(self, repo: Path):
        (repo / "docs/how-to/bare.md").write_text("# Bare\n", encoding="utf-8")
        r = _gate(repo)
        assert r.returncode == 1, r.stdout + r.stderr
        assert "docs/how-to/bare.md" in r.stdout + r.stderr

    def test_a_header_with_no_row_is_red(self, repo: Path):
        (repo / "out.txt").write_text("# generated-by: sh make-out.sh\nx\n", encoding="utf-8")
        red = _gate(repo, "--strict")
        assert red.returncode == 1, red.stdout + red.stderr
        assert "doc.fresh-registered" in red.stdout + red.stderr

    def test_a_row_whose_file_lacks_the_header_is_red(self, repo: Path):
        table = repo / "contracts/fresh-checks.tsv"
        table.write_text(
            table.read_text(encoding="utf-8") + "out.txt\ttrue\tsh make-out.sh\t\n",
            encoding="utf-8",
        )
        (repo / "out.txt").write_text("x\n", encoding="utf-8")
        red = _gate(repo, "--strict")
        assert red.returncode == 1, red.stdout + red.stderr
        assert "no generated-by header" in red.stdout + red.stderr


class TestCodeMapFreshness:
    """The code map is a generated file: it carries the header, has a row, and a hand edit turns the verify red."""

    _MAP = ".agents/docs/code-map.md"

    def _verify(self, repo: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["sh", "vendor/naming/doc-fresh-verify.sh", "--root", "."],
            cwd=repo,
            capture_output=True,
            text=True,
            check=False,
            timeout=180,
        )

    def _generate(self, repo: Path) -> None:
        r = subprocess.run(
            ["python3", ".agents/scripts/generate-code-map.py"],
            cwd=repo,
            capture_output=True,
            text=True,
            check=False,
            timeout=180,
        )
        assert r.returncode == 0, r.stdout + r.stderr

    def test_a_generated_map_is_green_and_a_hand_edit_is_red_then_green(self, repo: Path):
        self._generate(repo)
        head = (repo / self._MAP).read_text(encoding="utf-8")
        assert "<!-- generated-by: just code-map -->" in head
        assert _gate(repo, "--strict").returncode == 0
        green = self._verify(repo)
        assert green.returncode == 0, green.stdout + green.stderr
        assert f"{self._MAP} is current" in green.stdout + green.stderr
        (repo / self._MAP).write_text(head + "hand edit\n", encoding="utf-8")
        red = self._verify(repo)
        assert red.returncode == 1, red.stdout + red.stderr
        assert f"{self._MAP} is STALE" in red.stdout + red.stderr
        self._generate(repo)
        assert self._verify(repo).returncode == 0

    def test_no_map_yet_is_skipped_not_red(self, repo: Path):
        assert not (repo / self._MAP).exists()
        r = self._verify(repo)
        assert r.returncode == 0, r.stdout + r.stderr


class TestDecisionRecords:
    """harbor#1429: a scaffold starts its decision series, `docs/decisions/0001-*.md`, under the box-wide record shape."""

    _SHAPE = ("kind", "owner", "status", "alias", "date", "supersedes", "superseded_by")

    def _front_matter(self, path: Path) -> dict[str, str]:
        head = path.read_text(encoding="utf-8").split("---\n")[1]
        return dict(line.split(": ", 1) for line in head.splitlines() if ": " in line)

    def test_a_scaffold_has_its_first_record_under_the_shape(self, fresh_scaffold: Path):
        records = sorted((fresh_scaffold / "docs/decisions").glob("[0-9][0-9][0-9][0-9]-*.md"))
        assert [r.name for r in records] == ["0001-record-decisions.md"]
        fields = self._front_matter(records[0])
        assert tuple(fields) == self._SHAPE
        assert fields["kind"] == "decision-record" and fields["alias"] == "D-1"
        assert fields["supersedes"] == "-" and fields["superseded_by"] == "-"
        assert len(fields["date"]) == 10 and fields["date"][4] == "-"

    def test_the_record_passes_the_scaffolds_own_doc_gate(self, repo: Path):
        assert (repo / "docs/decisions/0001-record-decisions.md").is_file()
        assert _gate(repo, "--strict").returncode == 0


class TestRatchet:
    """yard#1154: the default mode is a ratchet over gates/doc.baseline; --strict stays absolute."""

    def test_a_new_finding_is_red_then_green_and_a_baselined_one_passes(self, repo: Path):
        assert _gate(repo).returncode == 0
        doc = repo / "docs/how-to/bare.md"
        doc.write_text("# Bare\n", encoding="utf-8")
        red = _gate(repo)
        assert red.returncode == 1, red.stdout + red.stderr
        assert "NEW" in red.stdout and "docs/how-to/bare.md" in red.stdout
        assert _gate(repo, "--seed").returncode == 0
        assert _gate(repo).returncode == 0, "a baselined finding no longer fails"
        assert _gate(repo, "--strict").returncode == 1, "--strict ignores the baseline"
        doc.unlink()
        stale = _gate(repo)
        assert stale.returncode == 1 and "STALE" in stale.stdout

    def test_a_finding_is_printed_with_what_is_missing(self, repo: Path):
        page = (repo / "docs/how-to/index.md").read_text(encoding="utf-8")
        head = "".join(ln for ln in page.splitlines(True) if not ln.startswith("owner:"))
        (repo / "docs/how-to/pack.md").write_text(head, encoding="utf-8")
        red = _gate(repo)
        assert red.returncode == 1
        row = "  doc.frontmatter-fields\tdocs/how-to/pack.md\tfront matter has no owner"
        assert row in red.stdout, red.stdout

    def test_a_page_like_those_the_project_had_passes(self, tmp_path: Path):
        # harbor#1961: 24 pages lie in docs/, and the 25th was refused for lying there.
        target = tmp_path / "old"
        (target / "docs").mkdir(parents=True)
        for name in ("delivery", "returns", "prices"):
            (target / f"docs/{name}.md").write_text(f"# {name}\n", encoding="utf-8")
        argv = [str(target), "--non-interactive", "--preset", "core", "--language", "python"]
        assert main([*argv, "--name", "old-shop", "--description", "a shop"]) == 0
        baseline = (target / "gates/doc.baseline").read_text(encoding="utf-8")
        assert "doc.kind-folder\tdocs/*.md\n" in baseline
        (target / "docs/telephone.md").write_text("# Telephone\n", encoding="utf-8")
        passes = _gate(target)
        assert passes.returncode == 0, passes.stdout + passes.stderr
        (target / "docs/how-to/pack.md").write_text("# Pack\n", encoding="utf-8")
        assert "docs/how-to/pack.md" in _gate(target).stdout

    def test_a_row_of_a_page_that_was_mended_covers_no_other(self, repo: Path):
        # Its file is still there, so no page has moved: the other `pack.md` is a new finding.
        page = (repo / "docs/how-to/index.md").read_text(encoding="utf-8")
        (repo / "docs/how-to/pack.md").write_text("# Pack\n", encoding="utf-8")
        assert _gate(repo, "--seed").returncode == 0
        (repo / "docs/how-to/pack.md").write_text(page, encoding="utf-8")
        (repo / "docs/reference/pack.md").write_text("# Pack\n", encoding="utf-8")
        both = _gate(repo)
        assert both.returncode == 1, both.stdout + both.stderr
        assert "docs/reference/pack.md" in both.stdout.partition("STALE")[0]
        assert "docs/how-to/pack.md" in both.stdout.partition("STALE")[2]

    def test_a_missing_baseline_is_red(self, repo: Path):
        (repo / "gates/doc.baseline").unlink()
        r = _gate(repo)
        assert r.returncode == 1 and "no baseline" in r.stderr


class TestUntrackedTree:
    """PI-1183: the judge reads headers with `git grep`, so the gate must see what is not added yet."""

    def test_a_scaffold_into_a_repository_stays_green_after_git_add(self, tmp_path: Path):
        target = tmp_path / "repo"
        target.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=target, check=True)
        argv = [str(target), "--non-interactive", "--preset", "core", "--language", "python"]
        assert main([*argv, "--name", "pre-init", "--description", "pre init"]) == 0
        before = _gate(target)
        assert before.returncode == 0, before.stdout + before.stderr
        subprocess.run(["git", "add", "-A"], cwd=target, check=True)
        after = _gate(target)
        assert after.returncode == 0, after.stdout + after.stderr

    def test_git_init_after_the_scaffold_is_green_before_git_add(self, repo: Path):
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
        subprocess.run(["git", "add", "README.md"], cwd=repo, check=True)
        index = repo / ".git" / "index"
        before = index.read_bytes()
        result = _gate(repo)
        assert result.returncode == 0, result.stdout + result.stderr
        assert index.read_bytes() == before, "the gate wrote to the real index"

    def test_a_project_an_enclosing_repository_ignores_is_still_judged(
        self, repo: Path, tmp_path: Path
    ):
        subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
        (tmp_path / ".gitignore").write_text(f"{repo.name}/\n")
        result = _gate(repo)
        assert result.returncode == 0, result.stdout + result.stderr

    def test_a_matcher_with_no_answer_is_unchecked(self, repo: Path):
        (repo / "docs/how-to/no-head.md").write_text("# No front matter\n", encoding="utf-8")
        (repo / "gates/baseline-match.sh").write_text("", encoding="utf-8")
        result = _gate(repo)
        assert result.returncode == 3, result.stdout + result.stderr
        assert "gates/baseline-match.sh gave no answer" in result.stderr

    @pytest.mark.parametrize("args", [(), ("--strict",)], ids=["ratchet", "strict"])
    def test_a_failing_git_add_is_unchecked_and_says_why(
        self, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, args: tuple[str, ...]
    ):
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
        shim = tmp_path / "bin" / "git"
        shim.parent.mkdir()
        shim.write_text(
            "#!/bin/sh\n"
            'case " $* " in *" add "*) echo "fatal: add refused by the test" >&2; exit 128 ;; esac\n'
            f'exec {shutil.which("git")} "$@"\n'
        )
        shim.chmod(0o755)
        monkeypatch.setenv("PATH", f"{shim.parent}{os.pathsep}{os.environ['PATH']}")
        result = _gate(repo, *args)
        assert result.returncode == 3, result.stdout + result.stderr
        assert "fatal: add refused by the test" in result.stderr
        assert "doc-check: UNCHECKED" in result.stderr
