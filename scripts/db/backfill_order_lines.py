#!/usr/bin/env python3
"""Check (and, optionally, fill) ``ecommerce_order_lines`` for older orders.

Gap review S4. Migration f6a7b8c9d0e1 created ``ecommerce_order_lines`` empty;
checkout writes the rows for new orders. Older orders keep their lines only in
the JSON column ``ecommerce_orders.items`` (a list of
``{sku, product_name, unit_price, quantity}``).

Migration b3c4d5e6f7a8 now copies those lines automatically at the next
production deploy, with the same rules as this script. Running this script is
optional: use the dry run afterwards to re-check that no order is missing its
line rows and to see, by order id, the orders whose JSON does not fit (the
migration skips them and logs only counts). ``--apply`` still works, for a
database still below revision b3c4d5e6f7a8.

* Dry run by default: prints how many orders have no line rows yet, how many of
  those it would fill, and the orders whose JSON does not fit the line shape
  (those are never written; fix or leave them by hand).
* ``--apply`` inserts the missing lines, ``--batch-size`` orders per
  transaction, so a long run can stop and be run again.
* Idempotent: an order that already has line rows is never touched, and a
  second run finds nothing to do. ``ecommerce_orders.items`` is only read.
* ``--apply`` on a server other than localhost also needs ``--confirm-host``
  with that exact host name.

The URL comes from ``--database-url``, else ``DATABASE_URL``. It is never
printed.

Usage::

    python scripts/db/backfill_order_lines.py                   # dry run
    python scripts/db/backfill_order_lines.py --apply --confirm-host db.example.com

Exit codes: 0 = done (dry run or applied), 2 = cannot run (no URL, table
missing, connection or query error).
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import (
    JSON,
    Column,
    Integer,
    MetaData,
    Numeric,
    String,
    Table,
    Text,
    create_engine,
    exists,
    inspect,
    select,
    text,
)
from sqlalchemy.engine import Connection, Engine, make_url
from sqlalchemy.exc import ArgumentError, SQLAlchemyError

EXIT_OK = 0
EXIT_ERROR = 2

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
STATEMENT_TIMEOUT = "120s"
DEFAULT_BATCH_SIZE = 500
SHOW_BAD_ORDERS = 20

# The two tables as this script needs them (frozen: no app import).
_meta = MetaData()
ORDERS = Table(
    "ecommerce_orders",
    _meta,
    Column("order_id", String(32), primary_key=True),
    Column("items", JSON),
)
LINES = Table(
    "ecommerce_order_lines",
    _meta,
    Column("id", Integer, primary_key=True),
    Column("order_id", String(32)),
    Column("line_no", Integer),
    Column("sku", Text),
    Column("product_name", Text),
    Column("unit_price", Numeric),
    Column("quantity", Integer),
)


@dataclass
class Summary:
    missing: int = 0  # orders with no line rows
    fillable: int = 0  # ... whose JSON fits the line shape and has at least one line
    empty: int = 0  # ... whose JSON is an empty list (nothing to write)
    bad: list[tuple[str, str]] = field(default_factory=list)  # (order_id, why)
    orders_filled: int = 0
    lines_inserted: int = 0


def parse_lines(items: Any) -> tuple[list[dict[str, Any]] | None, str]:
    """The order's line rows, or (None, reason) when the JSON doesn't fit the shape."""
    if not isinstance(items, list):
        return None, f"items is {type(items).__name__}, not a list"
    rows = []
    for n, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            return None, f"line {n} is not an object"
        sku, name, price, qty = (item.get(k) for k in ("sku", "product_name", "unit_price", "quantity"))
        if not isinstance(sku, str) or not sku:
            return None, f"line {n}: sku missing or not text"
        if not isinstance(name, str):
            return None, f"line {n}: product_name missing or not text"
        if isinstance(price, bool) or not isinstance(price, (int, float, str)):
            return None, f"line {n}: unit_price missing or not a number"
        try:
            unit_price = Decimal(str(price))
        except InvalidOperation:
            return None, f"line {n}: unit_price is not a number"
        if not unit_price.is_finite() or unit_price < 0:
            return None, f"line {n}: unit_price is negative or not finite"
        if isinstance(qty, bool) or not isinstance(qty, int) or qty <= 0:
            return None, f"line {n}: quantity missing or not a positive integer"
        rows.append({"line_no": n, "sku": sku, "product_name": name, "unit_price": unit_price, "quantity": qty})
    return rows, ""


def _missing_orders(conn: Connection, after: str, limit: int) -> list[tuple[str, Any]]:
    has_lines = exists().where(LINES.c.order_id == ORDERS.c.order_id)
    query = (
        select(ORDERS.c.order_id, ORDERS.c["items"])
        .where(~has_lines, ORDERS.c.order_id > after)
        .order_by(ORDERS.c.order_id)
        .limit(limit)
    )
    return [(row.order_id, row._mapping["items"]) for row in conn.execute(query)]


def _batches(engine: Engine, batch_size: int) -> Iterator[tuple[Connection, list[tuple[str, Any]]]]:
    """One transaction per batch of orders that have no line rows, in order_id order."""
    after = ""
    while True:
        with engine.begin() as conn:
            if conn.dialect.name == "postgresql":
                conn.execute(text(f"SET LOCAL statement_timeout = '{STATEMENT_TIMEOUT}'"))
            batch = _missing_orders(conn, after, batch_size)
            if not batch:
                return
            yield conn, batch
        after = batch[-1][0]


def run(engine: Engine, batch_size: int, apply: bool) -> Summary:
    summary = Summary()
    for conn, batch in _batches(engine, batch_size):
        to_insert = []
        for order_id, items in batch:
            summary.missing += 1
            rows, why = parse_lines(items)
            if rows is None:
                summary.bad.append((order_id, why))
            elif not rows:
                summary.empty += 1
            else:
                summary.fillable += 1
                to_insert.extend({"order_id": order_id, **row} for row in rows)
        if apply and to_insert:
            conn.execute(LINES.insert(), to_insert)
            summary.orders_filled += len({row["order_id"] for row in to_insert})
            summary.lines_inserted += len(to_insert)
    return summary


def report(summary: Summary, apply: bool) -> str:
    out = ["Order lines backfill " + ("(applied)" if apply else "(dry run: nothing written, pass --apply to insert)")]
    out.append(f"- orders with no line rows: {summary.missing}")
    out.append(f"- of those, JSON lines that fit: {summary.fillable}")
    out.append(f"- of those, empty JSON list (nothing to write): {summary.empty}")
    out.append(f"- of those, JSON that does not fit the line shape (skipped): {len(summary.bad)}")
    for order_id, why in summary.bad[:SHOW_BAD_ORDERS]:
        out.append(f"  - {order_id}: {why}")
    if len(summary.bad) > SHOW_BAD_ORDERS:
        out.append(f"  - ... and {len(summary.bad) - SHOW_BAD_ORDERS} more")
    if apply:
        out.append(f"- inserted: {summary.lines_inserted} lines for {summary.orders_filled} orders")
    return "\n".join(out)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--database-url", help="defaults to DATABASE_URL")
    parser.add_argument("--apply", action="store_true", help="insert the missing lines (default: dry run)")
    parser.add_argument("--confirm-host", help="required with --apply on a non-local server: its host name")
    parser.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE, help="orders per transaction")
    return parser


def apply_refusal(url: str, confirm_host: str | None) -> str | None:
    host = make_url(url).host or "localhost"
    if host in LOCAL_HOSTS or confirm_host == host:
        return None
    return "refusing to write to a non-local database server: pass --confirm-host with the server's host name"


def main(argv: Sequence[str] | None = None, environ: dict[str, str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    environ = dict(os.environ) if environ is None else environ
    url = args.database_url or environ.get("DATABASE_URL")
    if not url:
        print("No database URL: pass --database-url or set DATABASE_URL.", file=sys.stderr)
        return EXIT_ERROR
    if args.batch_size < 1:
        print("--batch-size must be at least 1.", file=sys.stderr)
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
        tables = set(inspect(engine).get_table_names())
        if not {ORDERS.name, LINES.name} <= tables:
            print("ecommerce_orders or ecommerce_order_lines not found: run the migrations first.", file=sys.stderr)
            return EXIT_ERROR
        summary = run(engine, args.batch_size, args.apply)
    except SQLAlchemyError as exc:
        # The exception text can contain the URL; print its class only.
        print(f"Database error: {type(exc).__name__}", file=sys.stderr)
        return EXIT_ERROR
    finally:
        engine.dispose()

    print(report(summary, args.apply))
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
