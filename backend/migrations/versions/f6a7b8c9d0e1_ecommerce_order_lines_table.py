"""ecommerce: order lines table (dual-written by checkout, no data copied)

Revision ID: f6a7b8c9d0e1
Revises: e5f6a7b8c9d0
Create Date: 2026-12-15 12:00:00.000000

Gap review S4 (additive part). ``ecommerce_orders.items`` (JSON) holds an
order's lines. This revision adds ``ecommerce_order_lines``, one row per line;
checkout now writes both, and every read still uses the JSON column.

The migration creates an empty table: it does NOT copy existing orders' lines.
The owner fills them later, in batches, with::

    python scripts/db/backfill_order_lines.py            # dry run: counts only
    python scripts/db/backfill_order_lines.py --apply

Dropping ``ecommerce_orders.items`` is a later, separate step, once the
backfill has run and the reads use this table.

``sku`` has no foreign key to ``ecommerce_products``: checkout accepts a SKU
that is not in the catalog, so the key would reject new orders, not only old
rows (NOT VALID only skips old rows). ``sku`` and ``product_name`` are TEXT and
``unit_price`` is an unbounded NUMERIC, because the JSON lines they mirror have
no length or precision limit.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "f6a7b8c9d0e1"
down_revision: Union[str, Sequence[str], None] = "e5f6a7b8c9d0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Frozen copies of what models/ecommerce.py declares.
TABLE = "ecommerce_order_lines"
CHECKS = (
    ("ck_ecommerce_order_lines_line_no_positive", "line_no >= 1"),
    ("ck_ecommerce_order_lines_unit_price_non_negative", "unit_price >= 0"),
    ("ck_ecommerce_order_lines_quantity_positive", "quantity > 0"),
)


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("order_id", sa.String(length=32), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("sku", sa.Text(), nullable=False),
        sa.Column("product_name", sa.Text(), nullable=False),
        sa.Column("unit_price", sa.Numeric(), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["order_id"],
            ["ecommerce_orders.order_id"],
            name="fk_ecommerce_order_lines_order_id",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("order_id", "line_no", name="uq_ecommerce_order_lines_order_line_no"),
        *(sa.CheckConstraint(condition, name=name) for name, condition in CHECKS),
    )


def downgrade() -> None:
    op.drop_table(TABLE)
