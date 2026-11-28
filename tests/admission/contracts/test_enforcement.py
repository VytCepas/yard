"""PI-251: enforced-vs-overridable classification and the hard layer binding by
default — for every profile since ADR-031 (superseding ADR-013 §5), ADR-007.

The enforcement lives in scaffolded scripts (server-side via gh), so these are
content contracts; the GitHub API behavior is exercised in real use.
"""

from __future__ import annotations

from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[3]
_SCRIPTS = _REPO_ROOT / "templates/base/dot_agents/scripts"
# Lifecycle scripts moved to the lifecycle overlay (#476); gh-host.sh stays base.
_LIFECYCLE_SCRIPTS = _REPO_ROOT / "templates/lifecycle/dot_agents/scripts"
_GH_HOST = _SCRIPTS / "gh-host.sh"
_MONITOR = _LIFECYCLE_SCRIPTS / "watch-pr.sh"
_SETUP = _LIFECYCLE_SCRIPTS / "setup-github.sh"
_DOC = _REPO_ROOT / "docs/development/enforcement-classification.md"


class TestProfileHelper:
    def test_gh_profile_reads_config(self):
        s = _GH_HOST.read_text()
        assert "gh_profile" in s
        assert "config.yaml" in s


class TestHardRefusesAdminMerge:
    def test_monitor_refuses_admin_under_hard_enforcement(self):
        s = _MONITOR.read_text()
        assert "gh-host.sh" in s  # sources the shared helper
        assert 'if [ "$(gh_enforcement)" = "hard" ]' in s
        assert "admin-merge is refused under hard enforcement" in s

    def test_advisory_admin_merge_path_intact(self):
        # Admin-merge remains only for an explicitly recorded advisory posture.
        assert "--squash --delete-branch --admin" in _MONITOR.read_text()


class TestHardLayerRuleset:
    def test_ruleset_keyed_on_enforcement_not_profile(self):
        s = _SETUP.read_text()
        assert "gh_enforcement" in s
        assert "gh_profile" not in s  # ADR-031: the profile no longer lowers it

    def test_setup_applies_ruleset_binding_everyone(self):
        s = _SETUP.read_text()
        assert '"bypass_actors": []' in s  # binds owners/admins too
        assert "required_status_checks" in s
        assert '"type": "pull_request"' in s
        assert "non_fast_forward" in s

    def test_setup_feature_probes_rulesets(self):
        # The probe keeps GitHub's error (#1145 review): only a plan limit is
        # reported as one; the behaviour is driven in test_posture_hardening.py.
        s = _SETUP.read_text()
        assert 'gh api "repos/$OWNER/$NAME/rulesets" >/dev/null 2>"$GH_ERR"' in s
        assert "plan has no rulesets" in s


class TestClassificationDoc:
    def test_doc_classifies_enforced_vs_advisory(self):
        s = _DOC.read_text().lower()
        assert "enforced" in s
        assert "advisory" in s
        assert "bypass" in s
        assert "required status checks" in s
        assert "force-push" in s
