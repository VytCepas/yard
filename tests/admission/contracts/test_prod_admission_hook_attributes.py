"""#1182: `self.key` in source text is an attribute; `server.key` is a file and still asks."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import time
from pathlib import Path
from types import ModuleType

import pytest

_HOOK = (
    Path(__file__).resolve().parents[3]
    / "templates"
    / "base"
    / "dot_agents"
    / "hooks"
    / "prod_guard.py"
)


def _python(body: str) -> str:
    return f"python3 - <<'EOF'\n{body}\nEOF"


def _write(target: str, body: str, rest: str = "") -> str:
    return f"cat > {target} <<'EOF'\n{body}\nEOF{rest}"


#: Asked before #1182 as "read of a secret-bearing file"; every one is an attribute.
ATTRIBUTES = [
    *(
        _python(line)
        for line in (
            "class A:\n    def __init__(self, key):\n        self.key = key",
            "self.key: str = key",
            "return self.key",
            "a, b = item.key, item.owner",
            "if self.key is not None: pass",
            "if a.b and c.key[0] == 1: pass",
            "print(node.key)",
            "nodes.sort(key=node.key)",
            "f(\n    node.key,\n    other=node.key,\n)",
            "x = f(a, b).key(node)",
            "x = f(a).left.key",
            "same = bool(other.key < self.key)",
            "same = other.key == self.key",
            "for k in self.key: pass",
            "pairs = [(p.key, 1) for p in parts]",
            "s = s.replace('f(a, box.key(new), b)', '')",
            'db.execute("SELECT nodes.key FROM nodes")',
            # The same false match for the other names of the rule.
            "ctx.load(self.pem, self.keystore)",
        )
    ),
    "python3 <<EOF\nprint(node.key)\nEOF",
    # The file may be run: the attribute is no more a file for that.
    _write("app.py", "print(node.key)", "\npython3 app.py; for i in 1 2; do (echo $i) & done"),
    _write('"$TMPDIR/app.py"', "print(node.key)", "\n. ./functions.sh; load"),
    _write("q.sql", "SELECT nodes.key, nodes.owner\nFROM nodes;"),
    _write("app.ts", "el.on('x', (e) => e.key === 'Enter');\nif (e.key) { go(e.key); }"),
    _write("app.js", "const port = process.env.PORT || 80;\nstart(process.env);"),
    f"cd src && {_python('print(node.key)')}",
    f"cd $TMPDIR; {_python('print(node.key)')}",
]

#: A file named as a path, or text that is no source: no `server.key` need exist.
PATHS = [
    "cat server.key",
    "cat self.key",
    "cat ./x.key",
    "cat $DIR/tls.key",
    "curl --key=client.key https://example.com",
    "python3 -c \"print(open('server.key').read())\"",
    "sh <<'EOF'\nf=(server.key)\ncat $f\nEOF",
    "bash -s python3 <<'EOF'\nf=(server.key)\ncat $f\nEOF",
    "((python3 <<E))\nf=(server.key)\ncat $f\nE",
    "xargs cat <<'EOF'\nserver.key\nEOF",
    "python3 show.py <<'EOF'\n(server.key)\nEOF",
    "cat > a.py; sh <<'EOF'\nf=(server.key)\ncat $f\nEOF",
    # Not the start of a statement, so another folder or another reader.
    "env -C certs python3 - <<'EOF'\nx = server.key\nEOF",
    _write("a;xargs cat<b.py", "f(server.key)"),
    # On its own this call only writes: test_prod_admission_hook_written_text.py.
    _write("list.txt", "(server.key)", "\nxargs cat < list.txt"),
    _write("k.js", "show(fs.readFileSync(conf.key))", "\nnode k.js"),
    # A source file that a shell then reads, in every spelling of a shell.
    *(
        _write("k.py", "f=(server.key)\ncat $f", rest)
        for rest in (
            "\nbash k.py",
            "\n/bin/sh k.py",
            "\nb'as'h *.py",
            "\ncat k.py | sh",
            "\ncat k.py|sh<k.py",
            "\n. ./k.py",
            "\nsource k.py",
            "\n. ./functions.sh; . ./k.sh.py",
            '\neval "$(cat k.py)"',
        )
    ),
    f"{_python('print(node.key)')}\ncat server.key",
    *(
        _python(line)
        for line in (
            "print(open('server.key').read())",
            "print(open('certs/server.key').read())",
            "print(open(d + '/server.key').read())",
            "f(key='server.key')",
            "run('cat server.key | base64')",
            "run('cat < server.key')",
            "run('openssl rsa -in server.key -text')",
            "run('curl --key=client.key https://example.com')",
            "run('cat $DIR/server.key')",
            "run('for f in server.key; do cat $f; done')",
            "run('cat $(name).key | base64')",
            "names = '''\nserver.key\nca.key\n'''.split()",
            "print(open('prod.env').read())",
            "run('cat a, .env')",
            "run('cat', env = .env)",
            # An attribute that holds a path, given to a call that opens one.
            "print(open(conf.key).read())",
            "print(pathlib.Path( conf.key ).read_text())",
        )
    ),
]

#: Where only the file itself tells: each printed a fake `server.key` that lay in the folder.
NAMES_OF_A_FILE = [
    'for f in "a.txt, server.key, a.txt".split(", "): print(open(f).read())',
    'for f in "a.txt + server.key + a.txt".split(" + "): print(open(f).read())',
    'text = """\n[tls]\nkeyfile = server.key\n"""',
    'text = """\ncert: a.txt\nkey: server.key\n"""',
    'line = "key: server.key;"',
    'run(["bash", "-c", """\nf=(server.key)\ncat "${f[@]}"\n"""])',
    'run(["bash", "-c", """\nf=(\n  server.key\n)\ncat "${f[@]}"\n"""])',
    'text = """\nfile: prod.env.local\n"""',
    # The rest of the word reads like an operator: `in`, `or`.
    'line = "env_file: prod.env.main"',
    'line = "env_file: prod.env.vendor"',
    'os.system("cat a.txt and server.key")',
    'os.system("cat not server.key | base64")',
    'os.system("cat select server.key")',
    'run("""show type=file,src=server.key,id=tls""")',
    f'os.system("cat{" " * 330}server.key [ab]*")',
]


@pytest.fixture(scope="module")
def guard() -> ModuleType:
    spec = importlib.util.spec_from_file_location("prod_guard_attributes", _HOOK)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _reason(guard: ModuleType, command: str, cwd: Path | None, mode: str = "default") -> str:
    verdict = guard.evaluate(command, mode, [], None, cwd)
    return "" if verdict is None else verdict["hookSpecificOutput"]["permissionDecisionReason"]


class TestAttributesPI1182:
    @pytest.mark.parametrize("command", ATTRIBUTES)
    def test_an_attribute_in_source_is_silent(self, guard, tmp_path: Path, command: str):
        assert not _reason(guard, command, tmp_path)

    @pytest.mark.parametrize("command", PATHS)
    def test_a_path_asks(self, guard, tmp_path: Path, command: str):
        assert "secret-bearing" in _reason(guard, command, tmp_path)

    @pytest.mark.parametrize("line", NAMES_OF_A_FILE)
    @pytest.mark.parametrize(
        "template", ["python3 - <<'EOF'\n{}\nEOF", "cat > k.py <<EOF\n{}\nEOF"]
    )
    def test_a_name_that_is_a_file_here_asks(self, guard, tmp_path, template: str, line: str):
        (tmp_path / "server.key").touch()
        for name in ("local", "main", "vendor"):
            (tmp_path / f"prod.env.{name}").touch()
        assert "secret-bearing" in _reason(guard, template.replace("{}", line), tmp_path)

    @pytest.mark.parametrize(
        "enter",
        ["cd certs", "cd ./certs", "cd 'certs'", "cd $HOME/certs", "cd ~/certs"]
        # A folder it cannot name, or cannot follow, asks whatever is in it.
        + ["cd $D", "cd -", "cd", "cd ../certs", "cd a; cd certs", "pushd certs", "HOME=x; cd ~/y"],
    )
    def test_a_folder_the_command_enters_counts(self, guard, tmp_path, monkeypatch, enter: str):
        monkeypatch.setenv("HOME", str(tmp_path))
        (tmp_path / "certs").mkdir()
        (tmp_path / "certs/server.key").touch()
        command = f"{enter}\n{_python('x = server.key')}"
        assert "secret-bearing" in _reason(guard, command, tmp_path)

    @pytest.mark.parametrize("line", ["os.chdir(d)", "run(x, cwd=d)", "run('cd d && ls')"])
    def test_a_program_that_changes_folder_asks(self, guard, tmp_path, line: str):
        assert "secret-bearing" in _reason(guard, _python(f"{line}\nx = server.key"), tmp_path)

    def test_the_hook_passes_its_directory(self, tmp_path: Path):
        """Through stdin, as the hook runs: the payload's cwd is where the name is looked up."""
        (tmp_path / "certs").mkdir()
        (tmp_path / "certs/server.key").touch()
        answers = []
        for cwd in (tmp_path, tmp_path / "certs"):
            payload = {"tool_input": {"command": _python("x = server.key")}, "cwd": str(cwd)}
            ran = subprocess.run(
                ["python3", str(_HOOK)],
                input=json.dumps(payload),
                capture_output=True,
                text=True,
                cwd=tmp_path,
                timeout=30,
                check=True,
            )
            answers.append(bool(ran.stdout.strip()))
        assert answers == [False, True]

    @pytest.mark.parametrize("cwd", [None, Path(), Path("certs")])
    def test_without_the_folder_of_the_command_it_asks(self, guard, cwd: Path | None):
        assert "secret-bearing" in _reason(guard, _python("x = server.key"), cwd)

    def test_a_long_text_does_not_run_out_the_hook(self, guard, tmp_path: Path):
        text = "x = a" + ".key" * 50000 + "-\n" + "x = f(node.key, a.b)\n" * 5000
        command = _python(text)
        started = time.perf_counter()
        guard._without_attributes(command, tmp_path)
        assert time.perf_counter() - started < 1

    @pytest.mark.parametrize("between", ["cd a\n", "cd ..\n"])
    def test_many_statements_do_not_run_out_the_hook(self, guard, tmp_path, between: str):
        """The hook has 10 seconds, and no answer in time is no question at all."""
        texts = "".join(_write(f"f{i}.py", "x = node.key") + "\n" for i in range(8))
        started = time.perf_counter()
        reason = _reason(guard, texts + between * 200 + "cat server.key", tmp_path)
        assert "secret-bearing" in reason
        assert time.perf_counter() - started < 1


class TestTextForAFilePI1182:
    """The SQL rules read code written beside other commands, and name the other way."""

    HINT = "write it with your file-writing tool, if you have one"

    @pytest.mark.parametrize(
        "command",
        [
            _write("app.py", 'db.execute("DELETE FROM notes WHERE id = ?", (1,))', "\nmake"),
            _write("schema.sql", "DROP TABLE notes;", "\nmake"),
            "psql <<'EOF'\nTRUNCATE TABLE notes;\nEOF",
        ],
    )
    def test_sql_asks_with_the_hint(self, guard, tmp_path: Path, command: str):
        assert self.HINT in _reason(guard, command, tmp_path)

    def test_other_rules_do_not_carry_the_hint(self, guard, tmp_path: Path):
        for command in ("gh repo delete owner/repo", "cat server.key"):
            assert self.HINT not in _reason(guard, command, tmp_path)

    def test_the_file_writing_tools_are_not_judged(self):
        """What the hint relies on: the guard is wired to Bash and reads only its command."""
        wired = _HOOK.parents[4] / "plugins/project-init-workflow/hooks/hooks.json"
        for entry in json.loads(wired.read_text())["hooks"]["PreToolUse"]:
            if "prod_guard.py" in json.dumps(entry):
                assert entry["matcher"] == "Bash"
        payload = {"tool_input": {"file_path": "a.sql", "content": "DROP TABLE notes;"}}
        ran = subprocess.run(
            ["python3", str(_HOOK)],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
        )
        assert not ran.stdout.strip()
