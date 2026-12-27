"""Lint-on-edit also speaks after an edit made through the shell.

Each row is a command that has just written (or not written) a file. The hook is
fired only when the shipped PostToolUse matcher names the tool, so the wiring is
under test together with the script.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[3]
_FALLBACK_HOOKS = _REPO_ROOT / "templates" / "fallback" / "dot_agents" / "hooks"
_BASE_HOOKS = _REPO_ROOT / "templates" / "base" / "dot_agents" / "hooks"
_PLUGIN_HOOKS = _REPO_ROOT / "plugins" / "project-init-workflow" / "hooks"
_FAULT = "print(missing)\n"

pytestmark = pytest.mark.skipif(not shutil.which("ruff"), reason="Needs ruff on PATH")


def _matchers() -> list[str]:
    """The lint hook's matcher in the plugin wiring and in the rendered-settings source."""
    plugin = json.loads((_PLUGIN_HOOKS / "hooks.json").read_text())["hooks"]["PostToolUse"]
    found = [g["matcher"] for g in plugin if "post-edit-lint" in json.dumps(g)]
    template = (_REPO_ROOT / "templates/base/dot_agents/settings.json.tmpl").read_text()
    post = template[template.index('"PostToolUse"') :]
    head = post[: post.index("post-edit-lint")]
    found.append(re.findall(r'"matcher": "([^"]+)"', head)[-1])
    return found


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    hooks = root / ".agents" / "hooks"
    hooks.mkdir(parents=True)
    shutil.copy(_FALLBACK_HOOKS / "post-edit-lint.sh", hooks)
    shutil.copy(_BASE_HOOKS / "python-resolve.sh", hooks)
    (root / "pkg").mkdir()
    (root / ".gitignore").write_text("ignored/\n.agents/tmp/\n")
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    return root


def _fire(root: Path, tool: str, tool_input: dict, **extra: object) -> str:
    """The context the wired hook adds for one tool call; '' when it stays silent."""
    if not all(re.fullmatch(m, tool) for m in _matchers()):
        return ""
    payload = {"tool_name": tool, "cwd": str(root), "tool_input": tool_input, **extra}
    result = subprocess.run(
        ["bash", str(root / ".agents" / "hooks" / "post-edit-lint.sh")],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        cwd=root,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    if not result.stdout.strip():
        return ""
    return json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]


def _write(path: Path, text: str = _FAULT) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


_WRITES = {
    "heredoc": "cat > mod.py <<'EOF'\nprint(missing)\nEOF",
    "heredoc-append-quoted": 'cat <<EOF >>"mod.py"\nprint(missing)\nEOF',
    "sed-bsd": "sed -i '' 's/ok/missing/' mod.py",
    "sed-gnu": "sed -i 's/ok/missing/' mod.py",
    "sed-suffix": "sed -E -i.bak 's/ok/missing/' mod.py && rm mod.py.bak",
    "tee": "echo 'print(missing)' | tee mod.py >/dev/null",
    "redirect": "printf 'print(missing)\\n' >mod.py",
    "python-c": "python3 -c \"open('mod.py', 'w').write('print(missing)\\n')\"",
    "python-heredoc": (
        "python3 - <<'EOF'\nfrom pathlib import Path\np = Path('mod.py')\n"
        "p.write_text(p.read_text().replace('ok', 'missing'))\nEOF"
    ),
    "uv-python": 'uv run python -c \'from pathlib import Path; Path("mod.py").write_text("x")\'',
}


def test_file_tool_baseline(project: Path):
    target = _write(project / "mod.py")
    context = _fire(project, "Write", {"file_path": str(target)})
    assert "F821" in context


@pytest.mark.parametrize("command", _WRITES.values(), ids=_WRITES.keys())
def test_shell_write_gets_the_file_tools_message(project: Path, command: str):
    target = _write(project / "mod.py")
    by_tool = _fire(project, "Write", {"file_path": str(target)})
    by_shell = _fire(project, "Bash", {"command": command})
    assert "F821" in by_tool
    assert by_shell == by_tool


@pytest.mark.parametrize("name", ["heredoc", "tee", "redirect", "python-c", "python-heredoc"])
def test_command_really_run_is_seen(project: Path, name: str):
    _write(project / "mod.py", "print(ok)\n")
    command = _WRITES[name]
    subprocess.run(["bash", "-c", command], cwd=project, check=True, capture_output=True)
    assert "F821" in _fire(project, "Bash", {"command": command})


def test_sed_really_run_is_seen(project: Path):
    _write(project / "mod.py", "print(ok)\n")
    subprocess.run(["bash", "-c", _WRITES["sed-suffix"]], cwd=project, check=True)
    assert "F821" in _fire(project, "Bash", {"command": _WRITES["sed-suffix"]})


@pytest.mark.parametrize(
    "command",
    [
        "# don't lose this\necho 'print(missing)' > mod.py",
        "echo 'print(missing)' > mod.py # it's the module",
        "echo \"$#\" 'a # b' > mod.py",
    ],
    ids=["line", "trailing", "no-comment"],
)
def test_an_apostrophe_in_a_comment_hides_no_write(project: Path, command: str):
    _write(project / "mod.py")
    assert "F821" in _fire(project, "Bash", {"command": command})


def test_cd_then_relative_path(project: Path):
    _write(project / "pkg" / "mod.py")
    command = "cd pkg && sed -i 's/ok/missing/' mod.py"
    assert "pkg/mod.py" in _fire(project, "Bash", {"command": command})


_SILENT = {
    "ls": "ls -l",
    "read": "cat mod.py 2>/dev/null",
    "grep-to-text": "grep -n missing mod.py > hits.txt",
    "name-in-text": "echo 'mod.py' >> notes.md",
    "name-in-heredoc-body": "cat > notes.md <<'EOF'\nrun: tee mod.py > mod.py\nEOF",
    "sed-without-i": "sed -n '1p' mod.py",
    "python-reads": "python3 -c \"print(open('mod.py').read())\"",
    "comment": "true # > mod.py",
    "quoted-redirect": "echo 'a > mod.py'",
    "glob": "sed -i 's/ok/missing/' *.py",
    "unbalanced": "echo 'oops > mod.py",
}


@pytest.mark.parametrize("command", _SILENT.values(), ids=_SILENT.keys())
def test_command_that_writes_no_named_file_is_silent(project: Path, command: str):
    _write(project / "mod.py")
    assert _fire(project, "Bash", {"command": command}) == ""


@pytest.mark.parametrize(
    "rel", ["../outside.py", "ignored/mod.py", ".agents/tmp/scratch.py", "notes.txt"]
)
def test_write_outside_the_linted_set_is_silent(project: Path, rel: str):
    _write(project / rel)
    assert _fire(project, "Bash", {"command": f"echo x > {rel}"}) == ""


def test_untouched_file_is_silent_unless_the_call_was_long(project: Path):
    target = _write(project / "mod.py")
    then = time.time() - 60
    os.utime(target, (then, then))
    command = {"command": "echo x > mod.py"}
    assert _fire(project, "Bash", command) == ""
    assert "F821" in _fire(project, "Bash", command, duration_ms=90_000)


def test_files_are_capped_and_the_cap_is_named(project: Path):
    names = [f"m{i}.py" for i in range(7)]
    for name in names:
        _write(project / name)
    context = _fire(project, "Bash", {"command": f"echo x | tee {' '.join(names)}"})
    assert context.count("Lint errors in") == 5
    assert "Capped at 5 files: 2 more" in context
