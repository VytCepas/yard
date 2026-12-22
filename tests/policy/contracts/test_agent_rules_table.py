"""#1154: every rule in the AGENTS.md template has a row in contracts/agent-rules.tsv.

A row names the text it covers (``anchor``), the files that hold it and whether they
block, warn or do nothing. A new line in the template with no row, a row whose text
is gone, or a row naming a missing file fails here.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
TEMPLATE = REPO / "templates" / "base" / "AGENTS.md.tmpl"
REGISTER = REPO / "contracts" / "agent-rules.tsv"
_HEADER = ["id", "anchor", "mode", "mechanism", "note"]


def rule_lines(template: str) -> list[str]:
    """Every bullet and paragraph of the template, its ``{{...}}`` tags removed."""
    lines = re.sub(r"\{\{[^}]*\}\}", "", template).splitlines()
    return [ln.strip() for ln in lines if ln.strip() and not ln.startswith(("#", ">"))]


def rows(text: str) -> list[dict[str, str]]:
    lines = [ln for ln in text.splitlines() if ln and not ln.startswith("#")]
    assert lines[0].split("\t") == _HEADER
    return [dict(zip(_HEADER, ln.split("\t"), strict=True)) for ln in lines[1:]]


def problems(template: str, table: list[dict[str, str]], root: Path = REPO) -> list[str]:
    lines = rule_lines(template)
    out = [f"no row covers: {ln}" for ln in lines if not any(r["anchor"] in ln for r in table)]
    for r in table:
        rid = r["id"]
        if not any(r["anchor"] in ln for ln in lines):
            out.append(f"{rid}: anchor is not in the template")
        if r["mode"] not in ("block", "warn", "none"):
            out.append(f"{rid}: mode {r['mode']!r}")
        elif r["mode"] == "none":
            if r["mechanism"] != "-" or r["note"] == "-":
                out.append(f"{rid}: a `none` row has mechanism `-` and says why")
        else:
            out.extend(
                f"{rid}: no such file: {path}"
                for path in r["mechanism"].split()
                if not (root / path).is_file()
            )
            if r["mechanism"] == "-":
                out.append(f"{rid}: a {r['mode']} row names its mechanism")
    ids = [r["id"] for r in table]
    out.extend(f"{i}: duplicate id" for i in sorted(set(ids)) if ids.count(i) > 1)
    return out


def _table() -> list[dict[str, str]]:
    return rows(REGISTER.read_text())


def test_the_table_matches_the_template() -> None:
    found = problems(TEMPLATE.read_text(), _table())
    assert not found, "\n".join(found)


def test_a_new_rule_without_a_row_is_reported() -> None:
    template = TEMPLATE.read_text() + "\n- **Always rebase** before pushing.\n"
    assert problems(template, _table()) == ["no row covers: - **Always rebase** before pushing."]


def test_a_row_naming_a_missing_file_is_reported() -> None:
    table = _table()
    row = next(r for r in table if r["mode"] == "block")
    row["mechanism"] = "templates/base/gates/no-such-gate.sh"
    assert problems(TEMPLATE.read_text(), table) == [
        f"{row['id']}: no such file: templates/base/gates/no-such-gate.sh"
    ]
