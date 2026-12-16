#!/usr/bin/env python3
"""Mask phone numbers that are already stored in full (gap review: mask stored phones).

Today's write paths store phones masked (``***-***-NNNN``, the
``HIPAAMasker.mask_phone`` rule). Rows written before that may still hold a
full number. This script counts, and with ``--apply`` masks, those values:

* ``healthcare_patients.phone_masked``: any non-empty value that is not
  ``***-***-NNNN`` yet;
* ``ecommerce_orders.shipping_address`` (JSON): phone keys (``phone``,
  ``mobile``, ``fax``, ``tel`` ...) whose value is not masked yet. Other keys
  are left as they are.

Kept in full on purpose (not touched): ``telecom_subscribers.msisdn`` and
``telecom_cdrs.msisdn`` (the line's identifier, primary lookup key and foreign
key) and ``telecom_cdrs.destination`` (the called number of an itemised call
record, needed for rating, duplicate detection and billing disputes).

Safety:

* dry run by default: it only counts and prints table/column/count. It never
  prints a phone value, a row id or the database URL;
* ``--apply`` masks in batches (``--batch-size``, default 500), one
  transaction per batch, rows locked with ``FOR UPDATE`` on PostgreSQL;
* idempotent: a masked value is never matched again, so a second run finds 0;
* ``--apply`` on a server other than localhost also needs ``--confirm-host``
  with that exact host name, so a copied command can't hit production by
  mistake.

The URL comes from ``--database-url``, else ``DATABASE_URL``.

Usage::

    python scripts/db/mask_stored_phones.py                 # dry run: counts only
    python scripts/db/mask_stored_phones.py --apply         # local database
    python scripts/db/mask_stored_phones.py --apply --confirm-host db.example.com

Exit codes: 0 = done (dry run or applied), 2 = cannot run (bad arguments, no
URL, connection or query error).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import JSON, String, bindparam, create_engine, inspect, text
from sqlalchemy.engine import Connection, Engine, make_url
from sqlalchemy.exc import ArgumentError, SQLAlchemyError

_ROOT = Path(__file__).resolve().parents[2]
for _path in (_ROOT, _ROOT / "backend", _ROOT / "qa-engine"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from app.core.phone_masking import (  # noqa: E402  (needs the paths above)
    mask_phone,
    mask_phone_fields,
    needs_masking,
    unmasked_phone_keys,
)

EXIT_OK = 0
EXIT_ERROR = 2

URL_ENVS = ("DATABASE_URL",)
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
STATEMENT_TIMEOUT = "120s"
DEFAULT_BATCH = 500


def _load_json(value: Any) -> Any:
    if isinstance(value, (str, bytes)):
        try:
            return json.loads(value)
        except ValueError:
            return None
    return value


def _text_needs(value: Any) -> int:
    return 1 if needs_masking(value) else 0


def _text_mask(value: Any) -> Any:
    return mask_phone(value)


def _json_needs(value: Any) -> int:
    return len(unmasked_phone_keys(_load_json(value)))


def _json_mask(value: Any) -> Any:
    return mask_phone_fields(_load_json(value))


@dataclass(frozen=True)
class Target:
    table: str
    pk: str
    column: str
    description: str
    needs: Callable[[Any], int]  # how many unmasked phones the stored value holds
    mask: Callable[[Any], Any]  # the value to store instead
    value_type: Any


TARGETS: tuple[Target, ...] = (
    Target("healthcare_patients", "id", "phone_masked", "patient phone", _text_needs, _text_mask, String()),
    Target(
        "ecommerce_orders",
        "order_id",
        "shipping_address",
        "shipping address phone keys",
        _json_needs,
        _json_mask,
        JSON(),
    ),
)


@dataclass
class Result:
    target: Target
    found: bool
    rows: int = 0  # rows holding at least one unmasked phone
    values: int = 0  # unmasked phone values in those rows
    masked_rows: int = 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Count, and with --apply mask, stored phone numbers that are not masked yet."
    )
    parser.add_argument("--database-url", help="defaults to DATABASE_URL")
    parser.add_argument("--apply", action="store_true", help="mask the values (default: dry run, count only)")
    parser.add_argument("--dry-run", action="store_true", help="count only (the default; given for clarity)")
    parser.add_argument(
        "--batch-size", type=int, default=DEFAULT_BATCH, help=f"rows per transaction (default {DEFAULT_BATCH})"
    )
    parser.add_argument(
        "--confirm-host",
        help="with --apply on a non-local server: the database host name, typed out as a confirmation",
    )
    return parser


def resolve_url(cli_url: str | None, environ: dict[str, str]) -> str | None:
    if cli_url:
        return cli_url
    for name in URL_ENVS:
        if environ.get(name):
            return environ[name]
    return None


def apply_refusal(url: str, confirm_host: str | None) -> str | None:
    """Why --apply must not run against this URL, or None when it may."""
    parsed = make_url(url)
    if parsed.get_backend_name() == "sqlite":
        return None
    host = parsed.host or "localhost"
    if host in LOCAL_HOSTS:
        return None
    if confirm_host != host:
        return (
            "refusing to change a non-local database server: pass --confirm-host with the server's host name to confirm"
        )
    return None


def _target_exists(conn: Connection, target: Target) -> bool:
    inspector = inspect(conn)
    if target.table not in inspector.get_table_names():
        return False
    return target.column in {c["name"] for c in inspector.get_columns(target.table)}


def _batch(conn: Connection, target: Target, after: Any, size: int, lock: bool) -> list[tuple[Any, Any]]:
    where = f"{target.column} IS NOT NULL" + (f" AND {target.pk} > :after" if after is not None else "")
    sql = f"SELECT {target.pk}, {target.column} FROM {target.table} WHERE {where} ORDER BY {target.pk} LIMIT :size"
    if lock and conn.dialect.name == "postgresql":
        sql += " FOR UPDATE"
    params: dict[str, Any] = {"size": size}
    if after is not None:
        params["after"] = after
    return [(row[0], row[1]) for row in conn.execute(text(sql), params)]


def _begin(conn: Connection) -> None:
    if conn.dialect.name == "postgresql":
        conn.execute(text(f"SET LOCAL statement_timeout = '{STATEMENT_TIMEOUT}'"))


def count(engine: Engine, batch_size: int) -> list[Result]:
    results = []
    with engine.begin() as conn:
        _begin(conn)
        for target in TARGETS:
            result = Result(target, _target_exists(conn, target))
            after = None
            while result.found:
                rows = _batch(conn, target, after, batch_size, lock=False)
                for _, value in rows:
                    n = target.needs(value)
                    if n:
                        result.rows += 1
                        result.values += n
                if len(rows) < batch_size:
                    break
                after = rows[-1][0]
            results.append(result)
    return results


def apply(engine: Engine, batch_size: int) -> list[Result]:
    results = []
    for target in TARGETS:
        with engine.connect() as conn:
            result = Result(target, _target_exists(conn, target))
        update = text(f"UPDATE {target.table} SET {target.column} = :value WHERE {target.pk} = :pk").bindparams(
            bindparam("value", type_=target.value_type)
        )
        after = None
        while result.found:
            with engine.begin() as conn:  # one transaction per batch
                _begin(conn)
                rows = _batch(conn, target, after, batch_size, lock=True)
                for pk, value in rows:
                    n = target.needs(value)
                    if n:
                        conn.execute(update, {"value": target.mask(value), "pk": pk})
                        result.rows += 1
                        result.values += n
                        result.masked_rows += 1
            if len(rows) < batch_size:
                break
            after = rows[-1][0]
        results.append(result)
    return results


def report(results: Sequence[Result], applied: bool) -> str:
    lines = ["Stored phone masking " + ("(applied)" if applied else "(dry run: nothing changed, pass --apply to mask)")]
    for r in results:
        head = f"- {r.target.table}.{r.target.column} ({r.target.description})"
        if not r.found:
            lines.append(f"{head}: table or column not found, skipped")
        elif applied:
            lines.append(f"{head}: {r.values} values masked in {r.masked_rows} rows")
        else:
            lines.append(f"{head}: {r.values} values not masked yet, in {r.rows} rows")
    lines.append("- telecom_subscribers.msisdn, telecom_cdrs.msisdn, telecom_cdrs.destination: kept in full by design")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None, environ: dict[str, str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    environ = dict(os.environ) if environ is None else environ
    if args.apply and args.dry_run:
        print("Pass either --dry-run or --apply, not both.", file=sys.stderr)
        return EXIT_ERROR
    if args.batch_size < 1:
        print("--batch-size must be at least 1.", file=sys.stderr)
        return EXIT_ERROR

    url = resolve_url(args.database_url, environ)
    if not url:
        print("No database URL: pass --database-url or set DATABASE_URL.", file=sys.stderr)
        return EXIT_ERROR
    try:
        make_url(url)
    except ArgumentError:
        print("The database URL could not be parsed.", file=sys.stderr)
        return EXIT_ERROR
    if args.apply:
        refusal = apply_refusal(url, args.confirm_host)
        if refusal:
            print(refusal, file=sys.stderr)
            return EXIT_ERROR

    engine = create_engine(url)
    try:
        results = apply(engine, args.batch_size) if args.apply else count(engine, args.batch_size)
    except SQLAlchemyError as exc:
        # The exception text can contain the URL or a value; print its class only.
        print(f"Database error: {type(exc).__name__}", file=sys.stderr)
        return EXIT_ERROR
    finally:
        engine.dispose()

    print(report(results, args.apply))
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
