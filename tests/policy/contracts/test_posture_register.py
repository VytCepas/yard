"""#1144: a fresh scaffold meets contracts/posture.tsv, read from the register itself.

The register is the one statement of the standard (ADR-031); this test reads its
rows rather than restating them, so tightening a row tightens the test. Rows a
scaffold cannot decide on its own (they need the live GitHub repo or a clone's
installed hooks) are named in _LIVE_ONLY — a new row must land in one of the two
sets, or this test fails.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from project_init.__main__ import main

_REGISTER = Path(__file__).resolve().parents[3] / "contracts" / "posture.tsv"
_LIVE_ONLY = {"github.ruleset", "hooks.installed"}
_SCAFFOLD_CHECKED = {
    "config.enforcement",
    "config.lifecycle",
    "config.renovate",
    "config.language",
    "github.codeowners",
    "ci.lint-wired",
    "node.tsconfig",
    "node.eslint",
    "python.ruff",
    "python.mypy",
    "go.golangci",
    "rust.clippy",
}


def _rows() -> dict[str, dict[str, str]]:
    lines = [ln for ln in _REGISTER.read_text().splitlines() if ln and not ln.startswith("#")]
    header = lines[0].split("\t")
    assert header == ["id", "scope", "requirement", "decided_by"]
    return {
        cells[0]: dict(zip(header, cells, strict=True))
        for cells in (ln.split("\t") for ln in lines[1:])
    }


def _parenthesised(requirement: str) -> list[str]:
    m = re.search(r"\(([^)]*)\)", requirement)
    assert m, f"no (list) in {requirement!r}"
    return m.group(1).split()


@pytest.fixture(scope="module")
def scaffolds(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    root = tmp_path_factory.mktemp("posture")
    out: dict[str, Path] = {}
    for language in ("python", "node", "go", "rust"):
        target = root / language
        rc = main(
            [
                str(target),
                "--non-interactive",
                "--preset",
                "core",
                "--name",
                "p",
                "--description",
                "d",
                "--language",
                language,
            ]
        )
        assert rc == 0
        out[language] = target
    return out


def _record(target: Path) -> dict[str, str]:
    from project_init.upgrade import read_scaffold_record

    _, variables, _, _ = read_scaffold_record(target)
    return variables


def test_every_row_is_either_checked_here_or_live_only() -> None:
    assert set(_rows()) == _SCAFFOLD_CHECKED | _LIVE_ONLY


def _row(row_id: str, detail: object = "") -> str:
    """Failure message naming the register row a scaffold fell below."""
    assert row_id in _rows(), f"{row_id} is not a contracts/posture.tsv row"
    return f"posture row {row_id}: {_rows()[row_id]['requirement']} [{detail}]"


def test_config_rows(scaffolds: dict[str, Path]) -> None:
    for language, target in scaffolds.items():
        v = _record(target)
        assert v["enforcement"] == "hard", _row("config.enforcement", language)
        assert not v.get("is_enforcement_lowered"), _row("config.enforcement", language)
        assert not v["lifecycle_off"], _row("config.lifecycle", language)
        assert v["lifecycle_tier"] != "none", _row("config.lifecycle", language)
        assert (target / "renovate.json").is_file(), _row("config.renovate", language)
        assert v[language] == "true", _row("config.language", language)
        assert v["language"] == language, _row("config.language", language)
        assert (target / ".github" / "CODEOWNERS").is_file(), _row("github.codeowners", language)


def test_ci_runs_the_lint_and_type_gates(scaffolds: dict[str, Path]) -> None:
    # The scaffolded CI calls `just lint` / `just typecheck` (golangci-lint via its
    # action for go); the justfile is where each language's tools are named.
    tools = {
        "python": ("ruff", "mypy"),
        "node": ("eslint", "tsc"),
        "go": ("golangci-lint",),
        "rust": ("cargo clippy",),
    }
    for language, target in scaffolds.items():
        ci = (target / ".github" / "workflows" / "ci.yml").read_text()
        justfile = (target / "justfile").read_text()
        assert "just typecheck" in ci, _row("ci.lint-wired", language)
        for tool in tools[language]:
            wired = tool in ci or ("just lint" in ci and tool in justfile)
            assert wired, _row("ci.lint-wired", f"{language}: {tool}")


def test_node_tsconfig(scaffolds: dict[str, Path]) -> None:
    requirement = _rows()["node.tsconfig"]["requirement"]
    m = re.search(r"set (.+?) to true", requirement)
    assert m, _row("node.tsconfig", "requirement text no longer parses")
    flags = [f.strip() for f in m.group(1).replace(" and ", ", ").split(",") if f.strip()]
    root = scaffolds["node"]
    config = json.loads((root / "tsconfig.json").read_text())
    options: dict[str, object] = {}
    while True:
        options = {**config.get("compilerOptions", {}), **options}
        if "extends" not in config:
            break
        config = json.loads((root / config["extends"]).read_text())
    for flag in flags:
        assert options.get(flag) is True, _row("node.tsconfig", flag)
    assert options.get("allowUnreachableCode") is False, _row(
        "node.tsconfig", "allowUnreachableCode"
    )


def test_node_eslint(scaffolds: dict[str, Path]) -> None:
    text = (scaffolds["node"] / "eslint.config.mjs").read_text()
    # Matched as live config lines, not words: a comment naming a preset does
    # not apply it (a removed spread survived the word match).
    for pattern in (
        r"^\s*\.\.\.tseslint\.configs\.strictTypeChecked,",
        r"^\s*\.\.\.tseslint\.configs\.stylisticTypeChecked,",
        r"^import security from \"eslint-plugin-security\";",
        r"^\s*security\.configs\.recommended,",
    ):
        assert re.search(pattern, text, re.MULTILINE), _row("node.eslint", pattern)


def test_python_ruff(scaffolds: dict[str, Path]) -> None:
    text = (scaffolds["python"] / "ruff.toml").read_text()
    select = re.search(r"(?ms)^select = \[(.*?)\]", text)
    assert select, _row("python.ruff", "no select list")
    selected = set(re.findall(r'"([A-Z0-9]+)"', select.group(1)))
    missing = set(_parenthesised(_rows()["python.ruff"]["requirement"])) - selected
    assert not missing, _row("python.ruff", sorted(missing))


def test_python_mypy(scaffolds: dict[str, Path]) -> None:
    text = (scaffolds["python"] / "mypy.ini").read_text()
    assert re.search(r"(?m)^strict = True$", text), _row("python.mypy")


def test_go_golangci(scaffolds: dict[str, Path]) -> None:
    text = (scaffolds["go"] / ".golangci.yml").read_text()
    enabled = set(re.findall(r"(?m)^\s+- ([a-z0-9]+)\s*(?:#.*)?$", text))
    missing = set(_parenthesised(_rows()["go.golangci"]["requirement"])) - enabled
    assert not missing, _row("go.golangci", sorted(missing))


def test_rust_clippy(scaffolds: dict[str, Path]) -> None:
    target = scaffolds["rust"]
    ci = (target / ".github" / "workflows" / "ci.yml").read_text()
    assert "just lint" in ci, _row("rust.clippy", "CI does not run just lint")
    clippy_lines = [
        ln for ln in (target / "justfile").read_text().splitlines() if "cargo clippy" in ln
    ]
    assert clippy_lines, _row("rust.clippy", "no cargo clippy in the justfile")
    for line in clippy_lines:
        assert "-D warnings" in line, _row("rust.clippy", line.strip())
        assert "-D clippy::pedantic" in line, _row("rust.clippy", line.strip())
