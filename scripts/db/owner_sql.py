#!/usr/bin/env python3
"""Builds the owner's SQL pack from the Alembic migrations (never connects to a database).

Several migrations add constraints ``NOT VALID`` on PostgreSQL, so a deploy can't
fail on old production rows. Validating them is a later, owner-run step. This
script reads the constraint names and conditions straight from those migration
modules and writes:

* ``scripts/db/preflight_violations.sql``: read-only counts of rows that would
  make each ``VALIDATE CONSTRAINT`` fail, plus the constraints a migration skips
  when old data already breaks them (two UNIQUE keys and the healthcare
  exclusion constraint);
* ``scripts/db/validate_constraints.sql``: one ``VALIDATE CONSTRAINT`` per
  constraint, and the skipped constraints as commented-out SQL.

Usage::

    python scripts/db/owner_sql.py          # rewrite both files
    python scripts/db/owner_sql.py --check  # exit 1 if the files are stale

tests/database/test_owner_sql_pack.py fails when the committed files differ
from this output, or when a migration adds NOT VALID SQL this script does not
know about (add it to ``_not_valid_constraints`` below).
"""
from __future__ import annotations

import argparse
import ast
import importlib.util
import re
import sys
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[2]
VERSIONS_DIR = ROOT / "backend" / "migrations" / "versions"
OUT_DIR = Path(__file__).resolve().parent
PREFLIGHT_FILE = OUT_DIR / "preflight_violations.sql"
VALIDATE_FILE = OUT_DIR / "validate_constraints.sql"

# Revisions whose NOT VALID constraints are listed below, in migration order.
HANDLED_REVISIONS = ("a7c8d9e0f1b2", "c8d9e0f1a2b3", "a9b0c1d2e3f4", "e5f6a7b8c9d0")
LOCK_TIMEOUT = "5s"


@dataclass(frozen=True)
class NotValidConstraint:
    revision: str
    table: str
    name: str
    kind: str  # "check" or "foreign key"
    violation_count_sql: str


@dataclass(frozen=True)
class SkippableConstraint:
    """A constraint a migration does not add when existing rows already break it."""

    revision: str
    table: str
    name: str
    kind: str  # "unique" or "exclusion"
    problem_sql: str  # rows/groups that must be 0 before the constraint can be added
    problem_label: str
    add_sql: tuple[str, ...]


@cache
def _migration(revision: str) -> ModuleType:
    (path,) = VERSIONS_DIR.glob(f"{revision}_*.py")
    spec = importlib.util.spec_from_file_location(f"_owner_sql_{revision}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.revision == revision, path
    return module


def _source(revision: str) -> str:
    (path,) = VERSIONS_DIR.glob(f"{revision}_*.py")
    return path.read_text(encoding="utf-8")


def _check(revision: str, table: str, name: str, condition: str) -> NotValidConstraint:
    # A CHECK passes when its condition is TRUE or NULL, so only NOT (...) = TRUE breaks it.
    return NotValidConstraint(
        revision, table, name, "check", f"SELECT count(*) FROM {table} WHERE NOT ({condition})"
    )


def _not_valid_constraints() -> list[NotValidConstraint]:
    """Every constraint the migrations add NOT VALID, in migration order."""
    fintech = _migration("a7c8d9e0f1b2")
    checks = _migration("c8d9e0f1a2b3")
    seats = _migration("a9b0c1d2e3f4")
    ecommerce = _migration("e5f6a7b8c9d0")

    found = [_check("a7c8d9e0f1b2", fintech._TABLE, fintech._NAME, fintech._CONDITION)]
    for table, table_checks in checks.CHECKS.items():
        found += [_check("c8d9e0f1a2b3", table, name, condition) for name, condition in table_checks]
    found.append(_check("a9b0c1d2e3f4", "flights", seats.NAME, seats.CONDITION))

    # The FK's columns are inline in the migration's SQL: make sure they still read this way.
    joined = re.sub(r'"\s*\n\s*"', "", _source("e5f6a7b8c9d0"))
    fk_sql = "FOREIGN KEY (sku) REFERENCES ecommerce_products (sku)"
    assert fk_sql in joined, "e5f6a7b8c9d0 changed its FK SQL: update scripts/db/owner_sql.py"
    found.append(
        NotValidConstraint(
            "e5f6a7b8c9d0",
            "ecommerce_returns",
            ecommerce.SKU_FK,
            "foreign key",
            "SELECT count(*) FROM ecommerce_returns r WHERE r.sku IS NOT NULL "
            "AND NOT EXISTS (SELECT 1 FROM ecommerce_products p WHERE p.sku = r.sku)",
        )
    )
    found.append(_check("e5f6a7b8c9d0", "ecommerce_products", ecommerce.STOCK_CHECK, ecommerce.STOCK_CONDITION))
    return found


def _unique(revision: str, table: str, name: str, columns: tuple[str, ...]) -> SkippableConstraint:
    cols = ", ".join(columns)
    # UNIQUE allows any number of NULLs, so NULL keys are not duplicates.
    not_null = " AND ".join(f"{column} IS NOT NULL" for column in columns)
    return SkippableConstraint(
        revision,
        table,
        name,
        "unique",
        f"SELECT count(*) FROM (SELECT 1 FROM {table} WHERE {not_null} GROUP BY {cols} "
        "HAVING count(*) > 1) AS duplicates",
        f"duplicate ({cols}) groups",
        (
            # Builds the index without blocking writes, then attaches it (brief lock).
            f"CREATE UNIQUE INDEX CONCURRENTLY {name} ON {table} ({cols})",
            f"ALTER TABLE {table} ADD CONSTRAINT {name} UNIQUE USING INDEX {name}",
        ),
    )


def _skippable_constraints() -> list[SkippableConstraint]:
    checks = _migration("c8d9e0f1a2b3")
    healthcare = _migration("d1e2f3a4b5c6")
    ecommerce = _migration("e5f6a7b8c9d0")
    statuses = ", ".join(f"'{status}'" for status in healthcare.FREE_STATUSES)
    overlaps = (
        "SELECT count(*) FROM (SELECT start_at, max(end_at) OVER ("
        "PARTITION BY practitioner_ref ORDER BY start_at, id "
        "ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING) AS previous_end "
        f"FROM {healthcare.APPOINTMENTS} WHERE start_at IS NOT NULL AND end_at IS NOT NULL "
        f"AND end_at > start_at AND status NOT IN ({statuses})) AS ranked "
        "WHERE previous_end > start_at"
    )
    return [
        _unique("c8d9e0f1a2b3", "flights", checks.FLIGHT_UNIQUE, ("flight_number", "departure_time")),
        SkippableConstraint(
            "d1e2f3a4b5c6",
            healthcare.APPOINTMENTS,
            healthcare.EXCLUDE_NAME,
            "exclusion",
            overlaps,
            "overlapping active appointments",
            ("CREATE EXTENSION IF NOT EXISTS btree_gist", healthcare._EXCLUDE_SQL),
        ),
        _unique("e5f6a7b8c9d0", "ecommerce_orders", ecommerce.TXN_UNIQUE, ("payment_transaction_id",)),
    ]


def migrations_with_not_valid() -> set[str]:
    """Revisions whose source adds anything NOT VALID (code or SQL text)."""
    pattern = re.compile(r"NOT\s+VALID|not_valid", re.IGNORECASE)
    found = set()
    for path in VERSIONS_DIR.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        if ast.get_docstring(tree, clean=False) is not None:
            tree.body = tree.body[1:]  # the module docstring is prose, not SQL
        code = ast.unparse(tree)  # comments are gone too; string constants and names stay
        if pattern.search(code):
            found.add(re.search(r"^revision: str = '([0-9a-f]+)'", code, re.MULTILINE).group(1))
    return found


def _literal(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def preflight_sql() -> str:
    not_valid = _not_valid_constraints()
    skippable = _skippable_constraints()
    rows = []
    for c in not_valid:
        names = (" AS n", " AS item", " AS table_name", " AS measures", " AS problems") if not rows else ("",) * 5
        rows.append(
            f"SELECT {len(rows) + 1}{names[0]}, {_literal(c.name)}{names[1]}, {_literal(c.table)}{names[2]}, "
            f"{_literal('violating rows (' + c.kind + ')')}{names[3]}, ({c.violation_count_sql}){names[4]}"
        )
    for c in skippable:
        rows.append(
            f"SELECT {len(rows) + 1}, {_literal(c.name)}, {_literal(c.table)}, "
            f"{_literal(c.problem_label)}, ({c.problem_sql})"
        )
        rows.append(
            f"SELECT {len(rows) + 1}, {_literal(c.name)}, {_literal(c.table)}, "
            f"{_literal(c.kind + ' constraint missing (1 = missing)')}, "
            f"(SELECT CASE WHEN count(*) = 0 THEN 1 ELSE 0 END FROM pg_constraint "
            f"WHERE conrelid = {_literal(c.table)}::regclass AND conname = {_literal(c.name)})::bigint"
        )
    listed = ", ".join(_literal(c.name) for c in not_valid)
    rows.append(
        f"SELECT {len(rows) + 1}, 'other NOT VALID constraints', '*', "
        "'NOT VALID constraints this file does not list', "
        "(SELECT count(*) FROM pg_constraint c JOIN pg_namespace ns ON ns.oid = c.connamespace "
        f"WHERE ns.nspname = current_schema() AND NOT c.convalidated AND c.conname NOT IN ({listed}))"
    )
    body = "\nUNION ALL\n".join(rows)
    return f"""-- GENERATED by scripts/db/owner_sql.py from backend/migrations: do not edit by hand.
--
-- Preflight before validating constraints (docs/DB_OWNER_STEPS.md, step 1).
-- Read-only: runs in a READ ONLY transaction and rolls back. Prints counts only,
-- never row values. Run it after the deploy has migrated the database to head:
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f scripts/db/preflight_violations.sql
--
-- Every "problems" value should be 0:
--   * rows 1-{len(not_valid)}: rows that break a NOT VALID constraint. 0 means its VALIDATE
--     in validate_constraints.sql will succeed.
--   * the skipped constraints: duplicate/overlap counts must be 0 before the
--     constraint can be added; "missing" is 1 when the migration skipped it.
--   * the last row: NOT VALID constraints in this schema that this file does not list
--     (another number than 0 means this file is out of date: regenerate it).

BEGIN READ ONLY;
SET LOCAL statement_timeout = '10min';

{body}
ORDER BY n;

ROLLBACK;
"""


def validate_sql() -> str:
    lines = [
        "-- GENERATED by scripts/db/owner_sql.py from backend/migrations: do not edit by hand.",
        "--",
        "-- Validates every constraint the migrations added NOT VALID (docs/DB_OWNER_STEPS.md, step 3).",
        "-- Run it only when preflight_violations.sql shows 0 for every row it validates:",
        "--",
        '--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f scripts/db/validate_constraints.sql',
        "--",
        "-- Each statement is its own transaction (psql autocommit), so a failure leaves the",
        "-- earlier ones validated and stops the run (ON_ERROR_STOP). Re-running is safe:",
        "-- validating a valid constraint is a no-op.",
        "--",
        "-- Lock: VALIDATE CONSTRAINT takes SHARE UPDATE EXCLUSIVE on its table (a foreign key",
        "-- also takes ROW SHARE on the referenced table). Reads and writes go on; only DDL,",
        "-- VACUUM and another VALIDATE on that table wait. It scans the whole table once.",
        f"-- lock_timeout makes a statement give up after {LOCK_TIMEOUT} instead of queueing behind DDL.",
        "",
        f"SET lock_timeout = '{LOCK_TIMEOUT}';",
    ]
    revision = None
    for c in _not_valid_constraints():
        if c.revision != revision:
            revision = c.revision
            lines += ["", f"-- migration {revision}"]
        lines.append(f"ALTER TABLE {c.table} VALIDATE CONSTRAINT {c.name};")

    lines += [
        "",
        "-- ---------------------------------------------------------------------------",
        "-- Constraints a migration SKIPS when old rows already break them. On a database",
        "-- where preflight shows \"missing\" = 0 they already exist: do nothing.",
        "-- Otherwise run a block only if preflight shows 0 for its duplicate/overlap row,",
        "-- by removing the leading '-- ' of its statements. Resolving duplicates or",
        "-- overlaps changes data and is the owner's decision; this file never does it.",
        "-- ---------------------------------------------------------------------------",
    ]
    for c in _skippable_constraints():
        lines += ["", f"-- {c.name} (migration {c.revision})"]
        lines.append(f"-- run only if preflight shows 0 for \"{c.problem_label}\" and 1 for \"missing\".")
        if c.kind == "unique":
            lines.append(
                "-- Lock: CREATE INDEX CONCURRENTLY does not block reads or writes (not inside a"
                " transaction;"
            )
            lines.append(
                "-- if it fails, DROP INDEX CONCURRENTLY IF EXISTS the leftover invalid index and"
                " retry)."
            )
            lines.append("-- USING INDEX then takes ACCESS EXCLUSIVE only briefly, with no scan.")
        else:
            lines.append(
                "-- Lock: ACCESS EXCLUSIVE on the table while the GiST index is built (blocks reads"
                " and writes; the table is small)."
            )
        lines += [f"-- {statement};" for statement in c.add_sql]
    return "\n".join(lines) + "\n"


def outputs() -> dict[Path, str]:
    return {PREFLIGHT_FILE: preflight_sql(), VALIDATE_FILE: validate_sql()}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--check", action="store_true", help="fail if the committed files are stale")
    args = parser.parse_args(argv)
    unknown = migrations_with_not_valid() - set(HANDLED_REVISIONS)
    if unknown:
        print(f"migrations add NOT VALID constraints this script does not list: {sorted(unknown)}")
        return 1
    stale = []
    for path, text in outputs().items():
        if path.exists() and path.read_text(encoding="utf-8") == text:
            continue
        if args.check:
            stale.append(path.relative_to(ROOT).as_posix())
        else:
            path.write_text(text, encoding="utf-8")
            print(f"wrote {path.relative_to(ROOT).as_posix()}")
    if stale:
        print(f"stale, run python scripts/db/owner_sql.py: {', '.join(stale)}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
