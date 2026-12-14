"""flights: available seats between 0 and the flight's capacity

Revision ID: a9b0c1d2e3f4
Revises: d1e2f3a4b5c6
Create Date: 2026-12-14 18:00:00.000000

Adds ``ck_flights_available_seats_within_capacity``:
``available_seats >= 0 AND available_seats <= total_seats``.

Migration c8d9e0f1a2b3 left this rule out because the OVERBOOKING_RACE demo
defect wrote a negative seat count on purpose. routers/bookings.py now
simulates that defect without writing a bad count (the booking is still
accepted with 201), and a cancel never restores more seats than the flight
holds, so no code path writes a value this CHECK refuses.

On PostgreSQL the CHECK is added NOT VALID: existing rows are not scanned, so
an old row with a negative or too high seat count can't fail the deploy, and
every new INSERT/UPDATE is checked. Validating old rows is a later,
owner-approved step::

    ALTER TABLE flights VALIDATE CONSTRAINT ck_flights_available_seats_within_capacity;

SQLite (local runs only) has no NOT VALID and no ALTER TABLE ... ADD
CONSTRAINT, so batch mode rebuilds the table.
"""

from typing import Sequence, Union

from alembic import op


revision: str = "a9b0c1d2e3f4"
down_revision: Union[str, Sequence[str], None] = "d1e2f3a4b5c6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Frozen copy of the condition declared in models/flight.py.
NAME = "ck_flights_available_seats_within_capacity"
CONDITION = "available_seats >= 0 AND available_seats <= total_seats"


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if _is_postgres():
        op.execute(f"ALTER TABLE flights ADD CONSTRAINT {NAME} CHECK ({CONDITION}) NOT VALID")
        return
    with op.batch_alter_table("flights") as batch_op:
        batch_op.create_check_constraint(NAME, CONDITION)


def downgrade() -> None:
    if _is_postgres():
        op.execute(f"ALTER TABLE flights DROP CONSTRAINT IF EXISTS {NAME}")
        return
    with op.batch_alter_table("flights") as batch_op:
        batch_op.drop_constraint(NAME, type_="check")
