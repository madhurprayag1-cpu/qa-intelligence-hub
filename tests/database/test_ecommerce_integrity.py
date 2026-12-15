"""E-commerce integrity constraints from migration e5f6a7b8c9d0 (gap review S4).

* ``ecommerce_orders.payment_transaction_id`` is unique.
* ``ecommerce_returns.sku`` references ``ecommerce_products.sku``.
* ``ecommerce_products.stock_quantity >= 0``.

On PostgreSQL (CI) ``db_rollback_session`` is the Alembic-migrated test
database, so these tests prove the migrated (NOT VALID) constraints refuse
every new bad row; offline it is the SQLite fixture built from the models.
Every write is rolled back.
"""

import importlib.util
import uuid
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import CheckConstraint, ForeignKeyConstraint, UniqueConstraint, text
from sqlalchemy.exc import IntegrityError

from app.models.ecommerce import EcomOrderModel, EcomProductModel, EcomReturnModel

MIGRATION = (
    Path(__file__).resolve().parents[2]
    / "backend"
    / "migrations"
    / "versions"
    / "e5f6a7b8c9d0_ecommerce_integrity_txn_unique_return_sku_fk_stock.py"
)


def _load_migration():
    spec = importlib.util.spec_from_file_location(f"_mig_{uuid.uuid4().hex}", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _tag() -> str:
    return uuid.uuid4().hex[:10].upper()


def _order(txn: str) -> EcomOrderModel:
    tag = _tag()
    return EcomOrderModel(
        order_id=f"ORD-S4-{tag}",
        customer_id="CUST-S4",
        customer_email="s4@example.test",
        items=[],
        status="PAYMENT_AUTHORIZED",
        subtotal=10,
        total_amount=10,
        shipping_address={},
        payment_transaction_id=txn,
    )


def _product(stock: int = 1) -> EcomProductModel:
    return EcomProductModel(
        sku=f"SKU-S4-{_tag()}", name="S4", category="test", price=Decimal("5.00"), stock_quantity=stock
    )


def _return(order_id: str, sku: str) -> EcomReturnModel:
    return EcomReturnModel(
        return_id=f"RET-S4-{_tag()}",
        order_id=order_id,
        sku=sku,
        quantity=1,
        reason="s4",
        refund_amount=Decimal("5.00"),
        status="DISBURSED",
    )


def _refused(db, *rows) -> str:
    with pytest.raises(IntegrityError) as refused:
        with db.begin_nested():
            db.add_all(rows)
            db.flush()
    return str(refused.value.orig)


def test_duplicate_payment_transaction_id_is_refused(db_rollback_session):
    db = db_rollback_session
    txn = f"TXN-EC-{_tag()}"
    with db.begin_nested():
        db.add(_order(txn))
        db.flush()
    message = _refused(db, _order(txn))
    # PostgreSQL names the constraint; SQLite names the column.
    assert "uq_ecommerce_orders_payment_transaction_id" in message or "payment_transaction_id" in message


def test_return_with_an_unknown_sku_is_refused(db_rollback_session):
    db = db_rollback_session
    order = _order(f"TXN-EC-{_tag()}")
    with db.begin_nested():
        db.add(order)
        db.flush()
    if db.bind.dialect.name != "postgresql":
        # The offline SQLite fixture does not enforce foreign keys (no PRAGMA
        # foreign_keys): check that the table declares it; CI (PostgreSQL) checks the refusal.
        ddl = db.execute(text("SELECT sql FROM sqlite_master WHERE name = 'ecommerce_returns'")).scalar_one()
        assert "fk_ecommerce_returns_sku_products" in ddl and "REFERENCES ecommerce_products (sku)" in ddl
        return
    message = _refused(db, _return(order.order_id, f"SKU-NOPE-{_tag()}"))
    assert "fk_ecommerce_returns_sku_products" in message


def test_return_of_a_catalog_product_is_accepted(db_rollback_session):
    db = db_rollback_session
    order, product = _order(f"TXN-EC-{_tag()}"), _product()
    with db.begin_nested():
        db.add_all([order, product])
        db.flush()
        db.add(_return(order.order_id, product.sku))
        db.flush()


def test_negative_stock_is_refused_and_zero_is_accepted(db_rollback_session):
    db = db_rollback_session
    assert "ck_ecommerce_products_stock_non_negative" in _refused(db, _product(stock=-1))
    product = _product(stock=2)
    with db.begin_nested():
        db.add(product)
        db.flush()
    with pytest.raises(IntegrityError) as refused:
        with db.begin_nested():
            product.stock_quantity = -1
            db.flush()
    assert "ck_ecommerce_products_stock_non_negative" in str(refused.value.orig)
    db.refresh(product)
    with db.begin_nested():
        product.stock_quantity = 0
        db.flush()


def test_new_constraints_are_validated_at_head_on_postgres(db_rollback_session):
    """PostgreSQL: the FK and the CHECK are added NOT VALID (old rows not scanned, see
    test_migration_ecommerce_integrity.py); migration a2b3c4d5e6f7 validates them on the
    clean test database. The UNIQUE is valid from the start."""
    db = db_rollback_session
    if db.bind.dialect.name != "postgresql":
        ddl = " ".join(row[0] or "" for row in db.execute(text("SELECT sql FROM sqlite_master")).all())
        assert "ck_ecommerce_products_stock_non_negative" in ddl
        return
    m = _load_migration()
    rows = dict(
        db.execute(
            text("SELECT conname, convalidated FROM pg_constraint WHERE conname = ANY(:names)"),
            {"names": [m.TXN_UNIQUE, m.SKU_FK, m.STOCK_CHECK]},
        ).all()
    )
    assert rows == {m.TXN_UNIQUE: True, m.SKU_FK: True, m.STOCK_CHECK: True}


def test_migration_constants_match_the_models():
    """alembic check ignores CHECKs and names: compare the migration's frozen copies with the models."""
    m = _load_migration()
    product_checks = {
        c.name: str(c.sqltext) for c in EcomProductModel.__table__.constraints if isinstance(c, CheckConstraint)
    }
    assert product_checks[m.STOCK_CHECK] == m.STOCK_CONDITION
    uniques = {
        c.name: [col.name for col in c.columns]
        for c in EcomOrderModel.__table__.constraints
        if isinstance(c, UniqueConstraint)
    }
    assert uniques[m.TXN_UNIQUE] == ["payment_transaction_id"]
    fks = {
        c.name: (c.column_keys, c.referred_table.name, c.ondelete)
        for c in EcomReturnModel.__table__.constraints
        if isinstance(c, ForeignKeyConstraint)
    }
    assert fks[m.SKU_FK] == (["sku"], "ecommerce_products", "RESTRICT")
