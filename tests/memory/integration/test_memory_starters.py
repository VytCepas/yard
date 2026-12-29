from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from project_init.scaffold import scaffold
from tests.helpers import make_variables, memory_preset


class TestMemoryStarterFiles:
    @pytest.fixture(autouse=True)
    def _scaffold(self, tmp_target: Path):
        self.target = tmp_target
        preset = memory_preset("obsidian-only")
        variables = make_variables(memory_stack="obsidian-only")
        scaffold(tmp_target, preset, variables)

    def test_project_context_exists(self):
        assert (self.target / ".agents" / "memory" / "project-context.md").is_file()

    def test_user_rules_is_an_empty_table_with_its_rule_above_it(self):
        text = (self.target / ".agents" / "memory" / "user-rules.md").read_text()
        head, _, table = text.partition("| they said | since | holds for |\n")
        assert table == "|---|---|---|\n", (
            "a new project has no row yet, and an example would be read as one"
        )
        assert "Add the row before the work it came with" in head

    def test_every_session_is_given_the_table(self):
        # Claude Code expands a bare `@path` line; every other agent reads AGENTS.md.
        assert (
            "@.agents/memory/user-rules.md" in (self.target / "CLAUDE.md").read_text().splitlines()
        )
        for page in ("AGENTS.md", ".agents/project-init.md"):
            assert "memory/user-rules.md" in (self.target / page).read_text(), page

    def test_schema_exists(self):
        assert (self.target / ".agents" / "memory" / "schema.md").is_file()

    def test_schema_defines_all_types(self):
        content = (self.target / ".agents" / "memory" / "schema.md").read_text()
        for t in ("user", "feedback", "project", "reference"):
            assert t in content

    def test_starter_files_have_valid_frontmatter(self):
        fm_re = re.compile(r"^---\n(.*?)\n---", re.DOTALL)
        for name in ("project-context.md", "user-rules.md"):
            content = (self.target / ".agents" / "memory" / name).read_text()
            match = fm_re.match(content)
            assert match, f"{name}: no YAML frontmatter"
            fm = match.group(1)
            for field in ("name:", "description:", "type:"):
                assert field in fm, f"{name}: missing {field}"

    def test_starter_types_are_valid(self):
        fm_re = re.compile(r"^---\n(.*?)\n---", re.DOTALL)
        valid_types = {"user", "feedback", "project", "reference"}
        for name in ("project-context.md", "user-rules.md"):
            content = (self.target / ".agents" / "memory" / name).read_text()
            match = fm_re.match(content)
            type_line = [line for line in match.group(1).splitlines() if line.startswith("type:")]
            assert type_line, f"{name}: no type field"
            type_val = type_line[0].split(":", 1)[1].strip()
            assert type_val in valid_types, f"{name}: invalid type '{type_val}'"

    def test_memory_index_references_all_starters(self):
        content = (self.target / ".agents" / "memory" / "MEMORY.md").read_text()
        assert "project-context.md" in content
        assert "user-rules.md" in content

    def test_project_context_renders_project_name(self):
        content = (self.target / ".agents" / "memory" / "project-context.md").read_text()
        assert "my-project" in content
        assert "{{project_name}}" not in content

    def test_readme_references_schema(self):
        content = (self.target / ".agents" / "memory" / "README.md").read_text()
        assert "schema.md" in content


class TestVaultStarterContent:
    @pytest.fixture(autouse=True)
    def _scaffold(self, tmp_target: Path):
        self.target = tmp_target
        preset = memory_preset("obsidian-only")
        variables = make_variables(memory_stack="obsidian-only")
        scaffold(tmp_target, preset, variables)

    def test_log_md_exists(self):
        assert (self.target / ".agents" / "vault" / "log.md").is_file()

    def test_log_md_has_header(self):
        content = (self.target / ".agents" / "vault" / "log.md").read_text()
        assert "Operational Log" in content

    def test_adr_000_exists(self):
        adr = self.target / ".agents" / "vault" / "decisions" / "project-setup.md"
        assert adr.is_file()

    def test_adr_000_renders_variables(self):
        content = (self.target / ".agents" / "vault" / "decisions" / "project-setup.md").read_text()
        assert "{{created_date}}" not in content
        assert "{{memory_stack}}" not in content
        assert "obsidian-only" in content

    def test_templater_templates_exist(self):
        templates = self.target / ".agents" / "vault" / "templates"
        for name in ("decision.md", "session-note.md", "knowledge-note.md", "design-note.md"):
            assert (templates / name).is_file(), f"missing template: {name}"

    def test_design_readme_states_folder_per_diagram_convention(self):
        """PI-683: the vault design/ README must not contradict the diagram
        skill. Assert every load-bearing part of the convention so the README
        can't silently drop the folder-per-diagram rule, the .mmd/.svg pair,
        the re-render rule, or the commit-both rule (PR #753 review).
        """
        raw = (self.target / ".agents" / "vault" / "design" / "README.md").read_text()
        readme = " ".join(raw.split())  # collapse line wraps so phrases match
        assert "folder each" in readme  # one folder per diagram
        assert "`.mmd` source" in readme  # source of record
        assert "`.svg`" in readme  # the rendered picture, named as the skill does
        assert "re-rendered on every source change" in readme  # never stale
        assert "both are committed" in readme  # source AND render ship

    def test_templater_templates_use_tp_syntax(self):
        templates = self.target / ".agents" / "vault" / "templates"
        for name in ("decision.md", "session-note.md", "knowledge-note.md", "design-note.md"):
            content = (templates / name).read_text()
            assert "tp." in content, f"{name}: should use Templater tp. syntax"

    def test_templater_templates_no_scaffold_placeholders(self):
        placeholder_re = re.compile(r"(?<!\$)\{\{[^}]+\}\}")
        templates = self.target / ".agents" / "vault" / "templates"
        for name in ("decision.md", "session-note.md", "knowledge-note.md", "design-note.md"):
            content = (templates / name).read_text()
            matches = placeholder_re.findall(content)
            assert not matches, f"{name}: scaffold placeholders found: {matches}"


class TestObsidianConfig:
    @pytest.fixture(autouse=True)
    def _scaffold(self, tmp_target: Path):
        self.target = tmp_target
        preset = memory_preset("obsidian-only")
        variables = make_variables(memory_stack="obsidian-only")
        scaffold(tmp_target, preset, variables)

    def test_obsidian_dir_exists(self):
        assert (self.target / ".agents" / "vault" / ".obsidian").is_dir()

    def test_app_json_exists(self):
        f = self.target / ".agents" / "vault" / ".obsidian" / "app.json"
        assert f.is_file()
        import json

        data = json.loads(f.read_text())
        assert data["useMarkdownLinks"] is False

    def test_core_plugins_json_exists(self):
        f = self.target / ".agents" / "vault" / ".obsidian" / "core-plugins.json"
        assert f.is_file()
        import json

        plugins = json.loads(f.read_text())
        assert "backlink" in plugins
        assert "graph" in plugins

    def test_community_plugins_json_exists(self):
        f = self.target / ".agents" / "vault" / ".obsidian" / "community-plugins.json"
        assert f.is_file()
        import json

        plugins = json.loads(f.read_text())
        assert "templater-obsidian" in plugins

    def test_obsidian_readme_exists(self):
        assert (self.target / ".agents" / "vault" / ".obsidian" / "README.md").is_file()

    def test_dot_rename_applied_to_obsidian(self):
        assert not (self.target / ".agents" / "vault" / "dot_obsidian").exists()


class TestLintMemoryScript:
    @pytest.fixture(autouse=True)
    def _scaffold(self, tmp_target: Path):
        self.target = tmp_target
        preset = memory_preset("obsidian-only")
        variables = make_variables(memory_stack="obsidian-only")
        scaffold(tmp_target, preset, variables)

    def test_lint_script_exists(self):
        script = self.target / ".agents" / "scripts" / "lint-memory.sh"
        assert script.is_file()

    def test_lint_script_is_executable(self):
        script = self.target / ".agents" / "scripts" / "lint-memory.sh"
        assert script.stat().st_mode & 0o111

    def test_lint_passes_on_clean_scaffold(self):
        # Initialize a git repo so git rev-parse works
        subprocess.run(["git", "init", str(self.target)], capture_output=True, check=True)
        script = self.target / ".agents" / "scripts" / "lint-memory.sh"
        result = subprocess.run(
            ["bash", str(script)],
            cwd=str(self.target),
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, f"lint failed: {result.stderr}"

    def test_lint_fails_on_missing_index_entry(self):
        subprocess.run(["git", "init", str(self.target)], capture_output=True, check=True)
        # Remove a file from the index but keep the file
        index = self.target / ".agents" / "memory" / "MEMORY.md"
        rows = index.read_text().splitlines(keepends=True)
        index.write_text("".join(r for r in rows if "(project-context.md)" not in r))

        script = self.target / ".agents" / "scripts" / "lint-memory.sh"
        result = subprocess.run(
            ["bash", str(script)],
            cwd=str(self.target),
            capture_output=True,
            text=True,
        )
        assert result.returncode == 1
        assert "project-context.md: not listed" in result.stderr

    def test_an_index_from_before_the_table_owes_it_no_line(self):
        subprocess.run(["git", "init", str(self.target)], capture_output=True, check=True)
        index = self.target / ".agents" / "memory" / "MEMORY.md"
        rows = index.read_text().splitlines(keepends=True)
        index.write_text("".join(r for r in rows if "(user-rules.md)" not in r))
        lint = ["bash", str(self.target / ".agents" / "scripts" / "lint-memory.sh")]
        result = subprocess.run(lint, cwd=str(self.target), capture_output=True, text=True)
        assert result.returncode == 0, result.stderr

    def test_lint_fails_on_stale_index_reference(self):
        subprocess.run(["git", "init", str(self.target)], capture_output=True, check=True)
        # Delete a memory file but leave its index entry
        (self.target / ".agents" / "memory" / "project-context.md").unlink()

        script = self.target / ".agents" / "scripts" / "lint-memory.sh"
        result = subprocess.run(
            ["bash", str(script)],
            cwd=str(self.target),
            capture_output=True,
            text=True,
        )
        assert result.returncode == 1
        assert "project-context.md" in result.stderr

    def test_orphan_check_matches_wikilinks_exactly(self):
        """The orphan-note report must match note names to wikilink targets as
        exact fixed strings, not unanchored regexes: a metacharacter name must
        not misfire, and a name that is a substring of another's link must not
        count as linked."""
        subprocess.run(["git", "init", str(self.target)], capture_output=True, check=True)
        vault = self.target / ".agents" / "vault"
        # Metachar name, linked by another note — a regex match would error or
        # mismatch and wrongly flag it as an orphan.
        (vault / "plan(v2).md").write_text("# plan v2\n")
        (vault / "roadmap.md").write_text("See [[plan(v2)]].\n")
        # Substring trap: nothing links to `foo`, but `[[foobar]]` exists — a
        # substring match would wrongly treat `foo` as linked.
        (vault / "foo.md").write_text("# foo\n")
        (vault / "bar.md").write_text("Link to [[foobar]].\n")
        (vault / "foobar.md").write_text("# foobar\n")

        script = self.target / ".agents" / "scripts" / "lint-memory.sh"
        result = subprocess.run(
            ["bash", str(script)], cwd=str(self.target), capture_output=True, text=True
        )
        # Orphan reporting is warn-only — it never fails the lint.
        assert result.returncode == 0, result.stderr
        assert "plan(v2).md: no inbound wikilinks" not in result.stderr, (
            "a metacharacter note name linked by another note is not an orphan"
        )
        assert "foo.md: no inbound wikilinks" in result.stderr, (
            "`foo` is an orphan — being a substring of [[foobar]] must not count as a link"
        )

    def test_lint_warns_on_dangling_path_reference(self):
        """A fact naming a `path/like.ext` that doesn't exist warns but does NOT
        fail (#497, ADR-024 staleness): deterministic, advisory."""
        subprocess.run(["git", "init", str(self.target)], capture_output=True, check=True)
        mem = self.target / ".agents" / "memory"
        (mem / "probe.md").write_text(
            "---\nname: probe\ndescription: p\ntype: reference\n---\n"
            "See `src/gone.py` for details. `schema.md` and prose are not flagged.\n",
            encoding="utf-8",
        )
        index = mem / "MEMORY.md"
        index.write_text(
            index.read_text(encoding="utf-8") + "- [probe](probe.md) — p\n", encoding="utf-8"
        )

        script = self.target / ".agents" / "scripts" / "lint-memory.sh"
        result = subprocess.run(
            ["bash", str(script)], cwd=str(self.target), capture_output=True, text=True
        )
        assert result.returncode == 0  # advisory, not a failure
        assert "src/gone.py" in result.stderr
        # bare names / prose words must not trip the path heuristic
        assert "prose" not in result.stderr

    def test_lint_has_no_early_exit_grep_pipe(self):
        """`cmd | grep -q` under `set -o pipefail` is a race: grep exits on its first
        match, SIGPIPEs the writer, and the match reads as a failure. It made the
        starter lint fail ~1% of runs under load (`missing required field 'name'`).
        Pin the whole script, since the race is not reproducible on demand."""
        script = self.target / ".agents" / "scripts" / "lint-memory.sh"
        offenders = [
            line.strip()
            for line in script.read_text(encoding="utf-8").splitlines()
            if re.search(r"\|\s*grep\s+-\w*[ql]", line) and not line.lstrip().startswith("#")
        ]
        assert not offenders, offenders

    def test_lint_warns_on_stale_files_when_configured(self):
        """LINT_MEMORY_STALE_DAYS flags committed facts older than the cutoff —
        deterministic git-age staleness (#497). A future cutoff flags everything."""
        subprocess.run(["git", "init", str(self.target)], capture_output=True, check=True)
        subprocess.run(
            ["git", "-C", str(self.target), "add", "-A"], capture_output=True, check=True
        )
        subprocess.run(
            [
                "git",
                "-C",
                str(self.target),
                "-c",
                "user.email=t@t",
                "-c",
                "user.name=t",
                "commit",
                "-qm",
                "seed",
            ],
            capture_output=True,
            check=True,
        )
        script = self.target / ".agents" / "scripts" / "lint-memory.sh"
        result = subprocess.run(
            ["bash", str(script)],
            cwd=str(self.target),
            capture_output=True,
            text=True,
            env={**__import__("os").environ, "LINT_MEMORY_STALE_DAYS": "-1"},
        )
        assert result.returncode == 0
        assert "review for staleness" in result.stderr


class TestAutoTierStarters:
    """Tier-0 `auto` (#497): flat agent-memory files, NO Obsidian vault."""

    @pytest.fixture(autouse=True)
    def _scaffold(self, tmp_target: Path):
        self.target = tmp_target
        preset = memory_preset("auto")
        variables = make_variables(memory_stack="auto")
        scaffold(tmp_target, preset, variables)

    def test_memory_dir_present(self):
        assert (self.target / ".agents" / "memory" / "schema.md").is_file()
        assert (self.target / ".agents" / "memory" / "MEMORY.md").is_file()

    def test_no_vault(self):
        assert not (self.target / ".agents" / "vault").exists()

    def test_lint_script_present(self):
        assert (self.target / ".agents" / "scripts" / "lint-memory.sh").is_file()

    def test_lint_passes_clean(self):
        subprocess.run(["git", "init", str(self.target)], capture_output=True, check=True)
        script = self.target / ".agents" / "scripts" / "lint-memory.sh"
        result = subprocess.run(
            ["bash", str(script)], cwd=str(self.target), capture_output=True, text=True
        )
        assert result.returncode == 0, f"lint failed: {result.stderr}"
