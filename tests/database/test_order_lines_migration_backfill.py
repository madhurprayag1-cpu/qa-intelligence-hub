"""Migration f6a7b8c9d0e1 and scripts/db/backfill_order_lines.py (gap review S4).

* the migration creates ``ecommerce_order_lines`` empty: existing orders keep
  their JSON lines and get no rows; downgrade drops only the new table;
* the backfill dry run counts orders without line rows and lists JSON that
  does not fit ``{sku, product_name, unit_price, quantity}``, writing nothing;
* ``--apply`` inserts those lines (in batches) equal to the JSON, skips the
  misfits, never changes ``ecommerce_orders``, and a second run does nothing;
* ``--apply`` refuses a non-local server without ``--confirm-host``.

Runs on a throwaway local PostgreSQL database when the suite uses PostgreSQL
(CI), otherwise on a throwaway SQLite file.
"""

from __future__ import annotations

import importlib.util
import json
import sys
import uuid
from decimal import Decimal
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url

from app.core.config import settings
from app.db.database import engine
from tests.database.test_migration_roundtrip import MIGRATIONS_DIR, _scratch_database_allowed

REVISION = "f6a7b8c9d0e1"
PREVIOUS = "e5f6a7b8c9d0"
TABLE = "ecommerce_order_lines"

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "db" / "backfill_order_lines.py"
_spec = importlib.util.spec_from_file_location("backfill_order_lines", SCRIPT)
backfill = importlib.util.module_from_spec(_spec)
sys.modules["backfill_order_lines"] = backfill  # dataclasses resolve annotations through sys.modules
_spec.loader.exec_module(backfill)

GOOD = [
    {"sku": "SKU-A", "product_name": "Alpha", "unit_price": 19.99, "quantity": 2},
    {"sku": "SKU-B", "product_name": "Beta", "unit_price": 5, "quantity": 1},
]
LEGACY = {
    "ORD-OLD-1": GOOD,
    "ORD-OLD-2": [GOOD[0]],
    "ORD-OLD-3": [GOOD[1]],
    "ORD-OLD-EMPTY": [],
    "ORD-OLD-BAD-SHAPE": [{"sku": "SKU-1", "quantity": 1}],  # what the volume test writes
    "ORD-OLD-BAD-QTY": [{"sku": "SKU-C", "product_name": "C", "unit_price": 1.0, "quantity": 0}],
    "ORD-OLD-NOT-LIST": {"sku": "SKU-D"},
}


@pytest.fixture()
def scratch_url(monkeypatch, tmp_path):
    if engine.dialect.name == "postgresql":
        assert _scratch_database_allowed(), "refusing to create a scratch database on a non-local server"
        base_url = make_url(settings.database_url)
        name = f"{base_url.database}_lines_{uuid.uuid4().hex[:8]}"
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
        url = f"sqlite:///{tmp_path / 'lines.db'}"
        monkeypatch.setattr(settings, "database_url", url)
        yield url


@pytest.fixture()
def alembic_config():
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    return config


def _insert_orders(url: str, orders: dict) -> None:
    db = create_engine(url)
    try:
        with db.begin() as conn:
            for n, (order_id, items) in enumerate(orders.items()):
                conn.execute(
                    text(
                        "INSERT INTO ecommerce_orders (order_id, customer_id, customer_email, items, status, subtotal, "
                        "discount_amount, shipping_cost, tax_amount, total_amount, shipping_tier, shipping_address, "
                        "payment_transaction_id) VALUES (:oid, 'C', 'c@example.test', :items, 'PAYMENT_AUTHORIZED', "
                        "10, 0, 0, 0, 10, 'STANDARD', '{}', :txn)"
                    ),
                    {"oid": order_id, "items": json.dumps(items), "txn": f"TXN-LINES-{n}"},
                )
    finally:
        db.dispose()


def _query(url: str, sql: str) -> list[tuple]:
    db = create_engine(url)
    try:
        with db.connect() as conn:
            return [tuple(row) for row in conn.execute(text(sql))]
    finally:
        db.dispose()


def _orders_snapshot(url: str) -> list[tuple]:
    return _query(url, "SELECT order_id, CAST(items AS TEXT), total_amount FROM ecommerce_orders ORDER BY order_id")


def _lines(url: str) -> list[tuple]:
    rows = _query(
        url,
        f"SELECT order_id, line_no, sku, product_name, unit_price, quantity FROM {TABLE} ORDER BY order_id, line_no",
    )
    return [(o, n, s, p, Decimal(str(u)), q) for o, n, s, p, u, q in rows]


@pytest.fixture()
def legacy_db(scratch_url, alembic_config):
    """Orders placed before the migration, then the migration."""
    command.upgrade(alembic_config, PREVIOUS)
    _insert_orders(scratch_url, LEGACY)
    command.upgrade(alembic_config, REVISION)
    return scratch_url


def test_migration_creates_an_empty_table_and_copies_nothing(scratch_url, alembic_config):
    command.upgrade(alembic_config, PREVIOUS)
    _insert_orders(scratch_url, LEGACY)
    before = _orders_snapshot(scratch_url)

    command.upgrade(alembic_config, REVISION)
    assert TABLE in inspect(create_engine(scratch_url)).get_table_names()
    assert _lines(scratch_url) == []  # no data copied
    assert _orders_snapshot(scratch_url) == before

    command.downgrade(alembic_config, PREVIOUS)
    assert TABLE not in inspect(create_engine(scratch_url)).get_table_names()
    assert _orders_snapshot(scratch_url) == before
    command.upgrade(alembic_config, REVISION)
    assert _lines(scratch_url) == []


def test_migration_declares_the_keys_and_checks(legacy_db):
    insp = inspect(create_engine(legacy_db))
    (fk,) = insp.get_foreign_keys(TABLE)
    assert (fk["name"], fk["referred_table"], fk["referred_columns"], fk["options"].get("ondelete")) == (
        "fk_ecommerce_order_lines_order_id",
        "ecommerce_orders",
        ["order_id"],
        "CASCADE",
    )
    uniques = {u["name"]: u["column_names"] for u in insp.get_unique_constraints(TABLE)}
    assert uniques == {"uq_ecommerce_order_lines_order_line_no": ["order_id", "line_no"]}
    checks = {c["name"] for c in insp.get_check_constraints(TABLE)}
    assert checks == {name for name, _ in backfill_checks()}


def backfill_checks():
    spec = importlib.util.spec_from_file_location(
        "order_lines_migration", MIGRATIONS_DIR / "versions" / f"{REVISION}_ecommerce_order_lines_table.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.CHECKS


def test_dry_run_counts_and_lists_misfits_and_writes_nothing(legacy_db, capsys):
    assert backfill.main(["--database-url", legacy_db]) == backfill.EXIT_OK
    out = capsys.readouterr().out
    assert "dry run" in out
    assert "orders with no line rows: 7" in out
    assert "JSON lines that fit: 3" in out
    assert "empty JSON list (nothing to write): 1" in out
    assert "does not fit the line shape (skipped): 3" in out
    for order_id in ("ORD-OLD-BAD-SHAPE", "ORD-OLD-BAD-QTY", "ORD-OLD-NOT-LIST"):
        assert order_id in out
    assert _lines(legacy_db) == []


def test_apply_fills_lines_equal_to_the_json_in_batches_and_is_idempotent(legacy_db, capsys):
    before = _orders_snapshot(legacy_db)
    assert backfill.main(["--database-url", legacy_db, "--apply", "--batch-size", "2"]) == backfill.EXIT_OK
    assert "inserted: 4 lines for 3 orders" in capsys.readouterr().out

    expected = [
        (order_id, n, line["sku"], line["product_name"], Decimal(str(line["unit_price"])), line["quantity"])
        for order_id in ("ORD-OLD-1", "ORD-OLD-2", "ORD-OLD-3")
        for n, line in enumerate(LEGACY[order_id], start=1)
    ]
    assert _lines(legacy_db) == expected
    assert _orders_snapshot(legacy_db) == before  # the JSON column is only read

    assert backfill.main(["--database-url", legacy_db, "--apply"]) == backfill.EXIT_OK
    second = capsys.readouterr().out
    assert "JSON lines that fit: 0" in second and "inserted: 0 lines for 0 orders" in second
    assert _lines(legacy_db) == expected


def test_orders_that_already_have_lines_are_not_touched(legacy_db, capsys):
    db = create_engine(legacy_db)
    with db.begin() as conn:
        conn.execute(
            text(
                f"INSERT INTO {TABLE} (order_id, line_no, sku, product_name, unit_price, quantity) "
                "VALUES ('ORD-OLD-1', 1, 'SKU-KEPT', 'Kept', 1, 1)"
            )
        )
    db.dispose()
    assert backfill.main(["--database-url", legacy_db, "--apply"]) == backfill.EXIT_OK
    assert "inserted: 2 lines for 2 orders" in capsys.readouterr().out
    assert [row for row in _lines(legacy_db) if row[0] == "ORD-OLD-1"] == [
        ("ORD-OLD-1", 1, "SKU-KEPT", "Kept", Decimal("1"), 1)
    ]


def test_parse_lines_accepts_the_checkout_shape_only():
    rows, _ = backfill.parse_lines(GOOD)
    assert rows == [
        {"line_no": 1, "sku": "SKU-A", "product_name": "Alpha", "unit_price": Decimal("19.99"), "quantity": 2},
        {"line_no": 2, "sku": "SKU-B", "product_name": "Beta", "unit_price": Decimal("5"), "quantity": 1},
    ]
    for bad in (
        None,
        [1],
        [{"product_name": "x", "unit_price": 1, "quantity": 1}],
        [{"sku": "A", "unit_price": 1, "quantity": 1}],
        [{"sku": "A", "product_name": "x", "unit_price": True, "quantity": 1}],
        [{"sku": "A", "product_name": "x", "unit_price": "abc", "quantity": 1}],
        [{"sku": "A", "product_name": "x", "unit_price": -1, "quantity": 1}],
        [{"sku": "A", "product_name": "x", "unit_price": "NaN", "quantity": 1}],
        [{"sku": "A", "product_name": "x", "unit_price": 1, "quantity": 1.5}],
        [{"sku": "A", "product_name": "x", "unit_price": 1, "quantity": True}],
    ):
        rows, why = backfill.parse_lines(bad)
        assert rows is None and why, bad


def test_apply_refuses_a_remote_server_without_confirm_host(capsys):
    url = "postgresql+psycopg://user@db.example.invalid:5432/prod"
    assert backfill.main(["--database-url", url, "--apply"]) == backfill.EXIT_ERROR
    err = capsys.readouterr().err
    assert "--confirm-host" in err and "db.example.invalid" not in err


def test_no_url_or_missing_table_is_an_error(scratch_url, alembic_config, capsys):
    assert backfill.main([], environ={}) == backfill.EXIT_ERROR
    assert "No database URL" in capsys.readouterr().err
    command.upgrade(alembic_config, PREVIOUS)
    assert backfill.main(["--database-url", scratch_url]) == backfill.EXIT_ERROR
    assert "run the migrations first" in capsys.readouterr().err
    assert backfill.main(["--database-url", scratch_url, "--batch-size", "0"]) == backfill.EXIT_ERROR
