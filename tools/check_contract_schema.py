#!/usr/bin/env python3
"""Hold this repo's copies of the shared contract registers to the vendored schema.

Harbor owns the schema of ``fresh-checks.tsv``, ``decision-reach.tsv`` and
``doc-folders.tsv``: its row in the vendored ``schemas.tsv`` and the vendored
``doc-shape.sh`` that reads them. Yard owns its rows. A file here whose columns
drift from the vendored schema, or that does not say who owns what, fails.

    uv run python tools/check_contract_schema.py        exit 1 on a drift

Stdlib only (ADR-033).
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VENDORED = "templates/base/vendor/naming/registry/schemas.tsv"
# file here -> the vendored schemas.tsv row id that declares its schema
FILES = {
    "contracts/fresh-checks.tsv": "contracts/fresh-checks.tsv",
    "contracts/decision-reach.tsv": "contracts/decision-reach.tsv",
    "contracts/doc-folders.tsv": "contracts/doc-folders.tsv",
    "templates/base/contracts/fresh-checks.tsv": "contracts/fresh-checks.tsv",
}
OWNERSHIP = ("schema: harbor owns", "schema: the naming standard owns")


def vendored_rows(root: Path) -> dict[str, tuple[str, list[str]]]:
    """Each vendored schemas.tsv row: id -> (header mode, column names)."""
    rows: dict[str, tuple[str, list[str]]] = {}
    for line in (root / VENDORED).read_text().splitlines():
        if not line or line.startswith("#") or line.startswith("id\t"):
            continue
        cells = line.split("\t")
        rows[cells[0]] = (cells[1], cells[2].split())
    return rows


def check(root: Path = ROOT) -> list[str]:
    """Every drift of this repo's register copies from the vendored schema."""
    errors: list[str] = []
    rows = vendored_rows(root)
    for path, row_id in FILES.items():
        if row_id not in rows:
            errors.append(f"{path}: the vendored {VENDORED} has no row {row_id!r}")
            continue
        header_mode, columns = rows[row_id]
        required = sum(1 for c in columns if not c.endswith("?"))
        names = [c.rstrip("?") for c in columns]
        lines = (root / path).read_text().splitlines()
        if not any(o in ln for ln in lines if ln.startswith("#") for o in OWNERSHIP):
            errors.append(
                f"{path}: no comment line saying `schema: <owner> owns the columns … rows: <repo> owns them`"
            )
        data = [ln for ln in lines if ln.strip() and not ln.startswith("#")]
        if header_mode == "row" and (not data or data[0].split("\t") != names):
            errors.append(f"{path}: header row is not {'<TAB>'.join(names)} (vendored schema)")
        if header_mode == "row":
            data = data[1:]
        elif any(ln.split("\t") == names for ln in data):
            errors.append(f"{path}: carries a header row; the vendored schema declares none")
        for i, ln in enumerate(data, 1):
            n = len(ln.split("\t"))
            if not required <= n <= len(names):
                errors.append(
                    f"{path}: data row {i} has {n} columns; the vendored schema "
                    f"({' '.join(columns)}) takes {required} to {len(names)}"
                )
    return errors


def main() -> int:
    """Print each drift; exit 1 when there is one."""
    errors = check()
    for e in errors:
        print(f"ERROR: {e}", file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
