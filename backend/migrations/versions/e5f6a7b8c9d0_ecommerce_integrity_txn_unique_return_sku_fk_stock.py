"""ecommerce: unique payment transaction IDs, return SKU foreign key, stock >= 0

Revision ID: e5f6a7b8c9d0
Revises: a9b0c1d2e3f4
Create Date: 2026-12-15 09:00:00.000000

Gap review S4 (safe part).

1. ``ecommerce_orders.payment_transaction_id`` is UNIQUE
   (``uq_ecommerce_orders_payment_transaction_id``). Checkout used to build the
   ID from a timestamp, which two orders could share; routers/ecommerce.py now
   uses a random UUID. A UNIQUE constraint can't be NOT VALID, so on a database
   that already holds duplicate IDs it is skipped with a warning instead of
   failing the deploy, and no row is changed. The owner then resolves the
   duplicates and runs::

       ALTER TABLE ecommerce_orders ADD CONSTRAINT uq_ecommerce_orders_payment_transaction_id
           UNIQUE (payment_transaction_id);

2. ``ecommerce_returns.sku`` references ``ecommerce_products.sku``
   (``fk_ecommerce_returns_sku_products``, ON DELETE RESTRICT).

3. ``ecommerce_products.stock_quantity >= 0``
   (``ck_ecommerce_products_stock_non_negative``). Migration c8d9e0f1a2b3 left
   it out because the OVERSELLING_RACE demo defect wrote negative stock;
   routers/ecommerce.py now shows that defect in the API only and stores 0.

On PostgreSQL the foreign key and the CHECK are added NOT VALID: existing rows
are not scanned or rewritten, so an old return with an unknown SKU or an old
negative stock count can't fail the deploy, and every new INSERT/UPDATE is
checked. Validating old rows is a later, owner-approved step::

    ALTER TABLE ecommerce_returns VALIDATE CONSTRAINT fk_ecommerce_returns_sku_products;
    ALTER TABLE ecommerce_products VALIDATE CONSTRAINT ck_ecommerce_products_stock_non_negative;

SQLite (local runs only) has no NOT VALID and no ALTER TABLE ... ADD
CONSTRAINT, so batch mode rebuilds the tables.
"""

import logging
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "e5f6a7b8c9d0"
down_revision: Union[str, Sequence[str], None] = "a9b0c1d2e3f4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

log = logging.getLogger("alembic.runtime.migration")

# Frozen copies of what models/ecommerce.py declares.
TXN_UNIQUE = "uq_ecommerce_orders_payment_transaction_id"
SKU_FK = "fk_ecommerce_returns_sku_products"
STOCK_CHECK = "ck_ecommerce_products_stock_non_negative"
STOCK_CONDITION = "stock_quantity >= 0"


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _duplicate_transaction_ids() -> int:
    return (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT count(*) FROM (SELECT 1 FROM ecommerce_orders GROUP BY payment_transaction_id "
                "HAVING count(*) > 1) AS duplicates"
            )
        )
        .scalar_one()
    )


def _has_txn_unique() -> bool:
    uniques = sa.inspect(op.get_bind()).get_unique_constraints("ecommerce_orders")
    return any(u["name"] == TXN_UNIQUE for u in uniques)


def upgrade() -> None:
    duplicates = _duplicate_transaction_ids()
    if duplicates:
        log.warning(
            "ecommerce_orders holds %d duplicate payment_transaction_id values: %s not created. "
            "Resolve the duplicates, then add the constraint by hand (see this migration's docstring).",
            duplicates,
            TXN_UNIQUE,
        )

    if _is_postgres():
        if not duplicates:
            op.create_unique_constraint(TXN_UNIQUE, "ecommerce_orders", ["payment_transaction_id"])
        op.execute(
            f"ALTER TABLE ecommerce_returns ADD CONSTRAINT {SKU_FK} FOREIGN KEY (sku) "
            "REFERENCES ecommerce_products (sku) ON DELETE RESTRICT NOT VALID"
        )
        op.execute(f"ALTER TABLE ecommerce_products ADD CONSTRAINT {STOCK_CHECK} CHECK ({STOCK_CONDITION}) NOT VALID")
        return

    if not duplicates:
        with op.batch_alter_table("ecommerce_orders") as batch_op:
            batch_op.create_unique_constraint(TXN_UNIQUE, ["payment_transaction_id"])
    with op.batch_alter_table("ecommerce_returns") as batch_op:
        batch_op.create_foreign_key(SKU_FK, "ecommerce_products", ["sku"], ["sku"], ondelete="RESTRICT")
    with op.batch_alter_table("ecommerce_products") as batch_op:
        batch_op.create_check_constraint(STOCK_CHECK, STOCK_CONDITION)


def downgrade() -> None:
    has_unique = _has_txn_unique()
    if _is_postgres():
        op.execute(f"ALTER TABLE ecommerce_products DROP CONSTRAINT IF EXISTS {STOCK_CHECK}")
        op.execute(f"ALTER TABLE ecommerce_returns DROP CONSTRAINT IF EXISTS {SKU_FK}")
        if has_unique:
            op.drop_constraint(TXN_UNIQUE, "ecommerce_orders", type_="unique")
        return

    with op.batch_alter_table("ecommerce_products") as batch_op:
        batch_op.drop_constraint(STOCK_CHECK, type_="check")
    with op.batch_alter_table("ecommerce_returns") as batch_op:
        batch_op.drop_constraint(SKU_FK, type_="foreignkey")
    if has_unique:
        with op.batch_alter_table("ecommerce_orders") as batch_op:
            batch_op.drop_constraint(TXN_UNIQUE, type_="unique")
