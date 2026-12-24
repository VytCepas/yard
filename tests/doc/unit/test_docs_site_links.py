"""#1190: the documentation site is built only after a merge, and one link out of docs/ stops it."""

from __future__ import annotations

import re
from pathlib import Path

_DOCS = Path(__file__).resolve().parents[3] / "docs"
_FENCE = re.compile(r"^[ \t]*(`{3,}|~{3,}).*?^[ \t]*\1[ \t]*$", re.MULTILINE | re.DOTALL)
_LINK = re.compile(r"(?:\]\(\s*|^ {0,3}\[[^\]^\n][^\]\n]*\]:[ \t]*)<?([^)\s>#]+)", re.MULTILINE)


def _links_out(page: Path, docs: Path) -> list[str]:
    text = re.sub(r"`[^`\n]*`", "x", _FENCE.sub("", page.read_text(encoding="utf-8")))
    links = [ln for ln in _LINK.findall(text) if not re.match(r"[a-z][a-z0-9+.-]*:|/", ln)]
    return [ln for ln in links if not (page.parent / ln).resolve().is_relative_to(docs)]


def test_no_page_links_to_a_file_outside_the_site():
    found = {str(p.relative_to(_DOCS)): _links_out(p, _DOCS) for p in sorted(_DOCS.rglob("*.md"))}
    assert found
    assert {page: links for page, links in found.items() if links} == {}


def test_a_link_out_of_the_site_is_found(tmp_path: Path):
    docs = tmp_path.resolve() / "docs"
    (docs / "a").mkdir(parents=True)
    page = docs / "a" / "page.md"
    page.write_text(
        "[in](../b.md) [`x`](../../x.tsv) [web](https://example.com/../..) `[code](../../y.md)`\n"
        "```\n[fenced](../../z.md)\n```\n"
        "````\n```\n````\n[after](../../after.md)\n````\n```\n````\n"
        "[named][r]\n\n[r]: ../../named.md\n[^1]: ../../footnote text\n"
    )
    assert _links_out(page, docs) == ["../../x.tsv", "../../after.md", "../../named.md"]
