"""data: backfill ecommerce_order_lines from ecommerce_orders.items (automated)

Revision ID: b3c4d5e6f7a8
Revises: a2b3c4d5e6f7
Create Date: 2026-12-15 20:00:00.000000

Gap review S4, part 2. Migration f6a7b8c9d0e1 created ``ecommerce_order_lines``
empty and checkout writes it for new orders. This revision copies the lines of
older orders from the JSON column ``ecommerce_orders.items`` at the next
production deploy (``backend/vercel_migrate.py``), so nobody has to run
``scripts/db/backfill_order_lines.py --apply`` by hand.

Same mapping and rules as that script (``parse_lines`` below is a frozen copy;
a test keeps the two equal):

* only orders with NO row in ``ecommerce_order_lines`` are read, so orders
  checkout already dual-wrote are untouched and a second run inserts nothing;
* ``line_no`` is the 1-based position in the JSON list; ``sku``,
  ``product_name``, ``unit_price``, ``quantity`` are copied as they are;
* all or nothing per order: if any line of an order does not fit (not an
  object, missing/empty sku, missing product_name, price negative or not a
  number, quantity not a positive integer) or ``items`` is not a list, the
  whole order is skipped. Writing only its valid lines would leave gaps or
  shift ``line_no`` away from the JSON positions. The order keeps its JSON;
  the script's dry run lists such orders by id;
* additive only: it never updates or deletes ``ecommerce_orders`` and never
  changes ``items`` (dropping that column is a later, separate step).

Orders are read in keyset batches of ``BATCH_SIZE`` (by ``order_id``) and each
batch is one multi-row INSERT, so no single statement grows with the table.
On PostgreSQL each batch runs in a SAVEPOINT: if an insert still fails (for
example a line row written concurrently), the batch is retried order by order
and an order that fails is skipped and counted, never failing the deploy. On
other dialects (SQLite) each order is one multi-VALUES INSERT, which a failure
backs out as a whole, and is skipped the same way.
Only ``lock_timeout`` / ``statement_timeout`` (live traffic, not old data)
fail the build, like any other blocked migration; nothing is applied and the
next deploy retries. Only counts are logged, never order ids or line values.

Runs on any dialect (PostgreSQL in production, SQLite for local tests);
skipped in offline (``--sql``) mode.

downgrade() does nothing, on purpose: a backfilled row cannot be told apart
from one checkout wrote, so deleting "this revision's rows" could delete real
dual-written lines. Nothing is lost by keeping them: ``ecommerce_orders.items``
still holds every line, and the table itself is dropped by f6a7b8c9d0e1's
downgrade.
"""

from __future__ import annotations

import logging
from decimal import Decimal, InvalidOperation
from typing import Any, Sequence, Union

import sqlalchemy as sa
from alembic import context, op

revision: str = "b3c4d5e6f7a8"
down_revision: Union[str, Sequence[str], None] = "a2b3c4d5e6f7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

log = logging.getLogger("alembic.runtime.migration")

BATCH_SIZE = 500

# lock_not_available (lock_timeout) and query_canceled (statement_timeout).
TRANSIENT_SQLSTATES = frozenset({"55P03", "57014"})

# The two tables as this revision needs them (frozen: no app import).
_meta = sa.MetaData()
ORDERS = sa.Table(
    "ecommerce_orders",
    _meta,
    sa.Column("order_id", sa.String(32), primary_key=True),
    sa.Column("items", sa.JSON),
)
LINES = sa.Table(
    "ecommerce_order_lines",
    _meta,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column("order_id", sa.String(32)),
    sa.Column("line_no", sa.Integer),
    sa.Column("sku", sa.Text),
    sa.Column("product_name", sa.Text),
    sa.Column("unit_price", sa.Numeric),
    sa.Column("quantity", sa.Integer),
)


def _say(level: int, message: str, *args: Any) -> None:
    """Log a line. vercel_migrate.py configures no logging, so there the line is
    printed instead, to show up in the Vercel build log."""
    if _has_real_handler() and log.isEnabledFor(level):
        log.log(level, message, *args)
    else:
        print("[QAH] " + (message % args), flush=True)


def _has_real_handler() -> bool:
    logger: logging.Logger | None = log
    while logger is not None:
        if any(not isinstance(h, logging.NullHandler) for h in logger.handlers):
            return True
        logger = logger.parent if logger.propagate else None
    return False


def parse_lines(items: Any) -> list[dict[str, Any]] | None:
    """The order's line rows, or None when the JSON does not fit the line shape.

    Frozen copy of ``parse_lines`` in scripts/db/backfill_order_lines.py
    (without the reason text, which is not logged here).
    """
    if not isinstance(items, list):
        return None
    rows = []
    for n, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            return None
        sku, name, price, qty = (item.get(k) for k in ("sku", "product_name", "unit_price", "quantity"))
        if not isinstance(sku, str) or not sku:
            return None
        if not isinstance(name, str):
            return None
        if isinstance(price, bool) or not isinstance(price, (int, float, str)):
            return None
        try:
            unit_price = Decimal(str(price))
        except InvalidOperation:
            return None
        if not unit_price.is_finite() or unit_price < 0:
            return None
        if isinstance(qty, bool) or not isinstance(qty, int) or qty <= 0:
            return None
        rows.append({"line_no": n, "sku": sku, "product_name": name, "unit_price": unit_price, "quantity": qty})
    return rows


def _sqlstate(exc: BaseException) -> str | None:
    orig = getattr(exc, "orig", None)
    return getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)


def _missing_orders(conn: sa.engine.Connection, after: str | None, limit: int) -> list[tuple[str, Any]]:
    """Next batch of orders with no line rows, in order_id order."""
    has_lines = sa.exists().where(LINES.c.order_id == ORDERS.c.order_id)
    query = sa.select(ORDERS.c.order_id, ORDERS.c["items"]).where(~has_lines)
    if after is not None:
        query = query.where(ORDERS.c.order_id > after)
    query = query.order_by(ORDERS.c.order_id).limit(limit)
    return [(row[0], row[1]) for row in conn.execute(query)]


def _insert(conn: sa.engine.Connection, rows: list[dict[str, Any]]) -> None:
    """Insert ``rows`` all or nothing, leaving the transaction usable on failure.

    PostgreSQL: a SAVEPOINT around the (multi-row) INSERT. Other dialects
    (SQLite in tests) get no SAVEPOINT, so the rows go in one multi-VALUES
    statement, which a failure backs out as a whole.
    """
    if conn.dialect.name != "postgresql":
        conn.execute(LINES.insert().values(rows))
        return
    savepoint = conn.begin_nested()
    try:
        conn.execute(LINES.insert(), rows)
    except sa.exc.DBAPIError:
        savepoint.rollback()
        raise
    savepoint.commit()


def _insert_orders(conn: sa.engine.Connection, per_order: list[list[dict[str, Any]]], counts: dict[str, int]) -> None:
    """Insert one batch of orders' lines; an order whose insert fails is skipped and counted."""
    if conn.dialect.name == "postgresql":
        try:
            _insert(conn, [row for rows in per_order for row in rows])
        except sa.exc.DBAPIError as exc:
            if _sqlstate(exc) in TRANSIENT_SQLSTATES:
                raise
        else:
            counts["orders_backfilled"] += len(per_order)
            counts["lines_inserted"] += sum(len(rows) for rows in per_order)
            return
    for rows in per_order:  # order by order: skip only the ones that fail
        try:
            _insert(conn, rows)
        except sa.exc.DBAPIError as exc:
            if _sqlstate(exc) in TRANSIENT_SQLSTATES:
                raise
            # The exception text can quote row values: log its class only.
            _say(logging.WARNING, "backfill order lines: one order skipped, its insert failed (%s)", type(exc).__name__)
            counts["orders_skipped"] += 1
            continue
        counts["orders_backfilled"] += 1
        counts["lines_inserted"] += len(rows)


def backfill(conn: sa.engine.Connection, batch_size: int = BATCH_SIZE) -> dict[str, int]:
    """Insert the JSON lines of every order that has no line rows; returns counts only."""
    counts = {"orders_backfilled": 0, "lines_inserted": 0, "orders_skipped": 0, "orders_empty": 0}
    after: str | None = None
    while True:
        batch = _missing_orders(conn, after, batch_size)
        per_order: list[list[dict[str, Any]]] = []
        for order_id, items in batch:
            rows = parse_lines(items)
            if rows is None:
                counts["orders_skipped"] += 1
            elif not rows:
                counts["orders_empty"] += 1
            else:
                per_order.append([{"order_id": order_id, **row} for row in rows])
        if per_order:
            _insert_orders(conn, per_order, counts)
        if len(batch) < batch_size:
            return counts
        after = batch[-1][0]


def upgrade() -> None:
    if context.is_offline_mode():
        _say(logging.INFO, "backfill order lines: offline (--sql) mode, skipped")
        return
    conn = op.get_bind()
    counts = backfill(conn)
    _say(
        logging.INFO,
        "backfill order lines: %d orders backfilled, %d lines inserted, %d orders skipped "
        "(JSON does not fit the line shape; see scripts/db/backfill_order_lines.py dry run), "
        "%d orders with an empty item list",
        counts["orders_backfilled"],
        counts["lines_inserted"],
        counts["orders_skipped"],
        counts["orders_empty"],
    )


def downgrade() -> None:
    # Deliberately a no-op: backfilled rows cannot be told apart from rows
    # checkout dual-wrote, and ecommerce_orders.items still holds every line.
    # The table itself is dropped by f6a7b8c9d0e1's downgrade.
    pass
