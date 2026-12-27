# justfile — canonical command interface for this repo (PI-139 dogfood).
# `just --list` shows every recipe. Recipes are thin wrappers — logic lives
# in the tools and their configs, never in this file.

# install/sync dev dependencies + enable the local pre-push gate (dogfood).
# core.hooksPath points git at .githooks/, so `just lint` runs before every push.
[doc("install/sync dev dependencies + enable the local pre-push gate (dogfood).")]
setup:
    uv sync --group dev
    git config core.hooksPath .githooks
    uv run python tools/sync_claude_dir.py

# lint + format check (docstring + complexity gates per pyproject.toml). The
# format check dogfoods the gate the template's python scaffold ships (PI-772),
# so `ruff format .` is now the expected fix — no longer a footgun.
[doc("lint + format check (docstring + complexity gates per pyproject.toml)")]
lint:
    uv run ruff check .
    uv run ruff format --check .
    uv run python .agents/scripts/check_test_contract.py exit-codes tests
    uv run python .agents/scripts/check_test_contract.py discovery tests
    just naming
    just toolchain
    just docs-check
    just contract-schema

# the naming standard over this repo's own tree, as a ratchet (harbor#967): the gate and judge every
# scaffold ships (templates/base), pointed at this root, its naming-exemptions.tsv and gates/naming.baseline.
[doc("naming standard ratchet over this repo's own tree (the shipped gate, NAMING_ROOT=.)")]
naming:
    NAMING_ROOT=. NAMING_TEST_PATH=1 sh templates/base/gates/naming-check.sh

# this repo's copies of fresh-checks.tsv, decision-reach.tsv and doc-folders.tsv against the schema Harbor owns (the vendored schemas.tsv row)
[doc("contracts/*.tsv columns match the vendored schema; Harbor owns the schema, this repo the rows (ADR-033)")]
contract-schema:
    uv run python tools/check_contract_schema.py

# the uv/bun toolchain rule over this repo's own tree, as a ratchet: the shipped gate (templates/base/gates/toolchain-check.sh),
# pointed at this root with its own gates/toolchain.baseline.
[doc("uv/bun toolchain ratchet over this repo's own tree (the shipped gate, TOOLCHAIN_ROOT=.)")]
toolchain:
    TOOLCHAIN_ROOT=. sh templates/base/gates/toolchain-check.sh

# docs front matter and generated headers over this repo's own tree, strict: the shipped gate (templates/base/gates/doc-check.sh),
# pointed at this root, with contracts/doc-folders.tsv naming the folders that predate the Diataxis ones.
[doc("docs front matter + generated headers over this repo's own tree (the shipped gate, DOC_ROOT=.)")]
docs-check:
    DOC_ROOT=. sh templates/base/gates/doc-check.sh --strict

# auto-format
format:
    uv run ruff format .

# static type-check src/ under mypy --strict (config in mypy.ini; #639). mypy is
# pulled in ephemerally via `uv run --with`, mirroring the scaffolded
# justfile.tmpl — no dev-dependency to forget. ruff lints; it does not type-check.
[doc("static type-check src/ under mypy --strict (config in mypy.ini; #639)")]
typecheck:
    uv run --with "mypy>=1.10" --with pip mypy --install-types --non-interactive src/

# Parallel locally for dev-loop speed (~halves wall-clock). CI runs this suite
# SERIALLY on purpose — a rare cross-test interference surfaces under parallel
# scheduling (PI-762); a local flake is low-stakes (re-run), but CI must stay
# deterministic. Remove `-n auto` here too if a local flake ever bites.
# run the test suite in parallel (xdist)
[doc("Parallel locally for dev-loop speed (~halves wall-clock)")]
test:
    uv run pytest -n auto --tb=short -q

# Coverage (#636) is drift visibility, no floor. Kept off `just test` so the
# default loop stays fast; CI runs this one (serially — see `test`).
# run the test suite with a coverage report
[doc("Coverage (#636) is drift visibility, no floor")]
test-cov:
    uv run pytest --tb=short -q --cov --cov-report=term-missing

# fast iterate loop — stop at first failure, minimal output. Use while
# debugging to keep test noise out of agent context; run `just test` for the
# final full green check. (token-efficiency; see PI-641)
[doc("fast iterate loop")]
test-quick:
    uv run pytest -x -q --tb=short

# serve the docs site locally
docs:
    uv run --extra docs mkdocs serve

# scan dependencies for known CVEs (#637). pip-audit is pulled in ephemerally
# via `uv run --with`, mirroring the pattern the scaffolded ci.yml.tmpl ships —
# no dev-dependency to forget. Complements gitleaks (which scans for secrets,
# not vulnerable-but-correctly-spelled deps already in the lockfile).
#
# --all-extras is load-bearing: pip-audit scans the *installed* environment, and
# the advisories this recipe first caught (idna/urllib3) live in the `docs`
# extra (mkdocs-material -> requests), which is a real CI path (docs.yml) but is
# NOT synced by `lint-and-test`'s `uv sync --group dev`. Without --all-extras the
# gate would run in an env where those packages aren't even installed and report
# clean while a docs-extra CVE ships — a gate that can't fire (#637 review).
#
# Since PI-1111 it audits the exported lock (every extra and group, so the docs
# extra above is still in scope) instead of an environment: `--with pip-audit`
# also scanned pip-audit's own dependencies.
# --cache-dir: platformdirs 4.14 refuses pip-audit's default cache when $HOME is
# writable by another user, as /home/runner is on GitHub-hosted runners.
[doc("scan dependencies for known CVEs (#637)")]
audit:
    sh -c 'f="$(mktemp "${TMPDIR:-/tmp}/audit.XXXXXX")" && uv export --all-extras --all-groups --no-emit-workspace --no-hashes -q > "$f" && uvx pip-audit --disable-pip --no-deps -r "$f" --cache-dir "${XDG_CACHE_HOME:-$HOME/.cache}/pip-audit"; rc=$?; rm -f "$f"; exit "$rc"'

# dependency license compliance scan (#579) — fail on copyleft (GPL/AGPL; also
# LGPL, since --partial-match is substring-based). Advisory in CI (not in
# ci-gate), matching the template's rollout. Mirrors the scaffolded `just license`.
[doc("dependency license compliance scan (#579)")]
license:
    uv run --with pip-licenses pip-licenses --from=mixed --fail-on "GPL;AGPL" --partial-match

# CycloneDX SBOM of the runtime dependency tree (#574), the verb every scaffolder carries (harbor#1428). uvx keeps
# cyclonedx-py out of the scanned .venv.
[doc("generate a CycloneDX SBOM of the runtime dependency tree (#574)")]
sbom:
    uv sync --no-dev
    uvx --from cyclonedx-bom cyclonedx-py environment .venv -o sbom.cdx.json

# property-based tests with Hypothesis (#580): opt-in per file, nightly in the scaffolded CI, never a PR gate.
[doc("property-based tests with Hypothesis (#580)")]
fuzz:
    uv run --with hypothesis --with pytest-xdist pytest -n auto --tb=short -q

# scan staged changes for secrets (same scan as the pre-commit git hook)
[doc("scan staged changes for secrets (gitleaks)")]
scan:
    gitleaks git --pre-commit --staged --redact --no-banner --verbose

# route CI to a self-hosted runner when Actions minutes run out (PI-666); .github/workflows read the CI_RUNS_ON variable.
[doc("route CI to a self-hosted runner when Actions minutes run out (PI-666)")]
ci-local-on:
    gh variable set CI_RUNS_ON --body self-hosted

# back to GitHub-hosted runners
[doc("route CI back to GitHub-hosted runners")]
ci-local-off:
    gh variable delete CI_RUNS_ON

# what CI runs (the full gate)
ci: lint typecheck test audit

# Deliberately lighter than `ci` — no typecheck/audit here; CI is the full
# backstop, so we don't re-run the whole gate before every push (PI-759). Keeps
# the push→CI loop fast while still catching the common break (a failing test).
# fast local gate for the pre-push hook: lint + parallel tests
[doc("fast local gate for the pre-push hook: lint + parallel tests")]
fast-ci: lint test

# sync the plugin payload from templates (PI-129)
sync-plugin:
    uv run python tools/sync_plugin.py

# regenerate this repo's own .claude/ mirror from .agents/ (dogfood; PI-627).
# Claude Code reads .claude/ only, so this is what makes the repo's own guard
# hooks and skills load. Run after editing anything under .agents/.
[doc("regenerate this repo's own .claude/ mirror from .agents/ (dogfood; PI-627).")]
sync-claude:
    uv run python tools/sync_claude_dir.py

# semi-scaffold: sync this repo's own .agents/ shared set from templates/
# (dogfood; PI-685). Run after template changes to shared files, then
# `just sync-claude`. CI enforces via tests/agent/contracts/test_agents_template_sync.py.
[doc("sync this repo's own .agents/ shared set from templates/ (semi-scaffold; PI-685)")]
sync-agents:
    uv run python tools/sync_agents_from_templates.py

# regenerate .agents/docs/CODE_MAP.md — the low-token "what does what" index
# agents read before grepping (PI-685 dogfood). Run after public-API changes.
[doc("regenerate .agents/docs/CODE_MAP.md")]
code-map:
    uv run python .agents/scripts/gen_code_map.py
    uv run python tools/sync_claude_dir.py

# Install this checkout as the machine's `project-init` uv tool (PI-1046). A dry
# run by default. --apply installs from a clean main in sync with origin/main;
# --check diffs the installed build against HEAD. Logic: tools/host_install.py.
# --no-python-downloads: `uv run` would otherwise fetch the .python-version interpreter.
# --no-project: the script is stdlib only, and a project run syncs .venv first
# (creates it, installs, reaches the index), which a dry run must not do.
# --python keeps the floor the project set: tomllib needs 3.11.
[doc("install this checkout as a uv tool: dry run by default, --apply, --check (PI-1046)")]
[positional-arguments]
install *ARGS:
    uv run --no-python-downloads --no-project --python '>=3.11' python tools/host_install.py "$@"

# advisory: show drift between personal ~/.claude/skills copies and their
# template source (PI-681). Not a gate — the personal dir is outside VCS.
[doc("show drift between personal ~/.claude/skills copies and their template source (advisory)")]
skill-drift:
    uv run python tools/skill_drift.py
