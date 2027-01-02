"""What the guard refuses names a way that it lets through, and what it no longer asks about.

Text in a command is judged with the command: nothing here clears it by guessing what runs.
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
    "authorities": "SSL_CERT_FILE=/etc/ssl/cert.pem uvx ruff check .",
    "authorities, exported": "export SSL_CERT_FILE=/private/etc/ssl/cert.pem; make",
    "authorities, as an option": "curl --cacert /etc/ssl/cert.pem https://example.com",
    "certificate shown": "openssl x509 -in certs/server.pem -noout -dates",
    "left out of a copy": "git archive HEAD | tar -x -C out --exclude '.env*'",
    "left out, one word": "tar -cf a.tar --exclude=.env --exclude='*.pem' src",
    "left out of a search": "grep -rn needle --exclude='.env*' --exclude-dir=secrets/live .",
    "left out of a sync": "rsync -a src/ --exclude .env --exclude server.key dst/",
    "left out, behind a plain flag": "rsync -av --exclude '.env*' src/ dst/",
    "left out, behind another": "tar -czf a.tgz --exclude=node_modules --exclude .env .",
    "left out, old style": "tar x --exclude .env",
    "left out, behind the pattern": "grep -rn KEY --exclude server.key .",
    "left out, behind its value": "grep -e KEY --exclude .env -r .",
    "field of a JSON file": "jq -r '.hooks | to_entries[] | .key as $e | .value' settings.json",
}

ASKS = (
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
    'openssl x509 -in "$(head -$((1+1)) server.key)"',
    "openssl x509 -in `cat server.key`",
    # Left out is only what the option names, and only where the tool reads it as that option.
    "tar -cf - --exclude '*.log' .env",
    "tar -cf - src --exclude x .env",
    "tar -xf a.tar --exclude-from .env",
    "tar -C --exclude .env -cf - .",
    "tar cf --exclude .env",
    "tar czf --exclude .env src",
    "tar -czf --exclude .env src",
    "rsync -e --exclude .env dst/",
    "rsync --files-from --exclude .env dst/",
    "grep x -e --exclude .env",
    "grep x -- --exclude .env",
    "grep x -- --exclude=a .env",
    "cat --exclude .env",
    "rsync -a --exclude= .env dst/",
    # The program of `jq` names fields; its files are files, and so is a program read from one.
    "jq . server.key",
    "jq -r .key server.pem",
    "jq -Rr . .env",
    "jq -n --rawfile k server.key '$k'",
    "jq -nf .env",
    "jq --from-file .env a.json",
)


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


class TestCertificates:
    @pytest.mark.parametrize("command", SILENT.values(), ids=SILENT)
    def test_a_public_one_is_no_secret(self, guard, tmp_path: Path, command: str):
        assert not _reason(guard, command, tmp_path)

    @pytest.mark.parametrize("command", ASKS)
    def test_any_other_asks(self, guard, tmp_path: Path, command: str):
        assert _reason(guard, command, tmp_path)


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
            "(cd $TMPDIR && rm -rf n.*)",
            "x=$(cd /tmp; rm -rf n.*)",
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
            "(cd /tmp && ls); rm -f *.log",
            "docker exec web rm -rf /tmp/cache-*",
            "docker run --rm img sh -c 'rm -rf /tmp/*'",
            "ssh host 'rm -rf /tmp/build-*'",
            _fed("python3 -", "print('rm -rf /tmp/*')"),
            "docker run --rm -f x -v /tmp:/tmp img",
            "grep -rn 'rm -rf /tmp/n.*' docs/",
            'export TMPDIR="$(mktemp -d)"; make; rm -rf "$TMPDIR"',
            "TMPDIR=$(mktemp -d /tmp/x.XXXX) && export TMPDIR && rm -rf $TMPDIR/*",
            'd=$(mktemp -d)\nexport TMPDIR="$d"\nrm -rf ${TMPDIR}/*',
        ],
    )
    def test_a_name_of_ones_own_is_free(self, guard, tmp_path: Path, command: str):
        assert not _reason(guard, command, tmp_path)


#: (what a refusal over form or content fired on, words of its text, the way it names). The file
#: tool, the way for text, does not pass here at all: this hook reads shell commands only.
WAYS = [
    (_fed("cat > q.sql", DROP), "file-writing tool", ""),
    (_fed("cat > run.md", VERB), "file-writing tool", ""),
    (_fed("cat > n.md", ".env"), "file-writing tool", ""),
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


#: One command per kind of stop: a rule, a secret file, a shared folder, a hidden program, a text.
STOPPED = [
    *(VERB, "cat .env", "rm -rf $TMPDIR/n.*", "rg --pre ./x word docs/"),
    _fed("cat > n.md", ".env"),
]


class TestNobodyIsKeptWaiting:
    @pytest.mark.parametrize("command", STOPPED)
    @pytest.mark.parametrize(
        ("mode", "decision"),
        [
            *(("default", "ask"), ("plan", "ask"), ("acceptEdits", "ask")),
            *(("auto", "deny"), ("bypassPermissions", "deny")),
        ],
    )
    def test_only_a_mode_with_a_person_asks(self, guard, tmp_path, mode, decision, command):
        """In auto mode a question of a hook holds the session, with no limit, until somebody comes."""
        verdict = guard.evaluate(command, mode, [], None, tmp_path)["hookSpecificOutput"]
        assert verdict["permissionDecision"] == decision
        assert verdict["permissionDecisionReason"] == _reason(guard, command, tmp_path)


#: Every shape that the checks of this file read: 100 KB of it at n = 1000.
LONG = {
    "slashes": lambda n: f"rm -rf $TMPDIR{'/' * 100 * n}x",
    "dots": lambda n: f"rm -rf /tmp{'/.' * 50 * n}x",
    "rm words": lambda n: "rm " * 33 * n,
    "rm targets": lambda n: "rm -rf " + "/tmp/a " * 14 * n,
    "rm options": lambda n: f"rm -{'r' * 100 * n}!",
    "block words": lambda n: "do " * 33 * n,
    "cd words": lambda n: "cd /tmp;" * 12 * n,
    "open variables": lambda n: "rm -rf " + "${TMPDIR:-" * 10 * n,
    "mktemp words": lambda n: "TMPDIR=$(mktemp -d" + " a" * 50 * n,
    "openssl": lambda n: "openssl x509 " + "-in a.pem " * 10 * n,
    "certificates": lambda n: "cat " + "/etc/ssl/cert.pem " * 5 * n,
    "exclusions": lambda n: "tar -c " + "a --exclude .env " * 6 * n,
    "exclusions, one word": lambda n: "tar -c " + "--exclude=.env " * 6 * n,
    "jq options": lambda n: "jq " + "-r " * 33 * n,
}


class TestLongCommands:
    @pytest.mark.parametrize("command", LONG.values(), ids=LONG)
    def test_the_time_grows_no_faster_than_the_command(self, guard, tmp_path, monkeypatch, command):
        """The hook has 10 seconds, and no answer in time is no question at all."""
        monkeypatch.setattr(guard, "DENY_RULES", [])  # their time is not what this measures
        monkeypatch.setattr(guard, "_search_runs_program", lambda *_: None)
        monkeypatch.setattr(guard, "_exposes_secret", lambda *_: None)

        def seconds(text: str) -> float:
            started = time.process_time()
            guard.evaluate(text, "default", [], None, tmp_path)
            guard._statement_exposes(text.split())
            return time.process_time() - started

        # Two lengths on one machine, because a limit in seconds measures the machine (#1232):
        # 8 times the text takes 8 times as long, and 64 times where the time is quadratic.
        rounds = [(seconds(command(125)), seconds(command(1000))) for _ in range(3)]
        short, long = (min(times) for times in zip(*rounds, strict=True))
        assert long < 24 * short
        assert short < 1  # a cost that every command pays, which the comparison cannot see
        assert long < 10
