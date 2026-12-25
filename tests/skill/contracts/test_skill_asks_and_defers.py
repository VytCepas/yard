"""`audit` reports before it files; `review` says when to use it (yard#1203)."""

from __future__ import annotations

from pathlib import Path

REPO = Path(__file__).resolve().parents[3]


def _skill(layer: str, name: str) -> tuple[str, str]:
    """(frontmatter description, whole text) of a template skill."""
    text = (REPO / "templates" / layer / "dot_agents/skills" / name / "SKILL.md").read_text()
    return text.split("description: ", 1)[1].split("\n", 1)[0], text


def test_audit_files_an_issue_only_when_asked():
    description, text = _skill("lifecycle-fallback", "audit")
    assert "only when asked" in description
    assert "Create a GitHub issue with all findings." not in text
    assert "## Phase 4 — Create issue (only when asked)" in text


def test_review_says_when_to_use_it_and_defers_to_a_stronger_one():
    description, _ = _skill("fallback", "review")
    assert "Use when" in description
    assert "stronger review" in description
    assert len(description) <= 200
