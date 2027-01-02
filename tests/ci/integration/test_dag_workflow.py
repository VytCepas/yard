from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest

from project_init.scaffold import scaffold
from tests.helpers import fallback_preset, fallback_variables
from tools.sync_agents_from_templates import own_names

REPO_ROOT = Path(__file__).resolve().parents[3]
SOURCE_HOOK = REPO_ROOT / ".agents" / "hooks" / "dag_workflow.py"
TEMPLATE_HOOK = REPO_ROOT / "templates" / "lifecycle" / "dot_agents" / "hooks" / "dag_workflow.py"


def _load_module(path: Path):
    spec = importlib.util.spec_from_file_location("dag_workflow", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def dag():
    return _load_module(TEMPLATE_HOOK)


def _run_guard(payload: dict, cwd: Path | None = None) -> dict | None:
    """Run dag_workflow.py guard via subprocess and return parsed stdout."""
    proc = subprocess.run(
        [sys.executable, str(TEMPLATE_HOOK), "guard"],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        cwd=cwd,
    )
    assert proc.returncode == 0, f"guard exited {proc.returncode}: {proc.stderr}"
    return json.loads(proc.stdout) if proc.stdout.strip() else None


def _denied(out: dict | None) -> bool:
    """True if the guard denied via the documented PreToolUse schema (PI-388)."""
    return bool(out) and out.get("hookSpecificOutput", {}).get("permissionDecision") == "deny"


def _deny_reason(out: dict | None) -> str:
    return (out or {}).get("hookSpecificOutput", {}).get("permissionDecisionReason", "")


def _project_with_hook(root: Path) -> Path:
    """Install the guard hook into <root>/.agents/hooks/dag_workflow.py and
    return its path. The hook anchors its wrapper-scripts dir on its own
    location (#429), so running THIS copy makes <root>/.agents/scripts/ the
    authoritative wrapper dir — independent of the process CWD."""
    hooks = root / ".agents" / "hooks"
    hooks.mkdir(parents=True, exist_ok=True)
    dest = hooks / "dag_workflow.py"
    dest.write_bytes(TEMPLATE_HOOK.read_bytes())
    return dest


def _run_guard_hook(
    hook: Path, payload: dict, cwd: Path | None = None, env: dict | None = None
) -> dict | None:
    """Run a specific dag_workflow.py copy's guard via subprocess.

    By default CLAUDE_PROJECT_DIR is stripped so the guard falls back to its
    __file__-relative scripts dir (the codex adapter path);
    pass ``env`` to exercise the $CLAUDE_PROJECT_DIR plugin-mode branch."""
    if env is None:
        env = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}
    proc = subprocess.run(
        [sys.executable, str(hook), "guard"],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        cwd=cwd,
        env=env,
    )
    assert proc.returncode == 0, f"guard exited {proc.returncode}: {proc.stderr}"
    return json.loads(proc.stdout) if proc.stdout.strip() else None


def test_root_monitor_pr_checks_merge_exit_code():
    """PI-203: the repo's own monitor_pr.sh must check the merge exit code
    (via _run_gh) and not report false success — it had gone stale, piping the
    merge through `| grep -v "^$" || true` and echoing "Merged" unconditionally."""
    content = (REPO_ROOT / ".agents" / "scripts" / "monitor_pr.sh").read_text()
    assert "_run_gh" in content, "root monitor_pr.sh is stale (missing _run_gh)"
    assert '--delete-branch 2>&1 | grep -v "^$" || true' not in content
    # Every merge must route through the _run_gh wrapper (which checks the exit
    # code); a direct `gh pr merge "$PR_NUMBER"` could echo false success with
    # slightly different spacing/flags and slip past the loose check (PI-203 review).
    assert "_run_gh pr merge" in content, "merges must route through _run_gh"
    direct = re.findall(r'(?<!_run_)gh pr merge "\$PR_NUMBER"', content)
    assert not direct, f"direct un-wrapped merge invocation(s): {direct}"


class TestFilesPresent:
    def test_source_hook_exists(self):
        assert SOURCE_HOOK.is_file()

    def test_template_hook_exists(self):
        assert TEMPLATE_HOOK.is_file()

    def test_template_and_source_match(self):
        # Byte-equal but for the names this repo's own .agents/ still carries (see
        # tools/sync_agents_from_templates.py own_names).
        assert SOURCE_HOOK.read_text() == own_names(TEMPLATE_HOOK.read_text())

    def test_python_hook_is_not_executable(self):
        if sys.platform == "win32":
            pytest.skip("executable bits don't apply on Windows")
        assert not (SOURCE_HOOK.stat().st_mode & 0o111)
        assert not (TEMPLATE_HOOK.stat().st_mode & 0o111)


class TestGraphShape:
    """Validate the DAG structure is well-formed."""

    def test_all_nodes_have_check(self, dag):
        for node in dag.GRAPH:
            assert node in dag.CHECKS, f"{node} missing CHECKS entry"

    def test_no_cycles(self, dag):
        def walk(node, seen):
            if node in seen:
                pytest.fail(f"cycle through {node}")
            seen.add(node)
            for prereq in dag.GRAPH[node]:
                walk(prereq, set(seen))

        for node in dag.GRAPH:
            walk(node, set())

    def test_required_nodes_present(self, dag):
        for required in [
            "issue.created",
            "branch.created",
            "branch.pushed",
            "pr.opened",
            "ci.green",
            "review.approved",
            "pr.merged",
        ]:
            assert required in dag.GRAPH

    def test_pr_merged_requires_ci_and_review(self, dag):
        prereqs = set(dag.GRAPH["pr.merged"])
        assert {"ci.green", "review.approved"} <= prereqs


class TestGuardSteering:
    """Exercise the guard subcommand on canned commands."""

    def test_blocks_push_to_main(self, tmp_path: Path):
        out = _run_guard({"tool_input": {"command": "git push origin main"}}, cwd=tmp_path)
        assert _denied(out)
        assert "main/master" in _deny_reason(out)

    def test_blocks_push_to_master(self, tmp_path: Path):
        out = _run_guard({"tool_input": {"command": "git push master"}}, cwd=tmp_path)
        assert _denied(out)

    def test_blocks_gh_pr_merge(self, tmp_path: Path):
        # The hook anchors its scripts dir on its own location, so install it
        # into the tmp project and provide the wrapper it redirects to.
        hook = _project_with_hook(tmp_path)
        (tmp_path / ".agents" / "scripts").mkdir(parents=True)
        (tmp_path / ".agents" / "scripts" / "watch-pr.sh").write_text("#!/bin/sh\nexit 0\n")
        out = _run_guard_hook(hook, {"tool_input": {"command": "gh pr merge 42"}}, cwd=tmp_path)
        assert _denied(out)
        assert "watch-pr.sh" in _deny_reason(out)

    def test_blocks_gh_api_merge(self, tmp_path: Path):
        hook = _project_with_hook(tmp_path)
        (tmp_path / ".agents" / "scripts").mkdir(parents=True)
        (tmp_path / ".agents" / "scripts" / "watch-pr.sh").write_text("#!/bin/sh\nexit 0\n")
        out = _run_guard_hook(
            hook,
            {"tool_input": {"command": "gh api repos/foo/bar/pulls/42/merge -X PUT"}},
            cwd=tmp_path,
        )
        assert _denied(out)
        assert "watch-pr.sh" in _deny_reason(out)

    def test_blocks_raw_git_push_when_wrapper_exists(self, tmp_path: Path):
        hook = _project_with_hook(tmp_path)
        (tmp_path / ".agents" / "scripts").mkdir(parents=True)
        (tmp_path / ".agents" / "scripts" / "push-branch.sh").write_text("#!/bin/sh\nexit 0\n")
        out = _run_guard_hook(
            hook, {"tool_input": {"command": "git push -u origin feat/x"}}, cwd=tmp_path
        )
        assert _denied(out)
        assert "push-branch.sh" in _deny_reason(out)

    @pytest.mark.parametrize(
        "cmd",
        [
            "git push origin --delete feat/old",
            "git push -d origin feat/old feat/older",
            "git push origin :feat/old ':feat/older'",
            "git push origin feat/old --delete",
            "git push origin --delete feat/domain feat-main",
            "git push -q origin --delete dependabot/npm/@types/node-1 fix/a+b",
            "git -C /tmp/x push origin --delete feat/old 2>&1 | tail -3",
            "git push origin --delete feat/old >/dev/null 2>&1; echo done",
            "git fetch --prune && git push origin --delete feat/old",
        ],
    )
    def test_a_push_that_only_deletes_branches_passes(self, cmd: str, tmp_path: Path):
        """It sends no commit, so the push wrapper cannot stand in for it."""
        hook = self._with_wrappers(tmp_path)
        assert _run_guard_hook(hook, {"tool_input": {"command": cmd}}, cwd=tmp_path) is None

    @pytest.mark.parametrize(
        "cmd",
        [
            "git push origin --delete main",
            "git push origin :master",
            "git push origin :feat/old feat/new",
            "git push origin --delete feat/old && git push -u origin feat/new",
            "git push origin --delete feat/old $(git push origin feat/new)",
            "git push origin :",
            "git push --delete",
            "git push origin :feat/old --tags",
            "git push origin feat/new --delete --no-delete",
            "git push --delete '--no-delete' origin feat/new",
            'X="feat/old feat/new"; git push origin :$X',
            "git push origin --delete feat/old $(echo --no-delete) feat/new",
            "git push origin --delete feat/old \\\n  --no-delete feat/new",
            "git push origin --delete feat/old --receive-pack=x",
            "git push origin --delete heads/main",
            "git push origin feat/old 'heads/master' -d",
            "git push origin :feat/old :heads/main",
            "git push origin --delete refs/heads/MAIN",
            "git push origin --delete a#--no-delete feat/new",
            "git push origin --delete feat/old\n>/dev/null git push origin feat/new",
            "git push origin feat/new\u00a0-d",
            "git -C . push origin feat/new; git push origin --delete feat/old",
            'git -c a.b="$(git push origin feat/new)" push origin --delete feat/old',
            "git -c remote.origin.receivepack='git push origin feat/new' push origin -d feat/old",
            "echo '-m \"'; git push origin feat/new; echo '\"'; git push origin --delete feat/old",
        ],
    )
    def test_a_deletion_does_not_open_the_way_for_a_push(self, cmd: str, tmp_path: Path):
        hook = self._with_wrappers(tmp_path)
        assert _denied(_run_guard_hook(hook, {"tool_input": {"command": cmd}}, cwd=tmp_path))

    def test_a_text_full_of_backslashes_is_read_at_once(self, tmp_path: Path):
        """The time more than doubled with every two of them, and a guard that is cut off lets the command pass."""
        hook = self._with_wrappers(tmp_path)
        cmd = "echo '-m \"" + "\\" * 38 + "'; git push origin feat/new"
        began = time.monotonic()
        assert _denied(_run_guard_hook(hook, {"tool_input": {"command": cmd}}, cwd=tmp_path))
        assert time.monotonic() - began < 5

    def test_a_refused_deletion_names_the_form_that_passes(self, tmp_path: Path):
        """The push script cannot delete, so the refusal must not end there."""
        hook = self._with_wrappers(tmp_path)
        loop = "for b in feat/a feat/b; do git push origin --delete $b; done"
        out = _run_guard_hook(hook, {"tool_input": {"command": loop}}, cwd=tmp_path)
        assert _denied(out)
        way = re.search(r"write it out[^`]*`([^`]+)`", _deny_reason(out))
        assert way, _deny_reason(out)
        written = way[1].replace("<branch>", "feat/a")
        assert _run_guard_hook(hook, {"tool_input": {"command": written}}, cwd=tmp_path) is None

    def test_the_way_to_wait_for_ci_does_not_merge(self, tmp_path: Path):
        hook = self._with_wrappers(tmp_path)
        out = _run_guard_hook(
            hook, {"tool_input": {"command": "gh pr checks 42 --watch"}}, cwd=tmp_path
        )
        assert _denied(out)
        assert _deny_reason(out).startswith("Use .agents/scripts/watch-pr.sh <pr> instead of")

    def test_the_way_to_merge_names_the_gate_that_owns_it(self, tmp_path: Path):
        """watch-pr.sh hands over to the repository's merge gate: one moment, one order."""
        hook = self._with_wrappers(tmp_path)
        out = _run_guard_hook(hook, {"tool_input": {"command": "gh pr merge 42"}}, cwd=tmp_path)
        assert _denied(out)
        assert "prints that gate's command instead of merging: run exactly that" in _deny_reason(
            out
        )

    @staticmethod
    def _with_wrappers(root: Path) -> Path:
        hook = _project_with_hook(root)
        scripts = root / ".agents" / "scripts"
        scripts.mkdir(parents=True)
        for name in ("push-branch.sh", "watch-pr.sh"):
            (scripts / name).write_text("#!/bin/sh\nexit 0\n")
        return hook

    def test_no_redirect_when_wrapper_missing(self, tmp_path: Path):
        # Hook installed but no .agents/scripts dir → suppress redirect.
        hook = _project_with_hook(tmp_path)
        out = _run_guard_hook(
            hook, {"tool_input": {"command": "git push -u origin feat/x"}}, cwd=tmp_path
        )
        assert out is None

    def test_redirect_applies_from_subdirectory(self, tmp_path: Path):
        """#429: the script-redirect rules must fire regardless of the process
        CWD. Run the guard from a deep subdirectory that has no .agents/ of its
        own — the wrapper is found via the hook's own location, not the CWD."""
        hook = _project_with_hook(tmp_path)
        (tmp_path / ".agents" / "scripts").mkdir(parents=True)
        (tmp_path / ".agents" / "scripts" / "watch-pr.sh").write_text("#!/bin/sh\nexit 0\n")
        subdir = tmp_path / "src" / "pkg"
        subdir.mkdir(parents=True)
        out = _run_guard_hook(hook, {"tool_input": {"command": "gh pr merge 42"}}, cwd=subdir)
        assert _denied(out)
        assert "watch-pr.sh" in _deny_reason(out)

    def test_redirect_resolves_via_project_dir_in_plugin_mode(self, tmp_path: Path):
        """#447 review (P1): in the default plugin path the hook runs from the
        plugin root (``${CLAUDE_PLUGIN_ROOT}/hooks/``), not the project's
        ``.agents/hooks/``. It must resolve wrapper scripts via
        $CLAUDE_PROJECT_DIR — anchoring on __file__ alone would point at the
        plugin dir (no scripts/ there) and silently skip every redirect rule."""
        # Hook installed at a plugin-style location with NO sibling scripts dir.
        plugin_hooks = tmp_path / "plugin" / "hooks"
        plugin_hooks.mkdir(parents=True)
        hook = plugin_hooks / "dag_workflow.py"
        hook.write_bytes(TEMPLATE_HOOK.read_bytes())
        # The real project (with the wrapper) lives elsewhere.
        project = tmp_path / "project"
        (project / ".agents" / "scripts").mkdir(parents=True)
        (project / ".agents" / "scripts" / "watch-pr.sh").write_text("#!/bin/sh\nexit 0\n")
        env = {**os.environ, "CLAUDE_PROJECT_DIR": str(project)}
        out = _run_guard_hook(
            hook, {"tool_input": {"command": "gh pr merge 42"}}, cwd=tmp_path, env=env
        )
        assert _denied(out)
        assert "watch-pr.sh" in _deny_reason(out)

    @pytest.mark.parametrize(
        "cmd",
        [
            "git push origin HEAD:main",
            "git push -u origin HEAD:main",
            "git push origin HEAD:refs/heads/main",
            "git push origin refs/heads/main",
            "git push origin :main",
            "git push origin HEAD:master",
            "git push --force -u origin main",
            # Quoted refspecs (the shell strips the quotes, so these still push
            # to main) must not slip past the raw-string match (#447 review).
            "git push origin HEAD:'main'",
            'git push origin HEAD:"main"',
            "git push origin 'HEAD:main'",
            "git push origin HEAD:'refs/heads/main'",
        ],
    )
    def test_blocks_push_to_main_evasion_forms(self, cmd: str, tmp_path: Path):
        """#438: the push-to-main hard block must catch refspec (HEAD:main,
        :main, refs/heads/main) and multi-flag forms, not just a bare arg."""
        out = _run_guard({"tool_input": {"command": cmd}}, cwd=tmp_path)
        assert _denied(out)
        assert "main/master" in _deny_reason(out)

    @pytest.mark.parametrize(
        "cmd",
        [
            "git push origin feature-main",
            "git push origin HEAD:main-thing",
            "git push -u origin feat/PI-1-main-thing",
        ],
    )
    def test_allows_push_to_benign_branches(self, cmd: str, tmp_path: Path):
        """#438: branches that merely contain 'main' must not trip the block.
        With no wrapper in the tmp project the generic git-push redirect is also
        suppressed, so a benign push is allowed outright."""
        hook = _project_with_hook(tmp_path)
        out = _run_guard_hook(hook, {"tool_input": {"command": cmd}}, cwd=tmp_path)
        assert out is None

    @pytest.mark.parametrize(
        "cmd",
        [
            "git -C /tmp/x push origin main",
            "git -c core.pager=cat push origin main",
            "git --git-dir=/tmp/x/.git push origin main",
            "git --work-tree=/tmp/x -C /tmp/x push origin main",
            "git -p push origin main",
            # Quoted option values containing spaces must normalize away too —
            # a bare \S+ matcher stops inside the quotes and the mangled
            # residue defeated every git rule (2026-07 review, second pass).
            "git -c foo='a b' push origin main",
            'git --git-dir="/a b/.git" push origin main',
            "git -C '/tmp/some dir' push origin main",
        ],
    )
    def test_blocks_push_to_main_through_git_global_options(self, cmd: str, tmp_path: Path):
        """2026-07 review: interposed git global options (-C, -c, --git-dir, …)
        between `git` and `push` must not smuggle a push-to-main past the block."""
        out = _run_guard({"tool_input": {"command": cmd}}, cwd=tmp_path)
        assert _denied(out)
        assert "main/master" in _deny_reason(out)

    def test_blocks_graphql_merge_mutation(self, tmp_path: Path):
        """2026-07 review: a `gh api graphql` mergePullRequest mutation bypasses
        the REST `/pulls/N/merge` rule and must be blocked in its own right."""
        hook = _project_with_hook(tmp_path)
        (tmp_path / ".agents" / "scripts").mkdir(parents=True)
        (tmp_path / ".agents" / "scripts" / "watch-pr.sh").write_text("#!/bin/sh\nexit 0\n")
        cmd = 'gh api graphql -f query="mutation { mergePullRequest(input:{pullRequestId:1}){x} }"'
        out = _run_guard_hook(hook, {"tool_input": {"command": cmd}}, cwd=tmp_path)
        assert _denied(out)
        assert "watch-pr.sh" in _deny_reason(out)

    def test_blocks_guarded_command_in_interpreter_heredoc(self, tmp_path: Path):
        """2026-07 review: a heredoc fed to an interpreter executes its body, so
        a push-to-main hidden in `bash <<'EOF' … EOF` must still be caught."""
        cmd = "bash <<'EOF'\ngit push origin main\nEOF\n"
        out = _run_guard({"tool_input": {"command": cmd}}, cwd=tmp_path)
        assert _denied(out)
        assert "main/master" in _deny_reason(out)

    def test_blocks_guarded_command_in_piped_interpreter_heredoc(self, tmp_path: Path):
        cmd = "cat <<'EOF' | bash\ngit push origin main\nEOF\n"
        out = _run_guard({"tool_input": {"command": cmd}}, cwd=tmp_path)
        assert _denied(out)

    @pytest.mark.parametrize(
        "cmd",
        [
            # A heredoc NOT fed to an interpreter is data, not execution — prose
            # mentioning a blocked command must still pass (2026-07 review).
            "cat > notes.txt <<EOF\ngit push origin main\nEOF\n",
            "gh pr comment 5 --body-file - <<EOF\nremember git push origin main\nEOF\n",
        ],
    )
    def test_allows_guarded_phrase_in_non_executing_heredoc(self, cmd: str, tmp_path: Path):
        out = _run_guard({"tool_input": {"command": cmd}}, cwd=tmp_path)
        assert out is None

    def test_no_cache_path_constant(self, dag):
        """2026-07 review: CACHE_PATH was dead code (never read or written)."""
        assert not hasattr(dag, "CACHE_PATH")

    @pytest.mark.parametrize(
        "cmd",
        [
            # #550: a blocked-command phrase living inside a free-text flag value
            # is prose, not an invocation, and must not trip the guard.
            'gh issue comment 5 --body "see the blocked git push main screenshot"',
            'gh pr comment 5 -b "do not git push origin main here"',
            "git commit -m 'docs: explain why git push main is blocked'",
            'gh release create v1 --notes "no more git push master"',
            'gh issue comment 5 --body="quoting git push origin main inline"',
            'gh pr edit 5 --title "git push main guard fix" --body "x"',
        ],
    )
    def test_allows_blocked_phrase_inside_text_flag_value(self, cmd: str, tmp_path: Path):
        """#550: free-text flag values (--body/-b, --message/-m, --title/-t,
        --notes) are masked before pattern scanning, so prose mentioning a
        blocked command does not produce a false-positive denial."""
        out = _run_guard({"tool_input": {"command": cmd}}, cwd=tmp_path)
        assert out is None

    def test_still_blocks_command_substitution_inside_body(self, tmp_path: Path):
        """#550 evasion guard: a value containing a command substitution IS
        executed, so masking must leave it intact and the inner merge must
        still be caught (watch-pr.sh redirect exists in this repo)."""
        out = _run_guard(
            {"tool_input": {"command": 'gh pr comment 5 --body "$(gh pr merge 9)"'}},
            cwd=tmp_path,
        )
        assert _denied(out)
        assert "watch-pr.sh" in _deny_reason(out)

    def test_masked_flag_does_not_hide_a_real_following_push(self, tmp_path: Path):
        """#550: masking a flag value must not swallow a real push-to-main that
        follows it in the same command line."""
        out = _run_guard(
            {"tool_input": {"command": 'git commit -m "wip" && git push origin main'}},
            cwd=tmp_path,
        )
        assert _denied(out)
        assert "main/master" in _deny_reason(out)

    def test_innocuous_command_passes(self, tmp_path: Path):
        out = _run_guard({"tool_input": {"command": "ls -la"}}, cwd=tmp_path)
        assert out is None

    def test_empty_command_passes(self, tmp_path: Path):
        out = _run_guard({"tool_input": {"command": ""}}, cwd=tmp_path)
        assert out is None

    def test_bad_json_passes(self, tmp_path: Path):
        proc = subprocess.run(
            [sys.executable, str(TEMPLATE_HOOK), "guard"],
            input="not json",
            capture_output=True,
            text=True,
            cwd=tmp_path,
        )
        assert proc.returncode == 0
        assert proc.stdout.strip() == ""


class TestPrereqWalk:
    """Validate prereqs_satisfied with monkeypatched check functions."""

    def test_all_satisfied(self, dag, monkeypatch):
        stubs = dict.fromkeys(dag.GRAPH, (True, "ok"))
        for node, val in stubs.items():
            monkeypatch.setitem(dag.CHECKS, node, lambda v=val: v)
        ok, _ = dag.prereqs_satisfied("pr.merged")
        assert ok

    def test_blocks_when_ci_pending(self, dag, monkeypatch):
        for node in dag.GRAPH:
            monkeypatch.setitem(dag.CHECKS, node, lambda: (True, "ok"))
        monkeypatch.setitem(dag.CHECKS, "ci.green", lambda: (False, "3 checks pending"))
        ok, reason = dag.prereqs_satisfied("pr.merged")
        assert not ok
        assert "ci.green" in reason
        assert "pending" in reason

    def test_blocks_when_review_pending(self, dag, monkeypatch):
        for node in dag.GRAPH:
            monkeypatch.setitem(dag.CHECKS, node, lambda: (True, "ok"))
        monkeypatch.setitem(dag.CHECKS, "review.approved", lambda: (False, "review pending"))
        ok, reason = dag.prereqs_satisfied("pr.merged")
        assert not ok
        assert "review.approved" in reason

    def test_unknown_node(self, dag):
        ok, reason = dag.prereqs_satisfied("nonsense.node")
        assert not ok
        assert "unknown node" in reason

    def test_transitive_failure(self, dag, monkeypatch):
        for node in dag.GRAPH:
            monkeypatch.setitem(dag.CHECKS, node, lambda: (True, "ok"))
        # branch.pushed fails — pr.opened should fail because of it,
        # and pr.merged should report the branch.pushed failure transitively.
        monkeypatch.setitem(dag.CHECKS, "branch.pushed", lambda: (False, "no remote branch"))
        ok, reason = dag.prereqs_satisfied("pr.merged")
        assert not ok
        assert "branch.pushed" in reason


class TestIssueExtraction:
    def test_extracts_pi_number(self, dag):
        assert dag._issue_from_branch("feat/PI-98-foo") == 98
        assert dag._issue_from_branch("fix/PI-1") == 1
        assert dag._issue_from_branch("claude/PI-42-bar") == 42

    def test_extracts_other_uppercase_prefixes(self, dag):
        # Generic [A-Z]{2,}-<n> default works for any project's prefix.
        assert dag._issue_from_branch("feat/ACME-7-foo") == 7
        assert dag._issue_from_branch("fix/PROJ-1234-bug") == 1234

    def test_returns_none_for_no_jira_branch(self, dag):
        assert dag._issue_from_branch("main") is None
        assert dag._issue_from_branch("feat/no-issue-foo") is None
        assert dag._issue_from_branch("claude/some-slug-iAbc") is None
        assert dag._issue_from_branch("feat/x-1-foo") is None  # single-letter prefix


class TestIssuePrefixOverride:
    """DAG_ISSUE_PREFIX env var pins a specific prefix."""

    def _run_module(self, branch: str, env_prefix: str | None) -> str:
        env = {"PATH": "/usr/bin:/bin"}
        if env_prefix is not None:
            env["DAG_ISSUE_PREFIX"] = env_prefix
        # Reload the module under the requested env, then call _issue_from_branch
        # via a one-shot Python invocation (subprocess so env is honored).
        code = (
            "import importlib.util, sys; "
            f"spec = importlib.util.spec_from_file_location('dw', {str(TEMPLATE_HOOK)!r}); "
            "m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); "
            f"r = m._issue_from_branch({branch!r}); "
            "sys.stdout.write('None' if r is None else str(r))"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            env=env,
        )
        assert proc.returncode == 0, proc.stderr
        return proc.stdout

    def test_default_uses_generic_uppercase_prefix(self):
        assert self._run_module("feat/PI-98-foo", env_prefix=None) == "98"
        assert self._run_module("feat/ACME-7-x", env_prefix=None) == "7"

    def test_pinned_prefix_only_matches_that_prefix(self):
        # ACME pinned: PI-98 should NOT match
        assert self._run_module("feat/ACME-42-x", env_prefix="ACME") == "42"
        assert self._run_module("feat/PI-98-x", env_prefix="ACME") == "None"

    def test_pinned_prefix_is_case_insensitive(self):
        assert self._run_module("feat/acme-9-x", env_prefix="ACME") == "9"


class TestCheckSubcommand:
    def test_unknown_node_exits_2(self):
        proc = subprocess.run(
            [sys.executable, str(TEMPLATE_HOOK), "check", "no.such.node"],
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 2
        assert "unknown node" in proc.stdout

    def test_nodes_subcommand_lists_dag(self):
        proc = subprocess.run(
            [sys.executable, str(TEMPLATE_HOOK), "nodes"],
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 0
        for required in ["issue.created", "pr.merged", "ci.green", "review.approved"]:
            assert required in proc.stdout


class TestSubcommands:
    """The lifecycle subcommands are wired and validate inputs without
    requiring a live gh/git setup."""

    def _run(self, *args: str, cwd: Path | None = None) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(TEMPLATE_HOOK), *args],
            capture_output=True,
            text=True,
            cwd=cwd,
        )

    def test_help_lists_all_subcommands(self):
        proc = self._run("--help")
        assert proc.returncode == 0
        for cmd in ["check", "guard", "nodes", "push", "promote", "finish", "create-pr-nojira"]:
            assert cmd in proc.stdout

    def test_create_pr_nojira_rejects_invalid_type(self):
        proc = self._run("create-pr-nojira", "wrong", "Some title")
        assert proc.returncode == 2  # argparse choices rejection
        assert "invalid choice" in proc.stderr or "wrong" in proc.stderr

    def test_create_pr_nojira_rejects_empty_title(self, tmp_path: Path):
        proc = self._run("create-pr-nojira", "feat", "   ", cwd=tmp_path)
        assert proc.returncode == 1
        assert "title must not be empty" in proc.stderr

    def test_create_pr_nojira_rejects_bad_branch(self, tmp_path: Path):
        # Use a branch arg that doesn't match the type/* convention.
        proc = self._run(
            "create-pr-nojira",
            "feat",
            "Some title",
            "--branch",
            "no-prefix-here",
            cwd=tmp_path,
        )
        assert proc.returncode == 1
        assert "feat|fix|chore|docs|test" in proc.stderr


class TestSlugify:
    def test_slugify_basic(self, dag):
        assert dag._slugify("Hello World") == "hello-world"

    def test_slugify_strips_edges(self, dag):
        assert dag._slugify("--Foo--") == "foo"

    def test_slugify_empty(self, dag):
        assert dag._slugify("!!!") == ""

    def test_slugify_unicode_punct(self, dag):
        assert dag._slugify("Fix bug: foo & bar") == "fix-bug-foo-bar"


class TestScriptShims:
    """The bash lifecycle scripts are now thin shims around dag_workflow.py."""

    @pytest.mark.parametrize(
        "name",
        ["push_branch.sh", "promote_review.sh", "finish_pr.sh", "create_nojira_pr.sh"],
    )
    def test_source_script_is_shim(self, name: str):
        # Since PI-685 the repo's shims are synced from templates/lifecycle, so they
        # carry the PI-361 resolver form, under the names this repo's own copy keeps.
        path = REPO_ROOT / ".agents" / "scripts" / name
        assert path.is_file()
        text = path.read_text()
        assert "dag_workflow.py" in text
        assert 'exec "$(dirname "$0")/../hooks/_py.sh"' in text
        # Each shim should be tiny.
        assert len(text.splitlines()) <= 6

    @pytest.mark.parametrize(
        "name",
        ["push-branch.sh", "promote-review.sh", "finish-pr.sh", "create-pr-without-issue.sh"],
    )
    def test_template_script_is_shim(self, name: str):
        path = REPO_ROOT / "templates" / "lifecycle" / "dot_agents" / "scripts" / name
        assert path.is_file()
        text = path.read_text()
        assert "dag_workflow.py" in text
        # PI-361: the scaffolded shim execs the interpreter via the python-resolve.sh
        # resolver rather than a bare `python3`.
        assert "exec " in text
        assert "python-resolve.sh" in text
        assert "python3" not in text


class TestScaffoldedTemplate:
    """End-to-end: scaffold a project and verify the DAG hook is wired."""

    @pytest.fixture(autouse=True)
    def _scaffold(self, tmp_target: Path):
        self.target = tmp_target
        scaffold(tmp_target, fallback_preset(), fallback_variables())

    def test_dag_workflow_py_in_scaffolded_hooks(self):
        assert (self.target / ".agents" / "hooks" / "dag_workflow.py").is_file()

    def test_github_command_guard_delegates(self):
        text = (self.target / ".agents" / "hooks" / "admission-github-command.sh").read_text()
        assert "dag_workflow.py" in text
        assert "guard" in text

    def test_workflow_reminder_includes_full_rules(self):
        text = (self.target / ".agents" / "hooks" / "workflow-state-reminder.sh").read_text()
        assert "DAG" in text or "dag" in text
        assert "watch-pr.sh" in text
        assert "push-branch.sh" in text

    def test_settings_json_wires_hooks(self):
        path = self.target / ".agents" / "settings.json"
        assert path.is_file()
        data = json.loads(path.read_text())
        commands = []
        for entry in data.get("hooks", {}).get("PreToolUse", []):
            for h in entry.get("hooks", []):
                commands.append(h.get("command", ""))
        assert any("admission-github-command.sh" in c for c in commands)


class TestPushForceWithLease:
    """push --force-with-lease: needed after rebases forced by squash-merges."""

    def test_refuses_force_on_main(self, dag):
        assert dag.cmd_push("main", 0, force=True) == 1
        assert dag.cmd_push("master", 0, force=True) == 1

    def test_refuses_nonforce_push_to_main(self, dag, capsys):
        """PI-202: refuse main/master for ANY push, not only force-pushes —
        otherwise push-branch.sh run on main bypasses the direct-push guard."""
        assert dag.cmd_push("main", 0) == 1
        assert dag.cmd_push("master", 0) == 1
        assert "refusing to push" in capsys.readouterr().err

    def test_force_with_lease_pushes_rebased_branch(self, tmp_path: Path):
        remote = tmp_path / "origin.git"
        subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
        work = tmp_path / "work"
        work.mkdir()
        env_git = ["git", "-C", str(work)]
        subprocess.run([*env_git, "init", "-q", "-b", "feat/x"], check=True)
        subprocess.run([*env_git, "config", "user.email", "t@t"], check=True)
        subprocess.run([*env_git, "config", "user.name", "t"], check=True)
        subprocess.run([*env_git, "remote", "add", "origin", str(remote)], check=True)
        (work / "a.txt").write_text("one\n")
        subprocess.run([*env_git, "add", "."], check=True)
        subprocess.run([*env_git, "commit", "-q", "-m", "feat: one"], check=True)

        proc = subprocess.run(
            [sys.executable, str(TEMPLATE_HOOK), "push", "feat/x", "0"],
            cwd=work,
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 0, proc.stderr

        # Rewrite history (amend) — a plain push must now fail...
        subprocess.run([*env_git, "commit", "-q", "--amend", "-m", "feat: one v2"], check=True)
        proc = subprocess.run(
            [sys.executable, str(TEMPLATE_HOOK), "push", "feat/x", "0"],
            cwd=work,
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 1

        # ...and --force-with-lease must succeed.
        proc = subprocess.run(
            [sys.executable, str(TEMPLATE_HOOK), "push", "feat/x", "0", "--force-with-lease"],
            cwd=work,
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 0, proc.stderr


class TestFinishBranchGuard:
    """PI-458: `finish` must push the PR's head branch, never whatever is
    checked out — a concurrent branch switch once made it push an unrelated
    branch."""

    def test_finish_refuses_when_current_branch_mismatches_pr_head(self, monkeypatch):
        mod = _load_module(TEMPLATE_HOOK)
        # PR #99's head is feat/PI-99-x, but a different branch is checked out.
        monkeypatch.setattr(mod, "_current_branch", lambda: "chore/PI-50-other")
        monkeypatch.setattr(
            mod,
            "_gh",
            lambda args: (0, "feat/PI-99-x\n") if "headRefName" in args else (0, ""),
        )
        pushed: list = []
        monkeypatch.setattr(mod, "cmd_push", lambda *a, **k: pushed.append(a) or 0)
        monkeypatch.setattr(mod, "cmd_promote", lambda *a, **k: 0)

        rc = mod.cmd_finish(99, None)

        assert rc == 1, "finish must refuse when checked-out branch != PR head"
        assert pushed == [], "finish must NOT push when the branch mismatches"

    def test_finish_refuses_on_detached_head(self, monkeypatch):
        mod = _load_module(TEMPLATE_HOOK)
        monkeypatch.setattr(mod, "_current_branch", lambda: None)
        monkeypatch.setattr(
            mod,
            "_gh",
            lambda args: (0, "feat/PI-99-x\n") if "headRefName" in args else (0, ""),
        )
        pushed: list = []
        monkeypatch.setattr(mod, "cmd_push", lambda *a, **k: pushed.append(a) or 0)

        rc = mod.cmd_finish(99, None)

        assert rc == 1, "finish must refuse when there is no current branch"
        assert pushed == []

    def test_finish_pushes_pr_head_branch_on_match(self, monkeypatch):
        mod = _load_module(TEMPLATE_HOOK)
        monkeypatch.setattr(mod, "_current_branch", lambda: "feat/PI-99-x")
        monkeypatch.setattr(
            mod,
            "_gh",
            lambda args: (0, "feat/PI-99-x\n") if "headRefName" in args else (0, ""),
        )
        pushed: list = []
        monkeypatch.setattr(mod, "cmd_push", lambda branch, *a, **k: pushed.append(branch) or 0)
        monkeypatch.setattr(mod, "cmd_promote", lambda *a, **k: 0)
        monkeypatch.setattr(
            mod.subprocess, "run", lambda *a, **k: types.SimpleNamespace(returncode=0)
        )

        rc = mod.cmd_finish(99, None)

        assert rc == 0
        assert pushed == ["feat/PI-99-x"], "finish must push the PR's head branch by name"


class TestCiGreenStatusContext:
    """`gh pr view --json statusCheckRollup` returns a union of CheckRun and
    StatusContext entries. Classic commit statuses (Vercel/Codecov/legacy CI)
    are StatusContext: they carry `state`, not `status`/`conclusion`. The gate
    must read `state` so a green commit status isn't stuck reporting "still
    running" forever (blocking the merge), and a red one is counted as failing."""

    @staticmethod
    def _rollup(dag, monkeypatch, entries):
        monkeypatch.setattr(
            dag,
            "_gh",
            lambda args: (0, json.dumps({"number": 7, "statusCheckRollup": entries})),
        )

    def test_green_status_context_is_not_pending(self, dag, monkeypatch):
        self._rollup(dag, monkeypatch, [{"context": "vercel", "state": "SUCCESS"}])
        ok, reason = dag.check_ci_green()
        assert ok, reason
        assert "CI green" in reason

    def test_failed_status_context_counts_as_failing(self, dag, monkeypatch):
        self._rollup(dag, monkeypatch, [{"context": "codecov/project", "state": "FAILURE"}])
        ok, reason = dag.check_ci_green()
        assert not ok
        assert "failing" in reason

    def test_pending_status_context_counts_as_pending(self, dag, monkeypatch):
        self._rollup(dag, monkeypatch, [{"context": "deploy", "state": "PENDING"}])
        ok, reason = dag.check_ci_green()
        assert not ok
        assert "still running" in reason

    def test_mixed_green_checkrun_and_status_context(self, dag, monkeypatch):
        self._rollup(
            dag,
            monkeypatch,
            [
                {"name": "test", "status": "COMPLETED", "conclusion": "SUCCESS"},
                {"context": "vercel", "state": "SUCCESS"},
            ],
        )
        ok, reason = dag.check_ci_green()
        assert ok, reason


class TestUpstreamIssueCreate:
    """PI-845: the issue-create rule must not dead-end a report to the scaffolder's own repository.

    create-issue.sh only files issues in THIS project; the direct-create route
    targets ANOTHER repo via -R/--repo, which has no wrapper equivalent — the
    guard now lets it through, while same-repo and flag-less forms stay
    redirected to the wrapper.
    """

    _CREATE = "gh issue " + "create"  # split so this repo's own guard hooks
    # never see the literal phrase in test-file greps of the Bash transcript.

    def _repo_with_origin(self, root: Path, slug: str) -> Path:
        hook = _project_with_hook(root)
        (root / ".agents" / "scripts").mkdir(parents=True, exist_ok=True)
        (root / ".agents" / "scripts" / "create-issue.sh").write_text("#!/bin/sh\n")
        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
        subprocess.run(
            ["git", "remote", "add", "origin", f"https://github.com/{slug}.git"],
            cwd=root,
            check=True,
        )
        return hook

    def test_local_create_still_redirects_to_the_wrapper(self, tmp_path: Path):
        hook = self._repo_with_origin(tmp_path, "me/myproj")
        out = _run_guard_hook(
            hook, {"tool_input": {"command": f'{self._CREATE} --title "t"'}}, cwd=tmp_path
        )
        assert _denied(out)
        assert "create-issue.sh" in _deny_reason(out)

    def test_upstream_repo_flag_is_allowed(self, tmp_path: Path):
        hook = self._repo_with_origin(tmp_path, "me/myproj")
        cmd = f'{self._CREATE} -R other/upstream --title "bug" --body "b"'
        out = _run_guard_hook(hook, {"tool_input": {"command": cmd}}, cwd=tmp_path)
        assert not _denied(out)

    def test_long_repo_flag_with_equals_is_allowed(self, tmp_path: Path):
        hook = self._repo_with_origin(tmp_path, "me/myproj")
        cmd = f'{self._CREATE} --repo=other/upstream --title "bug"'
        out = _run_guard_hook(hook, {"tool_input": {"command": cmd}}, cwd=tmp_path)
        assert not _denied(out)

    def test_explicit_own_repo_flag_still_redirects(self, tmp_path: Path):
        hook = self._repo_with_origin(tmp_path, "me/myproj")
        cmd = f'{self._CREATE} -R me/myproj --title "t"'
        out = _run_guard_hook(hook, {"tool_input": {"command": cmd}}, cwd=tmp_path)
        assert _denied(out)

    def test_host_qualified_own_repo_flag_still_redirects(self, tmp_path: Path):
        # PI-882: gh accepts `--repo [HOST/]OWNER/REPO`. A host-qualified
        # same-repo flag must NOT read as an upstream filing and skip the wrapper.
        hook = self._repo_with_origin(tmp_path, "me/myproj")
        cmd = f'{self._CREATE} -R github.com/me/myproj --title "t"'
        out = _run_guard_hook(hook, {"tool_input": {"command": cmd}}, cwd=tmp_path)
        assert _denied(out)
        assert "create-issue.sh" in _deny_reason(out)

    def test_host_qualified_upstream_repo_flag_is_allowed(self, tmp_path: Path):
        # The host prefix must not break the cross-repo carve-out either.
        hook = self._repo_with_origin(tmp_path, "me/myproj")
        cmd = f'{self._CREATE} --repo=github.com/other/upstream --title "bug"'
        out = _run_guard_hook(hook, {"tool_input": {"command": cmd}}, cwd=tmp_path)
        assert not _denied(out)

    def _repo_with_origin_url(self, root: Path, url: str) -> Path:
        hook = _project_with_hook(root)
        (root / ".agents" / "scripts").mkdir(parents=True, exist_ok=True)
        (root / ".agents" / "scripts" / "create-issue.sh").write_text("#!/bin/sh\n")
        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
        subprocess.run(["git", "remote", "add", "origin", url], cwd=root, check=True)
        return hook

    def test_same_name_repo_on_a_different_host_is_allowed(self, tmp_path: Path):
        # PI-882 review: a GHES project filing to github.com/OWNER/same-name is a
        # genuinely different repo — the explicit, differing host must classify it
        # as upstream even though owner/repo match.
        hook = self._repo_with_origin_url(tmp_path, "https://ghe.example.com/me/myproj.git")
        cmd = f'{self._CREATE} -R github.com/me/myproj --title "bug"'
        out = _run_guard_hook(hook, {"tool_input": {"command": cmd}}, cwd=tmp_path)
        assert not _denied(out)

    def test_own_repo_via_scp_style_origin_still_redirects(self, tmp_path: Path):
        # The host parser must handle scp-like `git@host:owner/repo` origins too.
        hook = self._repo_with_origin_url(tmp_path, "git@github.com:me/myproj.git")
        cmd = f'{self._CREATE} -R github.com/me/myproj --title "t"'
        out = _run_guard_hook(hook, {"tool_input": {"command": cmd}}, cwd=tmp_path)
        assert _denied(out)
