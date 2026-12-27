"""The guard judges what a command does, not text that a command only writes into a file.

`SILENT` asked before and runs nothing of what it was asked about. `ASKS` can run it or read
it, or the guard cannot tell: a new row in `SILENT` needs its neighbours there.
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
VERB = "terraform destroy"


def _fed(opener: str, *lines: str, rest: str = "") -> str:
    """A heredoc: *opener* `<<'E'`, its lines, and what the command does after it."""
    return "\n".join([f"{opener} <<'E'", *lines, "E", *([rest] if rest else [])])


SILENT = {
    # A command that is nothing but heredocs into files.
    "sql": _fed("cat > q.sql", DROP),
    "source": _fed("cat >store.py", f'SQL = "{DROP}"', "", "#!/bin/sh"),
    "append": _fed("cat >> src/store.py", DROP),
    "file after the text": f"cat <<'E' > q.sql\n{DROP}\nE\n",
    "double quotes": f'cat > "q.sql" << "END_1"\n{DROP}\nEND_1',
    "tee": _fed("tee -a notes.md", VERB),
    "tee, no output": _fed("tee notes.md > /dev/null", VERB),
    "own folder": _fed("mkdir -p $TMPDIR/own && cd $TMPDIR/own && cat > q.sql", DROP),
    "folder on its own line": _fed("mkdir -p docs\ncd docs\n\ncat > '$HOME/a.md'", VERB),
    "two files": _fed("cat > a.sql", DROP, rest=_fed("cat > ${HOME}/b.md", VERB, " E", "E ")),
    "text like a command": _fed("cat > a.md", DROP, "rm -rf /tmp/*", "$(x) `y` <<'F'", "F"),
    "names of secrets": _fed("cat > brief.md", "Never read .env or server.key."),
    "names to ignore": _fed("cat >> .gitignore", ".env", "server.key"),
    "process.env": _fed("cat > app.mjs", "const port = process.env.PORT"),
    # A filter of `jq` names fields.
    "jq": "jq '.items[] | .key' data.json",
    "jq with options": "jq -rc -s --arg a b '{k: .key}' $HOME/data.json 2>/dev/null | head -3",
    "jq in a string": "jq -r 'to_entries[] | \"\\(.key): \\(.value)\"' data.json",
    "jq with a function": "cat data.json | jq 'map(.key)'; jq '.env' package.json",
    # Certificates that are public, and what shows only a certificate.
    "authorities": "SSL_CERT_FILE=/etc/ssl/cert.pem uvx ruff check .",
    "authorities, exported": "export SSL_CERT_FILE=/private/etc/ssl/cert.pem; make",
    "certificate shown": "openssl x509 -in certs/server.pem -noout -dates",
    # A name that a copy or a search leaves out is not read.
    "left out of a copy": "rsync -avz --exclude '.env*' --exclude server.key --exclude=\".env*\" src/ out/",
    "left out of an archive": "tar -cf - --exclude .env . | wc -c; tar czf a.tgz --exclude=.env src",
    "left out of a search": "grep -rn --exclude=.env --exclude server.key TODO src",
}

ASKS = {
    # Left out once, and read all the same.
    "left out, then copied": "rsync -a --exclude .env .env out/",
    "left out, one of several": "rsync -a --exclude .env* src/ out/",
    "left out, one of a list": "rsync -a --exclude .env{,.local} out/",
    "left out by a variable": 'rsync -a --exclude "$X .env" out/',
    "a value, not an option": "rsync -e --exclude .env out/",
    "a value of the first": "rsync --exclude --exclude .env out/",
    "a file after --": "grep -n -- TODO --exclude .env",
    "another tool": "cat --exclude .env",
    "the list in a file": "tar --exclude-from .env -cf a.tar src",
    # Anything beside the heredocs, wherever it stands.
    **{
        f"after it: {rest}": _fed("cat > q.sql", DROP, rest=rest)
        for rest in ("psql -f q.sql", "ls", "# done", "E", "\\", "cat q.sql | psql app", ")")
    },
    **{
        f"in its line: {opener}": opener.replace("HERE", "<<'E'") + f"\n{DROP}\nE"
        for opener in (
            "cat > q.sql HERE | psql app",
            "cat > q.sql HERE; psql -f q.sql",
            "cat > q.sql HERE &",
            "cat > q.sql HERE && psql -f q.sql",
            "cat > q.sql HERE \\",
            "cat > q.sql HERE # psql",
            "cat > q.sql > r.sql HERE",
            "cat > q.sql HERE HERE",
            "cat >| q.sql HERE",
            "cat - > q.sql HERE",
            "cat 2> q.sql HERE",
            "cat > >(psql) HERE",
            "cat > q\\.sql HERE",
            "cat > $(psql).sql HERE",
            "cat > q*.sql HERE",
            "cat > {q,r}.sql HERE",
            "cat > $FILE.sql HERE",
            "cat > q.sql HERE'F'",
            "cat > q.sql <HERE",
            "tee q.sql HERE | psql app",
            "tee -i q.sql HERE",
            "tee q.sql r.sql HERE",
            "psql app HERE",
            "sudo cat > q.sql HERE",
            "A=1 cat > q.sql HERE",
            "ls && cat > q.sql HERE",
            "ls; cat > q.sql HERE",
            "ls\ncat > q.sql HERE",
            "cat() { psql; }\ncat > q.sql HERE",
            "mkdir -p a; cat > q.sql HERE",
            "mkdir -p $(psql) && cat > q.sql HERE",
            "cd a b && cat > q.sql HERE",
            "cd a || cat > q.sql HERE",
            "{ cat > q.sql HERE",
            "if cat > q.sql HERE",
        )
    },
    # Text that the shell expands, or that ends somewhere else.
    "no quotes": f"cat > a.md <<E\n$({VERB})\nE",
    "no quotes, plain text": f"cat > q.sql <<E\n{DROP}\nE",
    "a backslash for quotes": f"cat > q.sql <<\\E\n{DROP}\nE",
    "tabs": f"cat > q.sql <<-'E'\n{DROP}\n\tE",
    "ends early": _fed("cat > a.md", "x", "E", VERB),
    "never ends": f"cat > q.sql <<'E'\n{DROP}\nE ",
    "carriage return": f"cat > a.md <<'E'\r\nx\nE\n{VERB}\nE\r",
    "another delimiter": f"cat > a.md <<'E.F'\n{DROP}\nE.F",
    "in quotes": f"echo \"\ncat > a.md <<'E'\n\"\n{VERB}\nE",
    # What runs as a script or is obeyed by its name, and a file that is secret itself.
    **{
        f"file: {name}": _fed(f"cat > {name}", VERB)
        for name in (
            *("clean.sh", "CLEAN.SH", "clean", "bin/clean", "Makefile", "~/.zprofile", ".envrc"),
            *("$HOME/.bashrc", ".git/hooks/a.py", ".git/config.x", "~/.gitconfig.local"),
            *("~/.config/git/a.b", ".venv/a.py", "/dev/fd/1.x", "secrets/a.md", "docs/"),
        )
    },
    "script by its first line": _fed("cat > clean.txt", "#!/bin/bash", VERB),
    "git folder": _fed("cd .git && cat > config.worktree", VERB),
    "git folder, two steps": _fed("cd ~/.config\ncd git\ncat > a.b", VERB),
    "second file is a script": _fed("cat > a.md", "x", rest=_fed("cat > a.sh", VERB)),
    # Programs and patches, whose text runs or goes into what runs.
    "python": _fed("python3 -", f"print('{DROP}')"),
    "sed": f"sed -i 's/pass/{DROP}/' store.py",
    "psql": _fed("psql app", DROP),
    "psql -c": f'psql app -c "{DROP}"',
    "echo in a pipe": f"echo '{DROP}' | psql app",
    # `jq` that reads a file, or whose words are not certain to be a filter.
    **{
        f"jq: {command}": command
        for command in (
            "jq '.key' server.key",
            "jq '.a' .env",
            "jq '.key' < server.key",
            "jq -f server.key data.json",
            "jq -rf server.key data.json",
            "jq '.key' data.json -f prog",
            "jq '.key' $x data.json",
            "jq '.key' {-f,prog}",
            "jq --rawfile k server.key '.key' data.json",
            "jq --arg k server.key '.a' data.json",
            "jq --args '.key' a",
            "jq -L lib '.key' data.json",
            "jq .env{,.local}",
            "jq '.env'{,.local}",
            "jq 'server.key' data.json",
            "jq 'import \"a\" as $a; .key' data.json",
            "jq '.key | input_filename' data.json",
            "jq -nr '(\".env\")' | xargs cat",
            "cat $(jq -nr '[\".env\"][]')",
            'jq -r \'. | "\\(.a | f(".env"))"\' data.json',
            "cat jq '.env'",
            "cat >& jq '.env'",
            "cat 'x jq '.env' y'",
            "f=(jq '.env'); cat $f",
            "f=(\njq '.env'\n); cat $f",
            "./jq '.env'",
            "PATH=.:$PATH jq '.env'",
            "export PATH=.:$PATH; jq '.env'",
            "alias jq=cat\njq '.env'",
            "function jq { cat $1; }\njq '.env'",
            "xargs jq '.env'",
        )
    },
    # A certificate that is not known to be public, or a word that names more.
    **{
        f"certificate: {command}": command
        for command in (
            "cat certs/server.pem",
            "cat /etc/ssl/private.pem",
            "cat /etc/ssl/cert.pem.key",
            "cat {/etc/ssl/cert.pem,server.key}",
            "cat /etc/ssl/cert.pem server.key",
            "cat ./etc/ssl/cert.pem",
            "cat /srv/etc/ssl/cert.pem",
            "openssl x509 -in cert.pem -out server.key",
            "openssl x509 -in <(cat server.key)",
            "openssl x509 -in cert.pem -signkey server.key",
            "openssl x509 -in cert.pem; cat server.key",
            "openssl rsa -in server.key -text",
            "./openssl x509 -in server.key",
        )
    },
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
    def test_what_nothing_runs_or_reads_is_silent(self, guard, tmp_path: Path, command: str):
        assert not _reason(guard, command, tmp_path)

    @pytest.mark.parametrize("command", ASKS.values(), ids=ASKS)
    def test_what_something_can_run_or_read_asks(self, guard, tmp_path: Path, command: str):
        assert _reason(guard, command, tmp_path)

    def test_the_folder_of_the_session_counts(self, guard, tmp_path: Path):
        assert _reason(guard, _fed("cat > config.worktree", VERB), tmp_path / ".git")


#: Every spelling of the folder that all sessions share; the last two are `$TMPDIR` itself.
SHARED = [
    *("$TMPDIR", "${TMPDIR}", "${TMPDIR:-/tmp}", "${TMPDIR%/}", '"$TMPDIR"', '"${TMPDIR}"'),
    *("/tmp", "/private/tmp", "/var/folders/ab/c1/T", "/private/var/folders/ab/c1/T"),
    *("/tmp/user-1", "/private/tmp/user-1"),
]


class TestSharedTempFolder:
    @pytest.fixture(autouse=True)
    def _folder_of_the_user(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("TMPDIR", "/tmp/user-1/")

    @pytest.mark.parametrize("folder", SHARED)
    @pytest.mark.parametrize("delete", ["rm -rf", "rm -R", "rm -f", "rm --recursive --force"])
    def test_a_wildcard_in_it_asks_and_names_the_way(self, guard, tmp_path, delete, folder):
        for target in ("n.*", "*", "*/cache", "a?", "x[12]", "", ".", "own/../n.*", "/" * 40 + "*"):
            reason = _reason(guard, f"{delete} {folder}/{target}", tmp_path)
            assert "shared temp folder" in reason, target
            assert "mktemp -d" in reason

    @pytest.mark.parametrize(
        "command",
        [
            "rm -rf $TMPDIR",
            "rm -rf ${TMPDIR}n.*",
            'rm -rf "$TMPDIR/"n.*',
            "rm -rf /tmp/user*",
            "rm -rf $TMPDIR/own $TMPDIR/n.*",
            "rm $TMPDIR/n.* -rf",
            "ls; rm -rf \\\n  $TMPDIR/n.*",
            "sudo /bin/rm -rf -- /tmp/n.*",
            "cd $TMPDIR && rm -rf n.*",
            'cd "$TMPDIR"; ls; rm -rf ./*',
            "cd /tmp || exit; rm -rf n.*",
            "cd /tmp || exit 1\nrm -rf n.*",
            "if cd -P /tmp; then rm -rf *; fi",
            'bash -c "rm -rf $TMPDIR/n.*"',
            "for x in a b; do rm -rf $TMPDIR/$x.*; done",
            # The folder is not one's own: another one, or the name was not set by then.
            "TMPDIR=$(mktemp -d); rm -rf /tmp/n.*",
            "TMPDIR=$(mktemp -d); rm -rf $TMPDIR/../n.*",
            "TMPDIR=$(mktemp -d); rm -rf ${TMPDIR%/*}/n.*",
            "TMPDIR=$(mktemp -d); cd /tmp; rm -rf n.*",
            "TMPDIR=$(mktemp -d); TMPDIR=/tmp; rm -rf $TMPDIR/*",
            "TMPDIR=$(mktemp -d); unset TMPDIR; rm -rf $TMPDIR/*",
            "TMPDIR=$(mktemp -d) make; rm -rf $TMPDIR/*",
            "TMPDIR=$(mktemp -d) & rm -rf $TMPDIR/*",
            "TMPDIR=$(mktemp -d; echo /tmp); rm -rf $TMPDIR/*",
            "TMPDIR=$(mktemp); rm -rf $TMPDIR/*",
            "TMPDIR=$d; rm -rf $TMPDIR/*",
            "d=/tmp; TMPDIR=$d; rm -rf $TMPDIR/*",
            "d=$(mktemp -d); TMPDIR=$e; rm -rf $TMPDIR/*",
            "false && TMPDIR=$(mktemp -d); rm -rf $TMPDIR/*",
            "# TMPDIR=$(mktemp -d)\nrm -rf $TMPDIR/*",
            "rm -rf $TMPDIR/*; TMPDIR=$(mktemp -d)",
        ],
    )
    def test_other_forms_of_it_ask(self, guard, tmp_path: Path, command: str):
        assert "shared temp folder" in _reason(guard, command, tmp_path)

    def test_it_asks_in_a_session_that_stands_in_the_folder(self, guard, tmp_path: Path):
        assert _reason(guard, "rm -rf n.*", Path("/private/tmp"))
        assert not _reason(guard, "cd own && rm -rf n.*", Path("/private/tmp"))

    @pytest.mark.parametrize(
        "command",
        [
            "rm -rf $TMPDIR/own",
            "rm -rf $TMPDIR/own/*",
            'rm -rf "$TMPDIR/own"/n.*',
            "rm -rf $TMPDIR/private/*",
            "rm -rf /tmp/own /tmp/other/n.*",
            "rm -rf /tmp/user-1/own/*",
            "rm -f $TMPDIR/one.txt",
            "rm $TMPDIR/n.*",
            'rm -rf "$TMPDIR/$name"',
            "rm -rf $TMPDIR_OWN/*",
            "rm -rf build/* dist",
            "cd $TMPDIR/own && rm -rf *",
            "cd $TMPDIR && mkdir -p own && cd own && rm -rf *",
            "cd $TMPDIR; rm -rf own/*",
            "ls $TMPDIR/n.*",
            "docker run --rm -f x -v /tmp:/tmp img",
            "grep -rn 'rm -rf /tmp/n.*' docs/",
            'export TMPDIR="$(mktemp -d)"; make; rm -rf "$TMPDIR"',
            "TMPDIR=$(mktemp -d /tmp/x.XXXX) && export TMPDIR && rm -rf $TMPDIR/*",
            'd=$(mktemp -d)\nexport TMPDIR="$d"\nrm -rf ${TMPDIR}/*',
        ],
    )
    def test_a_name_of_ones_own_is_free(self, guard, tmp_path: Path, command: str):
        assert not _reason(guard, command, tmp_path)


#: (what a refusal over form or content fired on, words of its text, the way it names).
WAYS = [
    (_fed("cat > q.sql", DROP, rest="make"), "only `cat > FILE <<'END'`", SILENT["sql"]),
    (_fed("cat > run.md", VERB, rest="make"), "only `cat > FILE <<'END'`", SILENT["tee"]),
    (
        _fed("cat > n.md", ".env", rest="make"),
        "only `cat > FILE <<'END'`",
        _fed("cat > n.md", ".env"),
    ),
    ("rm -rf $TMPDIR/n.*", 'rm -rf "$d"', 'd=$(mktemp -d); touch "$d/a"; rm -rf "$d"'),
    ("rg --pre ./x word docs/", "Run that program directly", "./x docs/a.md"),
    ("RIPGREP_CONFIG_PATH=cfg rg word", "Run that program directly", "./x docs/a.md"),
    ("PS4='$(./x)'; set -x; make", "Drop the substitution", "PS4='+ '; set -x; make"),
    ("cat .env", ".example file", "cat .env.example"),
    ("cat .env; make", "environment variable", 'API_KEY="$API_KEY" make'),
    ("cat certs/a.pem", "openssl x509 -in FILE", "openssl x509 -in certs/a.pem -noout -text"),
]


class TestNamedWays:
    @pytest.mark.parametrize(("refused", "words", "way"), WAYS)
    def test_the_way_a_refusal_names_gets_no_verdict(self, guard, tmp_path, refused, words, way):
        assert words in _reason(guard, refused, tmp_path)
        assert not _reason(guard, way, tmp_path)


#: 100 KB of every shape that the checks of this file read.
LONG = {
    "text": _fed("cat > q.sql", *["DROP TABLE a;"] * 7000),
    "many files": "\n".join(_fed(f"cat > {i}.sql", "x") for i in range(4500)),
    "many folders": "cd a &&" * 14000,
    "many openers": "cat > a.sql <<'E'\n" * 5500,
    "a long name": f"cat > {'a/' * 50000} <<'E'\nx\nE",
    "slashes": f"rm -rf $TMPDIR{'/' * 100000}x",
    "dots": f"rm -rf /tmp{'/.' * 50000}x",
    "rm words": "rm " * 33000,
    "rm targets": "rm -rf " + "/tmp/a " * 14000,
    "rm options": f"rm -{'r' * 100000}!",
    "block words": "do " * 33000,
    "cd words": "cd /tmp;" * 12500,
    "open variables": "rm -rf " + "${TMPDIR:-" * 10000,
    "mktemp words": "TMPDIR=$(mktemp -d" + " a" * 50000,
    "jq calls": "jq '.a' b;" * 10000,
    "jq filter": f"jq '{'.a,' * 33000}' b",
    "jq interpolations": f"""jq '."{chr(92)}({"a" * 100000}"' b""",
    "openssl": "openssl x509 " + "-in a.pem " * 10000,
    "certificates": "cat " + "/etc/ssl/cert.pem " * 5500,
}


class TestLongCommands:
    @pytest.mark.parametrize("command", LONG.values(), ids=LONG)
    def test_a_long_command_takes_no_time(self, guard, tmp_path, monkeypatch, command: str):
        """The hook has 10 seconds, and no answer in time is no question at all."""
        monkeypatch.setattr(guard, "DENY_RULES", [])  # their time is not what this measures
        monkeypatch.setattr(guard, "_search_runs_program", lambda *_: None)
        monkeypatch.setattr(guard, "_exposes_secret", lambda *_: None)
        started = time.process_time()
        guard.evaluate(command, "default", [], None, tmp_path)
        guard._statement_exposes(command.split())
        assert time.process_time() - started < 0.5
