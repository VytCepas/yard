"""Secret and sandbox defaults of a new project (yard#1188).

Templates are rendered in memory with the scaffolder's own renderer and only the file
under test is written, so these also run where a sandbox refuses a full scaffold.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from project_init.scaffold import _render
from tests.helpers import make_variables

_BASE = Path(__file__).resolve().parents[3] / "templates" / "base"
_LANGUAGES = ("python", "node", "go", "rust")


def _text(rel: str, language: str = "python", **extra: str) -> str:
    flags = {name: "true" if name == language else "" for name in _LANGUAGES}
    flags["iac_enabled"] = "true"
    variables = make_variables(language=language, **{**flags, **extra})
    return _render((_BASE / rel).read_text(encoding="utf-8"), variables)


def _glob(pattern: str) -> re.Pattern[str]:
    """Path glob: ``**/`` spans any depth (also none), ``*`` stays inside one segment."""
    out = re.escape(pattern)
    out = out.replace(r"\*\*/", "(?:.*/)?").replace(r"\*\*", ".*").replace(r"\*", "[^/]*")
    return re.compile(out + r"\Z")


_DEPTHS = ("", "a/", "a/b/c/")


def _settings(language: str = "python", **extra: str) -> dict:
    return json.loads(_text("dot_agents/settings.json.tmpl", language, **extra))


def _read_denies(settings: dict) -> list[str]:
    rules = settings["permissions"]["deny"]
    return [r[5:-1] for r in rules if r.startswith("Read(")]


_MODES = [{}, {"plugin_mode": "", "no_plugin": "true", "lifecycle": ""}]


@pytest.mark.parametrize("mode", _MODES, ids=["plugin", "no-plugin"])
@pytest.mark.parametrize("language", (*_LANGUAGES, "none"))
def test_settings_ship_a_strict_sandbox(language: str, mode: dict[str, str]):
    sandbox = _settings(language, **mode)["sandbox"]
    assert sandbox["enabled"] is True
    assert sandbox["allowUnsandboxedCommands"] is False
    # Where the sandbox cannot start, commands must still run.
    assert "failIfUnavailable" not in sandbox
    assert "./.env.example" in sandbox["filesystem"]["allowRead"]
    assert "./**/.env.example" in sandbox["filesystem"]["allowRead"]


@pytest.mark.parametrize("mode", _MODES, ids=["plugin", "no-plugin"])
@pytest.mark.parametrize(
    ("language", "caches"),
    [
        ("python", ["~/.cache/uv"]),
        ("node", ["~/.bun/install/cache"]),
        ("go", ["~/go/pkg/mod", "~/.cache/go-build", "~/Library/Caches/go-build"]),
        ("rust", ["~/.cargo/registry", "~/.cargo/git"]),
        ("none", []),
    ],
)
def test_sandbox_writes_only_the_package_cache(
    language: str, caches: list[str], mode: dict[str, str]
):
    assert _settings(language, **mode)["sandbox"]["filesystem"]["allowWrite"] == caches


def test_read_denies_cover_terraform_state():
    assert {"**/*.tfstate", "**/*.tfstate.*"} <= set(_read_denies(_settings()))


def test_read_denies_cover_env_variants_and_leave_the_example_readable():
    """A denied tracked file shows as deleted to git inside the sandbox."""
    patterns = [_glob(p) for p in _read_denies(_settings()) if not p.startswith("~/")]
    variants = ("local", "development", "dev", "test", "testing", "ci", "preview", "qa", "uat")
    variants += ("stage", "staging", "prod", "production", "docker", "secret", "secrets")
    for depth in _DEPTHS:
        for name in (".env", *(f".env.{v}" for v in variants), ".env.test.local"):
            assert any(p.match(depth + name) for p in patterns), depth + name
        assert not any(p.match(depth + ".env.example") for p in patterns)


def test_read_denies_hide_no_file_the_scaffold_ships():
    patterns = [_glob(p) for p in _read_denies(_settings()) if not p.startswith("~/")]
    hidden = []
    for source in _BASE.rglob("*"):
        parts = [p.replace("dot_", ".", 1) for p in source.relative_to(_BASE).parts]
        rel = "/".join(parts).removesuffix(".tmpl")
        if source.is_file() and any(p.match(rel) for p in patterns):
            hidden.append(rel)
    assert hidden == []


def test_gitleaks_allowlist_is_anchored_and_limited_to_the_manifest_line():
    config = (_BASE / "dot_gitleaks.toml").read_text(encoding="utf-8")
    assert r"""'''^\.agents/config\.yaml$'''""" in config
    assert 'condition = "AND"' in config
    assert 'regexTarget = "line"' in config
    # Without a target rule gitleaks skips the whole file on the path alone.
    assert 'targetRules = ["generic-api-key"]' in config


_needs_gitleaks = pytest.mark.skipif(
    shutil.which("gitleaks") is None, reason="gitleaks is not installed"
)


def _fake_value(seed: str) -> str:
    """A secret-shaped value that exists only at run time."""
    return hashlib.sha256(seed.encode()).hexdigest()


def _manifest(*extra_keys: str) -> str:
    paths = (".agents/rules/secrets.md", "docs/api-key.md", *extra_keys)
    return json.dumps({p: _fake_value(p) for p in paths})


def _scan(project: Path) -> list[dict]:
    report = project.parent / f"{project.name}.json"
    subprocess.run(
        ["gitleaks", "dir", ".", "--no-banner", "-f", "json", "-r", str(report)],
        cwd=project,
        capture_output=True,
        check=False,
    )
    return json.loads(report.read_text())


def _lines(project: Path) -> list[tuple[str, int]]:
    return sorted((f["File"], f["StartLine"]) for f in _scan(project))


def _record(project: Path, body: str) -> None:
    record = project / ".agents" / "config.yaml"
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text(body, encoding="utf-8")


@_needs_gitleaks
def test_gitleaks_allows_content_hashes_and_nothing_else(tmp_path: Path):
    token = "ghp_" + "q7Rt2LmZ9pXw4KvB8nHc3JfYd6SgA1eU5oTi"
    manifest = _manifest()
    nested = tmp_path / "sub" / ".agents" / "config.yaml"
    nested.parent.mkdir(parents=True)
    config = tmp_path / ".gitleaks.toml"
    config.write_text("[extend]\nuseDefault = true\n", encoding="utf-8")

    _record(tmp_path, f"project_init:\n  manifest: {manifest}\n")
    # The control: the default rules do flag the manifest line.
    assert (".agents/config.yaml", 2) in _lines(tmp_path)
    shutil.copy(_BASE / "dot_gitleaks.toml", config)
    assert _lines(tmp_path) == []
    _record(tmp_path, f"deploy:\n  token: {token}\n  manifest: {manifest}\n")
    nested.write_text(f"  manifest: {manifest}\n", encoding="utf-8")
    found = _lines(tmp_path)
    assert (".agents/config.yaml", 2) in found
    assert (".agents/config.yaml", 3) not in found
    assert ("sub/.agents/config.yaml", 1) in found


@_needs_gitleaks
def test_gitleaks_reports_a_generic_key_elsewhere_in_the_record(tmp_path: Path):
    """The line condition is what keeps the rest of the record scanned."""
    shutil.copy(_BASE / "dot_gitleaks.toml", tmp_path / ".gitleaks.toml")
    name = "api" + "_key"
    _record(tmp_path, f"deploy:\n  {name}: {_fake_value('elsewhere')}\n  manifest: {_manifest()}\n")
    assert _lines(tmp_path) == [(".agents/config.yaml", 2)]


@_needs_gitleaks
def test_gitleaks_reports_a_secret_written_as_a_manifest_key(tmp_path: Path):
    shutil.copy(_BASE / "dot_gitleaks.toml", tmp_path / ".gitleaks.toml")
    value = _fake_value("as-a-key")
    key = "api" + "_key=" + value
    _record(tmp_path, f"project_init:\n  manifest: {_manifest(key)}\n")
    assert any(value in f["Match"] for f in _scan(tmp_path))


def test_gitleaks_key_class_covers_every_path_the_scaffold_ships():
    config = (_BASE / "dot_gitleaks.toml").read_text(encoding="utf-8")
    found = re.search(r'manifest: \\\{\("(\[[^\]]+\])\+"', config)
    assert found, "manifest key class not found"
    allowed = re.compile(found.group(1) + "+")
    for source in _BASE.parent.rglob("*"):
        if source.is_file() and "__pycache__" not in source.parts:
            parts = source.relative_to(_BASE.parent).parts[1:]
            rel = "/".join(p.replace("dot_", ".", 1) for p in parts).removesuffix(".tmpl")
            assert allowed.fullmatch(rel), rel


def _tools(tmp_path: Path, *names: str) -> str:
    """A PATH holding only what the test names."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in names:
        real = shutil.which(name)
        assert real, name
        (bin_dir / name).symlink_to(real)
    return str(bin_dir)


def _fake(path: Path, body: str) -> None:
    path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    path.chmod(0o755)


def _hook(tmp_path: Path, path: str) -> subprocess.CompletedProcess[str]:
    project = tmp_path / "project"
    project.mkdir(exist_ok=True)
    hook = tmp_path / "pre-commit"
    text = _text("dot_github/hooks/pre-commit")
    # The fixed install places move under tmp_path, so this machine's tools stay out.
    text = text.replace("/opt/homebrew/bin/", f"{tmp_path}/homebrew/")
    text = text.replace("/usr/local/bin/", f"{tmp_path}/usr-local/")
    hook.write_text(text, encoding="utf-8")
    env = {"PATH": path, "HOME": str(tmp_path), "GIT_CEILING_DIRECTORIES": str(tmp_path)}
    bash = shutil.which("bash") or "/bin/bash"
    return subprocess.run(
        [bash, str(hook)], cwd=project, env=env, capture_output=True, text=True, check=False
    )


def test_pre_commit_refuses_without_the_scanner(tmp_path: Path):
    result = _hook(tmp_path, _tools(tmp_path, "git", "grep"))
    assert result.returncode == 1
    assert "gitleaks" in result.stderr
    assert "releases" in result.stderr


@pytest.mark.parametrize("place", ["homebrew", "usr-local", ".local/bin"])
def test_pre_commit_finds_the_scanner_off_the_path(tmp_path: Path, place: str):
    """A GUI git client runs hooks with a bare PATH."""
    (tmp_path / place).mkdir(parents=True)
    _fake(tmp_path / place / "gitleaks", 'echo "scanned $*"; exit 7')
    result = _hook(tmp_path, _tools(tmp_path, "git", "grep"))
    assert result.returncode == 7, result.stderr
    assert "scanned git --pre-commit --staged" in result.stdout


def test_pre_commit_finds_mise_off_the_path(tmp_path: Path):
    scanner = tmp_path / "installed-gitleaks"
    _fake(scanner, "exit 7")
    (tmp_path / ".local" / "bin").mkdir(parents=True)
    _fake(tmp_path / ".local" / "bin" / "mise", f'echo "{scanner}"')
    assert _hook(tmp_path, _tools(tmp_path, "git", "grep")).returncode == 7


def test_pre_commit_never_runs_a_scanner_from_the_working_tree(tmp_path: Path):
    (tmp_path / "project").mkdir()
    _fake(tmp_path / "project" / "gitleaks", "exit 0")
    result = _hook(tmp_path, f".:{_tools(tmp_path, 'git', 'grep')}")
    assert result.returncode == 1
    assert "not installed" in result.stderr


@pytest.mark.parametrize(
    ("installer", "command"),
    [("mise", "mise use gitleaks@"), ("brew", "brew install gitleaks")],
)
def test_pre_commit_names_one_install_command(tmp_path: Path, installer: str, command: str):
    path = _tools(tmp_path, "git", "grep")
    _fake(Path(path) / installer, "exit 1")
    result = _hook(tmp_path, path)
    assert result.returncode == 1
    assert command in result.stderr


@pytest.mark.parametrize(
    ("tools", "command"),
    [('gitleaks = "8"', "mise install"), ('just = "1"', "mise use gitleaks@")],
    ids=["pinned", "not-pinned"],
)
def test_pre_commit_suggests_mise_install_only_for_a_pinned_scanner(
    tmp_path: Path, tools: str, command: str
):
    path = _tools(tmp_path, "git", "grep")
    _fake(Path(path) / "mise", "exit 1")
    (tmp_path / "project").mkdir()
    (tmp_path / "project" / "mise.toml").write_text(f"[tools]\n{tools}\n")
    result = _hook(tmp_path, path)
    assert result.returncode == 1
    assert command in result.stderr


def test_pre_commit_finds_a_scanner_mise_installed_but_did_not_activate(tmp_path: Path):
    path = _tools(tmp_path, "git", "grep")
    scanner = tmp_path / "installed-gitleaks"
    _fake(scanner, 'echo "scanned $*"; exit 7')
    _fake(Path(path) / "mise", f'echo "{scanner}"')
    result = _hook(tmp_path, path)
    assert result.returncode == 7
    assert "scanned git --pre-commit --staged" in result.stdout


def test_the_scanner_is_pinned_once():
    ci = (_BASE / "dot_github/workflows/ci.yml.tmpl").read_text(encoding="utf-8")
    pin = re.search(r"GITLEAKS_VERSION: ([\d.]+)", ci)
    assert pin
    version = pin.group(1)
    assert f'gitleaks = "{version}"' in _text("mise.toml.tmpl", mise="true")
    assert f"gitleaks@{version}" in _text("dot_github/hooks/pre-commit")
    post_create = _text("dot_devcontainer/post-create.sh.tmpl", want_devcontainer="true")
    assert f"GITLEAKS_VERSION={version}" in post_create
    assert "sha256sum -c" in post_create


def test_the_devcontainer_checks_a_pinned_checksum():
    post_create = _text("dot_devcontainer/post-create.sh.tmpl", want_devcontainer="true")
    pins = re.findall(r"arch=(x64|arm64) sum=([0-9a-f]{64})\b", post_create)
    assert [arch for arch, _ in pins] == ["x64", "arm64"]
    assert "checksums.txt" not in post_create


def _dockerfile(language: str) -> str:
    """Instructions only: comments dropped, continued lines joined."""
    text = _text("Dockerfile.tmpl", language, delivery_service="true")
    lines = [line for line in text.splitlines() if not line.lstrip().startswith("#")]
    return "\n".join(lines).replace("\\\n", " ")


@pytest.mark.parametrize("language", _LANGUAGES)
def test_dockerfile_hides_no_failure(language: str):
    text = _dockerfile(language)
    assert "|| true" not in text
    assert "2>/dev/null" not in text
    assert ":latest" not in text


def test_python_image_installs_from_the_lockfile_only():
    text = _dockerfile("python")
    syncs = [line for line in text.splitlines() if "uv sync" in line]
    assert len(syncs) == 2
    assert all("--locked" in line and "||" not in line for line in syncs)
    assert re.search(r"ghcr\.io/astral-sh/uv:\d+\.\d+\.\d+ ", text)


def test_node_image_installs_from_the_lockfile_under_the_release_age_hold():
    lines = _dockerfile("node").splitlines()
    installs = [line for line in lines if "bun install" in line and "RUN" in line]
    assert len(installs) == 1
    assert "bun install --frozen-lockfile" in installs[0]
    before = "\n".join(lines[: lines.index(installs[0])])
    assert "bunfig.toml" in before
    assert "test -f bun.lock" in installs[0]
    assert any(line == "RUN bun run --if-present build" for line in lines)


def test_rust_image_builds_from_the_lockfile_only():
    assert "cargo build --release --locked" in _dockerfile("rust")


def test_the_first_build_without_a_lockfile_is_documented():
    guide = _text("dot_agents/docs/guides/enforcement.md.tmpl")
    for command in ("uv lock", "bun install", "go mod tidy", "cargo generate-lockfile"):
        assert command in guide
