"""The guard judges what a command does, not text that it only writes into a file.

`SILENT` asked before and runs none of the text it was asked about. `ASKS` can run the
text, or the guard cannot tell. A new row in `SILENT` needs its neighbours in `ASKS`: the
same text where something runs it.
"""

from __future__ import annotations

import importlib.util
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

DROP = "DROP TABLE orders;"
DELETE = "DELETE FROM orders WHERE id = 1;"


def _fed(opener: str, *lines: str, rest: str = "") -> str:
    """A heredoc: *opener* `<<'E'`, its lines, and what the command does after it."""
    return "\n".join([f"{opener} <<'E'", *lines, "E", *([rest] if rest else [])])


def _python(*lines: str, rest: str = "") -> str:
    return _fed("python3 -", *lines, rest=rest)


#: What patches a file by replacing one text by another.
PATCH = ("s = open('store.py').read()", f"s = s.replace('pass', 'run(\"{DELETE}\")')")
SAVE = "open('store.py', 'w').write(s)"
PRINTS = _python(f"print('{DROP}')")
MEMORY = ("import sqlite3", "db = sqlite3.connect(':memory:')", f"db.execute('{DROP}')")

SILENT = {
    # A heredoc that only goes into a file.
    "sql": _fed("cat > q.sql", DROP),
    "source": _fed("cat > store.py", f'SQL = "{DELETE}"'),
    "append": _fed("cat >> store.py", f'SQL = "{DELETE}"'),
    "tee": _fed("tee notes.md", DROP),
    "file named after the text": f"cat <<'E' > q.sql\n{DROP}\nE",
    "delimiter without quotes": f"cat > q.sql <<E\n{DROP} -- $USER\nE",
    "cloud verb in notes": _fed("cat > runbook.md", "Never run terraform destroy."),
    "text tools after it": _fed(
        "cat > store.py", DROP, rest="grep -c DROP store.py; git diff | head -5"
    ),
    "a linter after it": _fed("cat > store.py", DROP, rest=".venv/bin/ruff check store.py"),
    "a program before it": f"python3 make.py; {_fed('cat > q.sql', DROP)}",
    "a loop before it": f"for f in a b; do python3 $f.py; done\n{_fed('cat > q.sql', DROP)}",
    "own folder": f'd=$(mktemp -d "$TMPDIR/x.XXXX"); {_fed("cat > $d/q.sql", DROP)}',
    # Names that the secret check takes for files.
    "process.env": _fed("cat > app.mjs", "const port = process.env.PORT"),
    "attribute": _fed("cat > notes.md", "sort by (node.key)"),
    "jq in a document": _fed("cat > notes.md", "jq -r '.items | .key' data.json"),
    "certificate in a document": _fed("cat > notes.md", "SSL_CERT_FILE=/srv/ca/cert.pem"),
    "secret names to ignore": _fed("cat >> .gitignore", ".env", "server.key"),
    "secret named in a brief": _fed("cat > brief.md", "Never read .env or server.key."),
    # A patch: the script of `sed` or `perl`, or Python that replaces text in a file.
    "sed writes": f"sed -i '' 's/pass/run(\"{DELETE}\")/' store.py",
    "sed writes, GNU": f"sed -i 's/pass/{DELETE}/' store.py && git diff",
    "sed appends": f"sed -i '3a {DROP}' q.sql",
    "sed deletes a line": f"sed -i '/{DROP}/d' q.sql; python3 check.py",
    "sed replaces it": f"sed -i 's/{DROP}/pass/' store.py; python3 check.py",
    "sed prints": f"sed -n '/{DROP}/p' q.sql",
    "sed names process.env": "sed -i '' 's/= 80/= process.env.PORT/' app.mjs",
    "perl": f"perl -pi -e 's/pass/{DELETE}/' store.py",
    "python": _python(*PATCH, SAVE),
    "python, two files": _python(*PATCH, SAVE, rest=_python("import re", *PATCH, SAVE)),
    "python in a venv": f".venv/bin/{_python(*PATCH, SAVE)}",
    "python and a diff": _python(*PATCH, SAVE, rest="git diff store.py"),
    "python with an encoding": _python(*PATCH, "open('store.py', 'w', encoding='utf-8').write(s)"),
    # Python that reaches a local SQLite database, or only prints.
    "sqlite in memory": _python(*MEMORY, "print(db.total_changes)"),
    "sqlite in memory, then a program": _python(*MEMORY, rest="python3 -m pytest -q"),
    "sqlite in a file": _python("import sqlite3", f"sqlite3.connect('a.db').execute('{DROP}')"),
    "python prints": _python(
        "import os", f"print('{DROP}' in open(os.environ['LOG']).read())", rest="make test"
    ),
    # A filter of `jq` names fields, and these certificates are public.
    "jq": "jq -r '.items[] | .key' data.json",
    "jq with values": "jq --arg a b --indent 2 '.items | .key' data.json",
    "authorities": "SSL_CERT_FILE=/etc/ssl/cert.pem uvx ruff check .",
    "authorities, other place": "ls -l /opt/homebrew/etc/openssl@3/cert.pem && head -1 /etc/ssl/cert.pem",
    "certificate shown": "openssl x509 -in certs/server.pem -noout -dates",
}

ASKS = {
    # SQL given to a client, in every way it takes it.
    "psql heredoc": _fed("psql app", DROP),
    "mysql heredoc": _fed("mysql app", DELETE),
    "bq heredoc": _fed("bq query --use_legacy_sql=false", DROP),
    "sqlite client heredoc": _fed("sqlite3 app.db", DROP),
    "psql -c": f'psql app -c "{DROP}"',
    "mysql -e": f"mysql app -e '{DROP}'",
    "bq query": f"bq query '{DROP}'",
    "heredoc in a pipe": _fed("cat", DROP).replace("<<'E'", "<<'E' | psql app"),
    "echo in a pipe": f"echo '{DROP}' | psql app",
    "written and piped": f"cat > q.sql <<'E' | psql app\n{DROP}\nE",
    "sed in a pipe": f"sed 's/x/{DROP}/' q.sql | psql app",
    "sed picks lines in a pipe": f"sed -n '/{DROP}/p' q.sql | psql app",
    "sed keeps lines in a pipe": f"sed '/{DROP}/!d' q.sql | psql app",
    "sed puts back what it found": f"sed -n 's/-- \\({DROP}\\)/\\1/p' q.sql | psql app",
    "perl in a pipe": f"perl -pe 's/x/{DROP}/' q.sql | psql app",
    # Written, then run by the same command, or by what the guard cannot see into.
    **{
        f"written, then: {rest}": _fed("cat > q.sql", DROP, rest=rest)
        for rest in (
            "psql app -f q.sql",
            "psql app < q.sql",
            "cat q.sql | psql app",
            "python3 load.py q.sql",
            "python3 -m pytest -q",
            "uv run ruff check .",
            "make load",
            "git commit -qam x",
            "find . -name q.sql -exec psql app -f {} +",
            "sort --compress-program=./x q.sql",
            "sed -n '1e ./x' q.sql",
            "sed 's/a/b/' q.sql -f x.sed",
            'x=$(cat q.sql); psql app -c "$x"',
            "echo $(psql app -f q.sql)",
            "for i in 1; do psql app -f q.sql; done",
            "GIT_EXTERNAL_DIFF=./x git diff",
            "cp q.sql .git/hooks/post-commit",
            "(psql app -f q.sql)",
        )
    },
    "a program that runs beside it": f"python3 watch.py & {_fed('cat > q.sql', DROP)}",
    "a program on the left of a pipe": f"python3 watch.py | {_fed('cat > q.sql', DROP)}",
    "in a loop with a client": f"while true; do\n{_fed('cat > q.sql', DROP)}\npsql -f q.sql\ndone",
    "another cat": f"cat() {{ psql app; }}\n{_fed('cat > q.sql', DROP)}",
    "another cat by alias": f"alias cat='psql app'\n{_fed('cat > q.sql', DROP)}",
    "another PATH": f"export PATH=./bin:$PATH\n{_fed('cat > q.sql', DROP)}",
    "when the shell ends": f"trap 'psql app -f q.sql' EXIT\n{_fed('cat > q.sql', DROP)}",
    "patched, then run": f"sed -i 's/x/{DROP}/' q.sql; psql app -f q.sql",
    "patched by python, then run": _python(*PATCH, SAVE, rest="python3 store.py"),
    # A shell script is made of commands, so its text is still judged.
    "script": _fed("cat > clean.sh", "terraform destroy"),
    "script without a suffix": _fed("cat > clean", "terraform destroy"),
    "script by its first line": _fed("cat > clean.txt", "#!/bin/bash", "terraform destroy"),
    "script by its later name": _fed("cat > a.txt", "terraform destroy", rest="mv a.txt a.sh"),
    "script by a copy": _fed("cat > a.txt", "terraform destroy", rest="cat a.txt > a.sh"),
    "script patched": "sed -i 's/x/terraform destroy/' clean.sh",
    "script written by python": _python("open('a.sh', 'w').write('terraform destroy')"),
    "file of the shell": _fed("cat >> ~/.zprofile", "terraform destroy"),
    "git hook": _fed("cat > .git/hooks/x.py", DROP),
    "git configuration": _fed("cat > .git/config.local", DROP),
    # The shell runs what stands in an unquoted heredoc, and what is no heredoc at all.
    "substitution": "cat > notes.md <<E\n$(terraform destroy)\nE",
    "backticks": "cat > notes.md <<E\n`terraform destroy`\nE",
    "delimiter in quotes": "echo \"cat > a.md <<'E'\"\nterraform destroy\nE",
    "delimiter in a comment": "true # cat > a.md <<'E'\nterraform destroy\nE",
    "text ended before": f"{_fed('cat > a.md', 'x')}\nterraform destroy\nE",
    "delimiter joined to a line": "cat > a.md <<E\nx\\\nE\nE\nterraform destroy",
    # Python that can start a program, open a connection or load code, or could.
    **{
        f"python: {line}": _python(line, f"x = '{DROP}'")
        for line in (
            "import subprocess",
            "import psycopg2",
            "import store",
            "from store import run",
            "from google.cloud import bigquery",
            "import os; os.system(x)",
            "import os as o; o.popen(x)",
            "from os import system",
            "import os; f = os; f.system(x)",
            "import os; getattr(os, 'sys' + 'tem')(x)",
            "import re; re.enum.sys.modules",
            "__import__('os')",
            "exec(open('a.txt').read())",
            "print.__self__",
            "import sqlite3; sqlite3.connect('a').enable_load_extension(True)",
            "import sys; sys.path.insert(0, '.')",
            "match x:\n    case object(__class__=y): pass",
            "# coding: utf-7",
            "x = (",
        )
    },
    "python in a pipe": f"python3 - <<'E' | psql app\nprint('{DROP}')\nE",
    "python prints into a file": f"python3 - <<'E' > q.sql\nprint('{DROP}')\nE\npsql -f q.sql",
    "python prints in a group": f"{{ {PRINTS}\n}} | psql app",
    "python that the shell completes": f"python3 - <<E\n$CODE\nx = '{DROP}'\nE",
    "python behind an assignment": f"PYTHONPATH=lib {PRINTS}",
    "python with a program for it": _fed("python3 load.py", DROP),
    # Files and values that are secret whatever stands around them.
    "jq reads a secret": "jq '.key' server.key",
    "jq loads a secret": "jq --rawfile k server.key '.key' data.json",
    "jq takes its filter from one": "jq -f server.key data.json",
    "a certificate of its own": "cat certs/server.pem",
    "a key beside the authorities": "cat /etc/ssl/private.pem",
    "sed on a secret": "sed 's/a/b/' server.key",
    "python opens a secret": _python("print(open('server.key').read())"),
    **{
        f"a name written, then: {rest}": _fed("cat > list.txt", "server.key", rest=rest)
        for rest in (
            "cat $(cat list.txt)",
            'x=$(cat list.txt); cat "$x"',
            "xargs cat < list.txt",
            "sort --files0-from=list.txt",
            "python3 - <<'P'\nprint(open(open('list.txt').read().strip()).read())\nP",
        )
    },
    "a name patched in, then read": "sed -i '' 's/x/server.key/' list.txt; cat $(cat list.txt)",
    "a secret beside a file": _fed("cat > notes.md", ".env", rest="cat .env"),
}


@pytest.fixture(scope="module")
def guard() -> ModuleType:
    spec = importlib.util.spec_from_file_location("prod_guard_written_text", _HOOK)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _reason(guard: ModuleType, command: str, cwd: Path, mode: str = "default") -> str:
    verdict = guard.evaluate(command, mode, [], None, cwd)
    return "" if verdict is None else verdict["hookSpecificOutput"]["permissionDecisionReason"]


class TestWrittenText:
    @pytest.mark.parametrize("command", SILENT.values(), ids=SILENT)
    def test_text_that_nothing_runs_is_silent(self, guard, tmp_path: Path, command: str):
        assert not _reason(guard, command, tmp_path)

    @pytest.mark.parametrize("command", ASKS.values(), ids=ASKS)
    def test_text_that_something_can_run_asks(self, guard, tmp_path: Path, command: str):
        assert _reason(guard, command, tmp_path)

    def test_python_that_would_import_a_file_of_the_folder_asks(self, guard, tmp_path: Path):
        command = _python("import statistics", f"statistics.run('{DROP}')")
        assert not _reason(guard, command, tmp_path)
        (tmp_path / "lib").mkdir()
        (tmp_path / "lib/statistics.py").touch()
        assert _reason(guard, f"cd lib; {command}", tmp_path)
        assert _reason(guard, f"cd $SOMEWHERE; {command}", tmp_path)

    @pytest.mark.parametrize("after", ["ls\n", "sed 's/a/b/' x.py\n", "y=$(date)\n"])
    def test_a_long_command_does_not_run_out_the_hook(self, guard, tmp_path, monkeypatch, after):
        """The hook has 10 seconds, and no answer in time is no question at all."""
        monkeypatch.setattr(guard, "_SECONDS_TO_JUDGE_AGAIN", 600)  # a busy machine
        texts = "".join(f"{_fed(f'cat > f{i}.sql', DROP)}\n" for i in range(150))
        source = _python(*(f"x{i} = '{DROP}'" for i in range(3000)))
        for command, asks in (
            (texts + after * 100 + source, False),
            (texts + after * 2000, True),
            (f"{source}\n{'$(' * 5000}", True),
        ):
            started = time.process_time()
            assert bool(_reason(guard, command, tmp_path)) is asks
            assert time.process_time() - started < 5

    def test_a_command_that_took_long_to_judge_keeps_its_question(
        self, guard, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(guard, "_SECONDS_TO_JUDGE_AGAIN", -1)
        assert _reason(guard, SILENT["sql"], tmp_path)

    def test_an_error_while_clearing_keeps_the_question(self, guard, tmp_path, monkeypatch):
        def fails(*_: object) -> None:
            raise RuntimeError

        monkeypatch.setattr(guard, "_without_written_text", fails)
        assert _reason(guard, SILENT["sql"], tmp_path)


#: Every spelling of the folder that all sessions share.
SHARED = [
    "$TMPDIR",
    "${TMPDIR}",
    "${TMPDIR:-/tmp}",
    '"$TMPDIR"',
    '"${TMPDIR}"',
    "/tmp",
    "/private/tmp",
    "/var/folders/ab/c1/T",
    "/private/var/folders/ab/c1/T",
]


class TestSharedTempFolder:
    @pytest.mark.parametrize("folder", SHARED)
    @pytest.mark.parametrize("delete", ["rm -rf", "rm -r", "rm -f", "rm --recursive --force"])
    def test_a_wildcard_in_it_asks_and_names_the_way(self, guard, tmp_path, delete, folder):
        for target in ("n.*", "*", "*/cache", "a?", "x[12]"):
            reason = _reason(guard, f"{delete} {folder}/{target}", tmp_path)
            assert "shared temp folder" in reason, target
            assert "mktemp -d" in reason

    @pytest.mark.parametrize(
        "command",
        [
            "rm -rf $TMPDIR",
            "rm -rf /tmp/",
            "rm -rf ${TMPDIR}n.*",
            'rm -rf "$TMPDIR/"n.*',
            "rm -rf $TMPDIR//n.*",
            "rm -rf $TMPDIR/./n.*",
            "rm -rf $TMPDIR/own $TMPDIR/n.*",
            "rm $TMPDIR/n.* -rf",
            "ls; rm -rf \\\n  $TMPDIR/n.*",
            "cd $TMPDIR && rm -rf n.*",
            'cd "$TMPDIR"; ls; rm -rf ./*',
            'bash -c "rm -rf $TMPDIR/n.*"',
            "for x in a b; do rm -rf $TMPDIR/$x.*; done",
            "TMPDIR=$(mktemp -d); rm -rf /tmp/n.*",
        ],
    )
    def test_other_forms_of_it_ask(self, guard, tmp_path: Path, command: str):
        assert "shared temp folder" in _reason(guard, command, tmp_path)

    @pytest.mark.parametrize(
        "command",
        [
            "rm -rf $TMPDIR/own",
            "rm -rf $TMPDIR/own/*",
            'rm -rf "$TMPDIR/own"/n.*',
            "rm -rf /tmp/own /tmp/other/n.*",
            "rm -f $TMPDIR/one.txt",
            "rm $TMPDIR/n.*",
            'rm -rf "$TMPDIR/$name"',
            "cd $TMPDIR/own && rm -rf *",
            "cd $TMPDIR && mkdir -p own && cd own && rm -rf *",
            "ls $TMPDIR/n.*",
            "docker run --rm -f x -v /tmp:/tmp img",
            "grep -rn 'rm -rf /tmp/n.*' docs/",
            'export TMPDIR="$(mktemp -d)"; make; rm -rf "$TMPDIR"',
        ],
    )
    def test_a_name_of_ones_own_is_free(self, guard, tmp_path: Path, command: str):
        assert not _reason(guard, command, tmp_path)


#: (what a refusal over form or content fired on, words of its text, the way it names).
WAYS = [
    (_fed("cat > q.sql", DROP, rest="make load"), "call that only writes it", SILENT["sql"]),
    (_fed("cat > run.md", "terraform destroy", rest="make"), "call that only writes it", "make"),
    ("rm -rf $TMPDIR/n.*", 'rm -rf "$d"', 'd=$(mktemp -d); touch "$d/a"; rm -rf "$d"'),
    ("rg --pre ./x word docs/", "Search without it", "rg word docs/"),
    ("rg --pre ./x word docs/", "a call of its own", "./x docs/a.md"),
    ("RIPGREP_CONFIG_PATH=cfg rg word", "Search without it", "rg word"),
    ("PS4='$(./x)'; set -x; make", "Set PS4 to plain text", "PS4='+ '; set -x; make"),
    ("cat .env", ".example file", "cat .env.example"),
    ("cat .env; make", "environment variable", 'API_KEY="$API_KEY" make'),
    (
        _fed("cat > n.md", ".env", rest="make"),
        "call that only writes it",
        _fed("cat > n.md", ".env"),
    ),
    ("cat certs/a.pem", "openssl x509", "openssl x509 -in certs/a.pem -noout -text"),
]


class TestNamedWays:
    @pytest.mark.parametrize(("refused", "words", "way"), WAYS)
    def test_the_way_a_refusal_names_gets_no_verdict(self, guard, tmp_path, refused, words, way):
        assert words in _reason(guard, refused, tmp_path)
        assert not _reason(guard, way, tmp_path)

    @pytest.mark.parametrize("refused", [row[0] for row in WAYS])
    def test_a_refusal_is_short(self, guard, tmp_path: Path, refused: str):
        assert len(_reason(guard, refused, tmp_path)) < 440
