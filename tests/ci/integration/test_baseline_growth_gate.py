"""#1154: the gate-weakening guard. A baseline only shrinks; config-check holds the prose rules.

Both gates are POSIX sh scripts run here on a throwaway git repo, so the test needs no scaffold.
Each red case is asserted red, and its fixed twin green, so the guard cannot pass on silence.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

GATES = Path(__file__).resolve().parents[3] / "templates" / "base" / "gates"


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def _repo(tmp_path: Path) -> Path:
    (tmp_path / "gates").mkdir()
    for name in ("baseline-growth.sh", "config-check.sh"):
        shutil.copy(GATES / name, tmp_path / "gates" / name)
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "config", "user.email", "t@example.invalid")
    _git(tmp_path, "config", "user.name", "t")
    (tmp_path / "gates" / "naming.baseline").write_text("# seed\nrule\tone\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "base")
    _git(tmp_path, "checkout", "-qb", "pr")
    return tmp_path


def _run(repo: Path, script: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "BASELINE_BASE": "main"}
    env.pop("CI", None)
    env.pop("GITHUB_BASE_REF", None)
    return subprocess.run(
        ["sh", f"gates/{script}"], cwd=repo, env=env, capture_output=True, text=True, check=False
    )


def test_growth_is_red_marker_and_shrink_are_green(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = repo / "gates" / "naming.baseline"
    assert _run(repo, "baseline-growth.sh").returncode == 0

    base.write_text("# seed\nrule\tone\nrule\ttwo\n")
    red = _run(repo, "baseline-growth.sh")
    assert red.returncode == 1 and "rule\ttwo" in red.stdout

    base.write_text("# seed\nrule\tone\nrule\ttwo\n# baseline-growth-ok: #1 vendored tree\n")
    assert _run(repo, "baseline-growth.sh").returncode == 0

    base.write_text("# seed\n")
    assert _run(repo, "baseline-growth.sh").returncode == 0


def test_a_new_baseline_file_with_rows_is_growth(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / "gates" / "doc.baseline").write_text("finding\n")
    assert _run(repo, "baseline-growth.sh").returncode == 1


def test_config_check_catches_each_rule(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    assert _run(repo, "config-check.sh").returncode == 0
    cases = {
        "mise.toml": "[tools]\njust = '1'\n[tasks.x]\nrun = 'y'\n",
        "bunfig.toml": "[install]\nminimumReleaseAge = 100\n",
        "tsconfig.json": '{"compilerOptions": {"allowJs": true}}\n',
    }
    for name, text in cases.items():
        (repo / name).write_text(text)
        assert _run(repo, "config-check.sh").returncode == 1, name
        (repo / name).unlink()
    (repo / "tsconfig.json").write_text("{}\n")
    (repo / "app.js").write_text("1\n")
    assert _run(repo, "config-check.sh").returncode == 1
    (repo / "gates" / "js.baseline").write_text("app.js\n")
    assert _run(repo, "config-check.sh").returncode == 0


def test_duplicating_a_row_is_growth(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / "gates" / "naming.baseline").write_text("# seed\nrule\tone\nrule\tone\n")
    red = _run(repo, "baseline-growth.sh")
    assert red.returncode == 1 and "rule\tone" in red.stdout


def test_renaming_a_baseline_out_of_the_glob_is_red(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / "gates" / "naming.baseline").rename(repo / "gates" / "naming.txt")
    (repo / "gates" / "naming.txt").write_text("rule\tone\nrule\ttwo\n")
    assert _run(repo, "baseline-growth.sh").returncode == 1
    sub = repo / "gates" / "sub"
    sub.mkdir()
    (repo / "gates" / "naming.txt").rename(sub / "naming.baseline.txt")
    assert _run(repo, "baseline-growth.sh").returncode == 1


def test_retiring_a_baseline_by_emptying_it_is_green(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / "gates" / "naming.baseline").write_text("# all fixed\n")
    assert _run(repo, "baseline-growth.sh").returncode == 0


def test_ci_with_an_unresolvable_base_is_red_never_a_pass(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _git(repo, "remote", "add", "origin", str(tmp_path / "no-such-remote"))
    env = {**os.environ, "CI": "true"}
    env.pop("BASELINE_BASE", None)
    env.pop("GITHUB_BASE_REF", None)
    run = subprocess.run(
        ["sh", "gates/baseline-growth.sh"],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert run.returncode == 1 and "RED" in run.stdout


def test_local_with_no_base_is_unchecked_not_red(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    env = {**os.environ}
    for key in ("CI", "BASELINE_BASE", "GITHUB_BASE_REF"):
        env.pop(key, None)
    run = subprocess.run(
        ["sh", "gates/baseline-growth.sh"],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert run.returncode == 0 and "UNCHECKED" in run.stdout


def test_config_check_accepts_indented_keys(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / "bunfig.toml").write_text("[install]\n  minimumReleaseAge = 604800\n")
    (repo / "pyproject.toml").write_text('[tool.uv]\n  exclude-newer = "7 days"\n')
    (repo / "renovate.json").write_text('{\n    "minimumReleaseAge": "7 days"\n}\n')
    ok = _run(repo, "config-check.sh")
    assert ok.returncode == 0, ok.stdout
    (repo / "bunfig.toml").write_text("[install]\n  minimumReleaseAge = 60\n")
    assert _run(repo, "config-check.sh").returncode == 1


def test_install_hooks_never_replaces_a_foreign_hook_without_force(tmp_path: Path) -> None:
    scripts = tmp_path / ".agents" / "scripts"
    scripts.mkdir(parents=True)
    src = GATES.parents[1] / "base" / "dot_agents" / "scripts" / "install-hooks.sh"
    shutil.copy(src, scripts / "install-hooks.sh")
    (tmp_path / ".github" / "hooks").mkdir(parents=True)
    (tmp_path / ".github" / "hooks" / "pre-commit").write_text("#!/bin/sh\necho project\n")
    _git(tmp_path, "init", "-q", "-b", "main")
    mine = tmp_path / ".git" / "hooks" / "pre-commit"
    mine.write_text("#!/bin/sh\necho mine\n")

    def run(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["bash", ".agents/scripts/install-hooks.sh", *args],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            check=False,
        )

    out = run()
    assert "pre-commit" in out.stdout and "WARNING" in out.stdout
    assert mine.read_text().endswith("echo mine\n")
    assert not list((tmp_path / ".git" / "hooks").glob("*.backup.*"))
    run("--force")
    assert mine.read_text().endswith("echo project\n")
    assert list((tmp_path / ".git" / "hooks").glob("pre-commit.backup.*"))
    assert "WARNING" not in run().stdout  # now canonical: silent, idempotent


def test_semgrep_is_new_only_on_push_and_codeowners_cover_the_lint_scripts() -> None:
    base = GATES.parent
    ci = (base / "dot_github" / "workflows" / "ci.yml.tmpl").read_text()
    assert "github.event.before" in ci
    owners = (base / "dot_github" / "CODEOWNERS.tmpl").read_text()
    for path in ("/.agents/scripts/", "/.agents/hooks/", "/gates/", "/justfile"):
        assert path in owners


def test_ci_with_no_origin_is_unchecked_not_red(tmp_path: Path) -> None:
    """A fresh scaffold has no remote: day-one `just lint` must be green even with CI set."""
    repo = _repo(tmp_path)
    env = {**os.environ, "CI": "true"}
    env.pop("BASELINE_BASE", None)
    env.pop("GITHUB_BASE_REF", None)
    run = subprocess.run(
        ["sh", "gates/baseline-growth.sh"],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert run.returncode == 0 and "UNCHECKED" in run.stdout


def test_the_gate_never_judges_itself_or_other_scripts(tmp_path: Path) -> None:
    """yard#1154: `gates/*baseline*` matched baseline-growth.sh itself and went red on adoption."""
    repo = _repo(tmp_path)
    (repo / "gates" / "baseline-note.sh").write_text("echo a\necho b\n")
    run = _run(repo, "baseline-growth.sh")
    assert run.returncode == 0 and "baseline-note.sh" not in run.stdout, run.stdout


def _adopting_repo(tmp_path: Path) -> Path:
    """A repo whose base has no gate yet; the change adds the gate and seeds a baseline."""
    (tmp_path / "gates").mkdir()
    (tmp_path / "README").write_text("x\n")
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "config", "user.email", "t@example.invalid")
    _git(tmp_path, "config", "user.name", "t")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "base")
    _git(tmp_path, "checkout", "-qb", "pr")
    shutil.copy(GATES / "baseline-growth.sh", tmp_path / "gates" / "baseline-growth.sh")
    (tmp_path / "gates" / "doc.baseline").write_text("finding\n")
    return tmp_path


def test_first_adoption_seeds_a_baseline_without_a_marker(tmp_path: Path) -> None:
    repo = _adopting_repo(tmp_path)
    run = _run(repo, "baseline-growth.sh")
    assert run.returncode == 0 and "seeded" in run.stdout, run.stdout
    # once the gate is on the base, the same new file is growth again
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "adopt")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "merge", "-q", "pr")
    _git(repo, "checkout", "-qb", "pr2")
    (repo / "gates" / "other.baseline").write_text("finding\n")
    assert _run(repo, "baseline-growth.sh").returncode == 1


def test_deleting_a_baseline_needs_a_marker_naming_it(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / "gates" / "doc.baseline").write_text("a\nb\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "doc")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "merge", "-q", "pr")
    _git(repo, "checkout", "-qb", "pr2")
    (repo / "gates" / "doc.baseline").unlink()
    (repo / "gates" / "naming.baseline").write_text(
        "# seed\nrule\tone\n# baseline-growth-ok: #9 other\n"
    )
    assert _run(repo, "baseline-growth.sh").returncode == 1  # an unrelated marker approves nothing
    (repo / "gates" / "naming.baseline").write_text(
        "# seed\nrule\tone\n# baseline-growth-ok: gates/doc.baseline retired in #9\n"
    )
    assert _run(repo, "baseline-growth.sh").returncode == 0


def _on_main_then_branch(repo: Path, name: str) -> None:
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", name)
    _git(repo, "checkout", "-q", "main")
    _git(repo, "merge", "-q", "pr")
    _git(repo, "checkout", "-qb", "pr2")


def test_a_marker_naming_a_longer_path_does_not_approve_a_deletion(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / "gates" / "doc.baseline").write_text("a\nb\n")
    _on_main_then_branch(repo, "doc")
    (repo / "gates" / "doc.baseline").unlink()
    (repo / "gates" / "naming.baseline").write_text(
        "# seed\nrule\tone\n# baseline-growth-ok: gates/doc.baseline.old retired\n"
    )
    assert _run(repo, "baseline-growth.sh").returncode == 1


def test_the_red_message_prints_the_path_not_a_literal_variable(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / "gates" / "doc.baseline").write_text("a\n")
    _on_main_then_branch(repo, "doc")
    (repo / "gates" / "doc.baseline").unlink()
    out = _run(repo, "baseline-growth.sh").stdout
    assert "naming gates/doc.baseline" in out and "$f" not in out


def test_a_baseline_with_another_suffix_is_still_judged(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / "gates" / "doc.baseline.txt").write_text("a\n")
    _on_main_then_branch(repo, "txt")
    (repo / "gates" / "doc.baseline.txt").write_text("a\nb\n")
    assert _run(repo, "baseline-growth.sh").returncode == 1


def test_a_baseline_renamed_and_grown_in_the_adopting_change_is_judged(tmp_path: Path) -> None:
    (tmp_path / "gates").mkdir()
    (tmp_path / "gates" / "doc.baseline").write_text("a\n")  # base: a baseline, no gate yet
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "config", "user.email", "t@example.invalid")
    _git(tmp_path, "config", "user.name", "t")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "base")
    _git(tmp_path, "checkout", "-qb", "pr")
    shutil.copy(GATES / "baseline-growth.sh", tmp_path / "gates" / "baseline-growth.sh")
    (tmp_path / "gates" / "doc.baseline").unlink()
    (tmp_path / "gates" / "doc2.baseline").write_text("a\nb\nc\n")
    (tmp_path / "gates" / "other.baseline").write_text(
        "# baseline-growth-ok: gates/doc.baseline renamed\n"
    )
    red = _run(tmp_path, "baseline-growth.sh")
    assert red.returncode == 1 and "doc2.baseline" in red.stdout, red.stdout


_COUNTS = "# baseline-counts: findings per rule\n"


def _codes(repo: Path, name: str, base: str, cases: tuple[tuple[str, int], ...]) -> None:
    path = repo / "gates" / name
    path.write_text(base)
    _on_main_then_branch(repo, "counts")
    for text, code in cases:
        path.write_text(text)
        run = _run(repo, "baseline-growth.sh")
        assert run.returncode == code, (text, run.stdout)


def test_a_declared_count_may_fall_and_never_rise(tmp_path: Path) -> None:
    """yard#1202: a lower count is a new row, so the gate refused every improvement."""
    cases = (
        (_COUNTS + "10\n", 0),
        (_COUNTS + "9\n", 0),
        ("9\n", 0),  # the base copy declares it
        (_COUNTS + "11\n", 1),
        (_COUNTS + "9\n8\n", 1),
        (_COUNTS + "finding\n", 1),
    )
    _codes(_repo(tmp_path), "paths-baseline.txt", _COUNTS + "10\n", cases)


def test_a_declared_count_per_key_may_fall_and_never_rise(tmp_path: Path) -> None:
    cases = (
        ("4 E501\n3 E501\n2 F401\n", 0),
        ("8 E501\n", 0),  # two base rows of one key add up
        ("9 E501\n", 1),
        ("5 E501\n3 E501\n3 F401\n", 1),  # one key's fall does not pay for another's rise
        ("0 B905\n", 1),
        ("1 E501\n1 E501\n1 E501\n", 1),  # low rows cannot stand in for one
    )
    _codes(_repo(tmp_path), "ruff.baseline", _COUNTS + "5 E501\n3 E501\n2 F401\n", cases)


def test_numbers_in_an_undeclared_baseline_are_findings(tmp_path: Path) -> None:
    cases = (
        ("120\tsrc/a.py\n", 0),
        ("7\tsrc/a.py\n", 1),
        (_COUNTS + "7\tsrc/a.py\n", 1),  # declared by the change itself: not yet in force
    )
    _codes(_repo(tmp_path), "lines.baseline", "120\tsrc/a.py\n", cases)
