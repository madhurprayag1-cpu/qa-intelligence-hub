"""restrict deletes of parents that own billing, refund and clinical records

Revision ID: b5c6d7e8f9a0
Revises: f3b4c5d6e7f8
Create Date: 2026-12-14 00:00:00.000000

Deleting a subscriber, order or patient used to cascade into call/billing
records, returns/refunds and clinical rows. Those records must be kept, so the
foreign keys now use ON DELETE RESTRICT: deleting a parent that still has such
children fails instead of erasing them.

The constraints were created unnamed in d4e5f6a7b8c9, so PostgreSQL named them
``<table>_<column>_fkey``. Batch mode with a matching naming convention lets
SQLite (which has no ALTER CONSTRAINT and keeps the FKs unnamed) recreate the
table with the same result; on PostgreSQL batch mode issues plain ALTERs.
"""

from typing import Sequence, Union

from alembic import op


revision: str = "b5c6d7e8f9a0"
down_revision: Union[str, Sequence[str], None] = "f3b4c5d6e7f8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# (child table, child column, parent table, parent column)
_FOREIGN_KEYS = (
    ("telecom_cdrs", "msisdn", "telecom_subscribers", "msisdn"),
    ("ecommerce_returns", "order_id", "ecommerce_orders", "order_id"),
    ("healthcare_observations", "patient_id", "healthcare_patients", "id"),
    ("healthcare_appointments", "patient_id", "healthcare_patients", "id"),
)

# Same pattern PostgreSQL uses for unnamed foreign keys.
_NAMING_CONVENTION = {"fk": "%(table_name)s_%(column_0_name)s_fkey"}


def _set_ondelete(ondelete: str) -> None:
    for table, column, parent_table, parent_column in _FOREIGN_KEYS:
        name = f"{table}_{column}_fkey"
        with op.batch_alter_table(table, naming_convention=_NAMING_CONVENTION) as batch_op:
            batch_op.drop_constraint(name, type_="foreignkey")
            batch_op.create_foreign_key(
                name,
                parent_table,
                [column],
                [parent_column],
                ondelete=ondelete,
            )


def upgrade() -> None:
    _set_ondelete("RESTRICT")


def downgrade() -> None:
    _set_ondelete("CASCADE")
