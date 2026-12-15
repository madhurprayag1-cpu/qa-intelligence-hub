"""payments: at most one active payment per booking (partial unique index)

Revision ID: c4d5e6f7a8b9
Revises: b3c4d5e6f7a8
Create Date: 2026-12-15 22:00:00.000000

Roadmap P1-4. POST /payments (routers/payments.py) refuses a second payment
while the booking already has an "active" one, and serialises attempts with a
row lock on the booking. This revision makes the database enforce the same
rule, so no code path (another route, a script, a missed lock) can store two:

    CREATE UNIQUE INDEX uq_payments_one_active_per_booking
        ON payments (booking_id)
        WHERE status IN ('PENDING', 'PROCESSING', 'AUTHENTICATED', 'PAID', 'AUTHORIZED')

"Active" is exactly ``ACTIVE_PAYMENT_STATUSES`` of routers/payments.py (frozen
here; a test keeps the two equal). FAILED, DECLINED, CANCELLED, TIMEOUT and
REFUNDED payments are finished, so retries after them stay allowed.

Data safety (it never changes a row):

* Before creating the index it locks ``payments`` in SHARE mode (reads go on;
  writes wait, and ``lock_timeout`` bounds the wait) and counts bookings with
  more than one active payment. If there are any, it raises
  ``DuplicateActivePayments`` with COUNTS ONLY (bookings affected, active
  payments involved, by status) and nothing is applied: no row is deleted or
  modified and the deploy's single migration transaction rolls back.
  The owner resolves those rows (decide which payment stays active) and the
  next run creates the index.
* The SHARE lock is held until the transaction ends, so no payment can be
  written between the check and the index build.

Backward compatible with the code still serving during the deploy: that code
never writes a second active payment for a booking, so it never hits the index.
Plain (not CONCURRENTLY) because vercel_migrate.py runs every revision in one
transaction; at today's volume the build takes well under a second.

downgrade() drops the index (no data involved).
"""

from __future__ import annotations

import logging
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import context, op

revision: str = "c4d5e6f7a8b9"
down_revision: Union[str, Sequence[str], None] = "b3c4d5e6f7a8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

log = logging.getLogger("alembic.runtime.migration")

INDEX_NAME = "uq_payments_one_active_per_booking"
TABLE = "payments"
# Frozen copy of routers/payments.py ACTIVE_PAYMENT_STATUSES (no app import).
ACTIVE_PAYMENT_STATUSES = ("PENDING", "PROCESSING", "AUTHENTICATED", "PAID", "AUTHORIZED")
ACTIVE_WHERE = "status IN ({})".format(", ".join(f"'{s}'" for s in ACTIVE_PAYMENT_STATUSES))


class DuplicateActivePayments(RuntimeError):
    """Existing rows break the rule; the migration refuses instead of changing data."""


def duplicate_summary(bind) -> tuple[int, int, dict[str, int]]:
    """(bookings with >1 active payment, active payments on them, {status: count}). Counts only."""
    rows = bind.execute(
        sa.text(
            "SELECT p.status, count(*) FROM payments p "  # noqa: S608 - constant SQL
            f"WHERE p.{ACTIVE_WHERE} AND p.booking_id IN ("
            f"  SELECT booking_id FROM payments WHERE {ACTIVE_WHERE} "
            "  GROUP BY booking_id HAVING count(*) > 1"
            ") GROUP BY p.status ORDER BY p.status"
        )
    ).all()
    by_status = {status: int(n) for status, n in rows}
    if not by_status:
        return 0, 0, {}
    bookings = bind.execute(
        sa.text(
            "SELECT count(*) FROM ("  # noqa: S608 - constant SQL
            f"  SELECT booking_id FROM payments WHERE {ACTIVE_WHERE} "
            "  GROUP BY booking_id HAVING count(*) > 1"
            ") d"
        )
    ).scalar_one()
    return int(bookings), sum(by_status.values()), by_status


def refusal_message(bookings: int, payments: int, by_status: dict[str, int]) -> str:
    statuses = ", ".join(f"{status}={n}" for status, n in by_status.items())
    return (
        f"Refusing to create {INDEX_NAME}: {bookings} booking(s) already have more than one "
        f"active payment ({payments} active payments in total; by status: {statuses}). "
        f"Active means status in {', '.join(ACTIVE_PAYMENT_STATUSES)}. "
        "This migration never deletes or changes data and nothing was applied. "
        "Decide which payment stays active for each of those bookings, mark the others "
        "finished (for example CANCELLED), then run the migration again."
    )


def upgrade() -> None:
    if not context.is_offline_mode():
        bind = op.get_bind()
        if bind.dialect.name == "postgresql":
            # Writes wait (bounded by lock_timeout); reads continue. Held to the end
            # of the transaction, so the check below stays true for the index build.
            op.execute(sa.text(f"LOCK TABLE {TABLE} IN SHARE MODE"))
        bookings, payments, by_status = duplicate_summary(bind)
        if bookings:
            message = refusal_message(bookings, payments, by_status)
            log.error(message)
            raise DuplicateActivePayments(message)
    op.create_index(
        INDEX_NAME,
        TABLE,
        ["booking_id"],
        unique=True,
        postgresql_where=sa.text(ACTIVE_WHERE),
        sqlite_where=sa.text(ACTIVE_WHERE),
    )


def downgrade() -> None:
    op.drop_index(INDEX_NAME, table_name=TABLE)
