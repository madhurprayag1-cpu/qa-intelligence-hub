"""Migration e5f6a7b8c9d0 on a database that already holds data (gap review S4).

A production database may already hold duplicate payment transaction IDs
(they came from a timestamp), returns with an unknown SKU and negative stock
(the old OVERSELLING_RACE simulation). The upgrade must neither fail on those
rows nor change them: the UNIQUE constraint is skipped with a warning, the FK
and the CHECK are added NOT VALID (PostgreSQL). On clean data the UNIQUE
constraint is created.

Runs on a throwaway local PostgreSQL database when the suite uses PostgreSQL
(CI), otherwise on a throwaway SQLite file.
"""

import logging
import uuid

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url

from app.core.config import settings
from app.db.database import engine
from tests.database.test_migration_roundtrip import MIGRATIONS_DIR, _scratch_database_allowed

REVISION = "e5f6a7b8c9d0"
PREVIOUS = "a9b0c1d2e3f4"
TXN_UNIQUE = "uq_ecommerce_orders_payment_transaction_id"


@pytest.fixture()
def scratch_url(monkeypatch, tmp_path):
    if engine.dialect.name == "postgresql":
        assert _scratch_database_allowed(), "refusing to create a scratch database on a non-local server"
        base_url = make_url(settings.database_url)
        name = f"{base_url.database}_s4_{uuid.uuid4().hex[:8]}"
        admin = create_engine(base_url, isolation_level="AUTOCOMMIT")
        with admin.connect() as conn:
            conn.execute(text(f'CREATE DATABASE "{name}"'))
        url = base_url.set(database=name).render_as_string(hide_password=False)
        monkeypatch.setattr(settings, "database_url", url)
        try:
            yield url
        finally:
            with admin.connect() as conn:
                conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
            admin.dispose()
    else:
        url = f"sqlite:///{tmp_path / 's4.db'}"
        monkeypatch.setattr(settings, "database_url", url)
        yield url


@pytest.fixture()
def alembic_config():
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    return config


def _insert_legacy_rows(url: str, duplicate_txn: bool) -> None:
    db = create_engine(url)
    try:
        with db.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO ecommerce_products (sku, name, category, price, stock_quantity, weight_kg, is_active) "
                    "VALUES ('SKU-OLD-NEG', 'Oversold', 'test', 5, -2, 0.5, true)"
                )
            )
            for n in (1, 2):
                txn = "TXN-EC-1734260000.5" if duplicate_txn else f"TXN-EC-1734260000.{n}"
                conn.execute(
                    text(
                        "INSERT INTO ecommerce_orders (order_id, customer_id, customer_email, items, status, subtotal, "
                        "discount_amount, shipping_cost, tax_amount, total_amount, shipping_tier, shipping_address, "
                        "payment_transaction_id) VALUES (:oid, 'C', 'c@example.test', '[]', 'PAYMENT_AUTHORIZED', "
                        "10, 0, 0, 0, 10, 'STANDARD', '{}', :txn)"
                    ),
                    {"oid": f"ORD-OLD-{n}", "txn": txn},
                )
            conn.execute(
                text(
                    "INSERT INTO ecommerce_returns (return_id, order_id, sku, quantity, reason, refund_amount, status) "
                    "VALUES ('RMA-OLD-1', 'ORD-OLD-1', 'SKU-AUTO-RETURN', 1, 'old', 5, 'DISBURSED')"
                )
            )
    finally:
        db.dispose()


def _state(url: str):
    db = create_engine(url)
    try:
        uniques = {u["name"] for u in inspect(db).get_unique_constraints("ecommerce_orders")}
        with db.connect() as conn:
            txns = sorted(conn.execute(text("SELECT payment_transaction_id FROM ecommerce_orders")).scalars())
            stock = conn.execute(
                text("SELECT stock_quantity FROM ecommerce_products WHERE sku = 'SKU-OLD-NEG'")
            ).scalar_one()
            ret_sku = conn.execute(
                text("SELECT sku FROM ecommerce_returns WHERE return_id = 'RMA-OLD-1'")
            ).scalar_one_or_none()
        return uniques, txns, stock, ret_sku
    finally:
        db.dispose()


def test_upgrade_with_legacy_bad_rows_neither_fails_nor_rewrites_them(scratch_url, alembic_config, caplog):
    if engine.dialect.name != "postgresql":
        # SQLite rebuilds the table and has no NOT VALID: old negative stock
        # would break the copy. Only the duplicate-ID path applies offline.
        command.upgrade(alembic_config, PREVIOUS)
        _insert_legacy_rows(scratch_url, duplicate_txn=True)
        db = create_engine(scratch_url)
        with db.begin() as conn:
            conn.execute(text("UPDATE ecommerce_products SET stock_quantity = 0"))
            conn.execute(text("DELETE FROM ecommerce_returns"))
        db.dispose()
    else:
        command.upgrade(alembic_config, PREVIOUS)
        _insert_legacy_rows(scratch_url, duplicate_txn=True)

    with caplog.at_level(logging.WARNING, logger="alembic.runtime.migration"):
        command.upgrade(alembic_config, REVISION)
    assert any(TXN_UNIQUE in r.getMessage() and "not created" in r.getMessage() for r in caplog.records)

    uniques, txns, stock, ret_sku = _state(scratch_url)
    assert TXN_UNIQUE not in uniques
    assert txns == ["TXN-EC-1734260000.5", "TXN-EC-1734260000.5"]  # nothing rewritten
    if engine.dialect.name == "postgresql":
        assert (stock, ret_sku) == (-2, "SKU-AUTO-RETURN")  # NOT VALID: old rows kept as they were

    command.downgrade(alembic_config, PREVIOUS)
    command.upgrade(alembic_config, REVISION)


def test_upgrade_on_clean_data_creates_the_unique_constraint(scratch_url, alembic_config):
    command.upgrade(alembic_config, PREVIOUS)
    _insert_legacy_rows(scratch_url, duplicate_txn=False)
    if engine.dialect.name != "postgresql":
        db = create_engine(scratch_url)
        with db.begin() as conn:
            conn.execute(text("UPDATE ecommerce_products SET stock_quantity = 0"))
            conn.execute(text("DELETE FROM ecommerce_returns"))
        db.dispose()
    command.upgrade(alembic_config, REVISION)
    assert TXN_UNIQUE in _state(scratch_url)[0]
    command.downgrade(alembic_config, PREVIOUS)
    assert TXN_UNIQUE not in _state(scratch_url)[0]
