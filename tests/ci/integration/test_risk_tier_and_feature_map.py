"""N9: risk tiers the review config reads, and a feature map with a skill that runs it."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from project_init.scaffold import scaffold
from tests.helpers import fallback_preset, fallback_variables


@pytest.fixture
def target(tmp_target: Path) -> Path:
    scaffold(tmp_target, fallback_preset(), fallback_variables())
    return tmp_target


def _cycles(target: Path, tier: str) -> str:
    out = subprocess.run(
        ["bash", "-c", f". .agents/scripts/gh-host.sh; review_cycles_for_risk '{tier}'"],
        cwd=target,
        capture_output=True,
        text=True,
        check=True,
    )
    return out.stdout.strip()


def test_a_tier_key_in_the_config_sets_that_tiers_cycles(target: Path):
    cfg = target / ".agents" / "config.yaml"
    cfg.write_text(cfg.read_text() + "\n  review_cycles_high: 5\n  review_cycles_low: 0\n")
    assert _cycles(target, "high") == "5"
    assert _cycles(target, "low") == "0"


def test_an_unset_or_unknown_tier_gets_the_plain_review_cycles(target: Path):
    plain = _cycles(target, "")
    assert plain.isdigit()
    assert _cycles(target, "med") == plain
    assert _cycles(target, "critical") == plain


def test_watch_pr_reads_the_label_or_body_line(target: Path):
    script = (target / ".agents" / "scripts" / "watch-pr.sh").read_text()
    assert "review_cycles_for_risk" in script
    assert "risk:" in script


def test_pr_and_issue_templates_carry_the_risk_tier(target: Path):
    pr = (target / ".github" / "pull_request_template.md").read_text()
    assert "Risk:" in pr and "low | med | high" in pr
    for form in ("bug", "feature"):
        text = (target / ".github" / "ISSUE_TEMPLATE" / f"{form}.yml").read_text()
        assert "id: risk" in text and "[low, med, high]" in text


def test_the_feature_map_skill_reads_a_map_that_ships(target: Path):
    assert (target / ".agents" / "docs" / "feature-map.md").is_file()
    skill = (target / ".agents" / "skills" / "verify-feature" / "SKILL.md").read_text()
    assert "feature-map.md" in skill
    assert "not browser-verified" in skill
