"""Migration b3c4d5e6f7a8: backfill ecommerce_order_lines from ecommerce_orders.items.

It runs at the next production deploy (backend/vercel_migrate.py) and must:

* give every order without line rows one row per JSON line, line_no = JSON
  position, values equal to the JSON (same rules as
  scripts/db/backfill_order_lines.py, whose parse_lines it freezes);
* leave orders checkout already dual-wrote untouched (no duplicates);
* skip, never fail on, an order whose JSON does not fit, all or nothing per
  order (so line_no stays aligned), and an order whose insert fails;
* never change ecommerce_orders; be idempotent; downgrade is a documented
  no-op, so head -> previous -> head changes nothing;
* log counts only, never order ids or line values.

Runs on a throwaway local PostgreSQL database when the suite uses PostgreSQL
(CI), otherwise on a throwaway SQLite file.
"""

from __future__ import annotations

import importlib.util
import logging
import os
import subprocess
import sys
import uuid
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.db.database import engine, get_db
from app.main import app
from app.routers import ecommerce as ecommerce_router
from tests.conftest import auth_headers
from tests.database.test_migration_roundtrip import MIGRATIONS_DIR, _scratch_database_allowed
from tests.database.test_order_lines_migration_backfill import (
    GOOD,
    LEGACY,
    _insert_orders,
    _lines,
    _orders_snapshot,
    _query,
)
from tests.database.test_order_lines_migration_backfill import backfill as script

ROOT = Path(__file__).resolve().parents[2]
REVISION = "b3c4d5e6f7a8"
PREVIOUS = "a2b3c4d5e6f7"
TABLE = "ecommerce_order_lines"
MIGRATION_FILE = MIGRATIONS_DIR / "versions" / f"{REVISION}_backfill_ecommerce_order_lines.py"

ORDERS = {
    **LEGACY,
    # One good line and one bad one: skipped whole, so line_no never drifts from the JSON position.
    "ORD-OLD-MIXED": [GOOD[0], {"sku": "SKU-E", "product_name": "E", "unit_price": -1, "quantity": 1}],
    # Checkout already dual-wrote this order (the row below): it must stay exactly as it is.
    "ORD-DUAL": GOOD,
}
DUAL_ROW = ("ORD-DUAL", 1, "SKU-KEPT", "Kept", Decimal("1"), 1)
BACKFILLED = ("ORD-OLD-1", "ORD-OLD-2", "ORD-OLD-3")
EXPECTED = sorted(
    [
        (order_id, n, line["sku"], line["product_name"], Decimal(str(line["unit_price"])), line["quantity"])
        for order_id in BACKFILLED
        for n, line in enumerate(ORDERS[order_id], start=1)
    ]
    + [DUAL_ROW]
)
SUMMARY = "3 orders backfilled, 4 lines inserted, 4 orders skipped"


def _load_migration():
    spec = importlib.util.spec_from_file_location("order_lines_backfill_migration", MIGRATION_FILE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


migration = _load_migration()


@pytest.fixture()
def scratch_url(monkeypatch, tmp_path):
    """Empty database for one test; Alembic's env.py reads settings.database_url."""
    if engine.dialect.name != "postgresql":
        url = f"sqlite:///{tmp_path / 'backfill.db'}"
        monkeypatch.setattr(settings, "database_url", url)
        yield url
        return
    assert _scratch_database_allowed(), "refusing to create a scratch database on a non-local server"
    base_url = make_url(settings.database_url)
    name = f"{base_url.database}_bfill_{uuid.uuid4().hex[:8]}"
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


@pytest.fixture()
def alembic_config():
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    return config


def _execute(url: str, *statements: str) -> None:
    db = create_engine(url)
    try:
        with db.begin() as conn:
            for statement in statements:
                conn.execute(text(statement))
    finally:
        db.dispose()


@pytest.fixture()
def before_backfill(scratch_url, alembic_config):
    """A database one revision before the backfill, holding old and dual-written orders."""
    command.upgrade(alembic_config, PREVIOUS)
    _insert_orders(scratch_url, ORDERS)
    _execute(
        scratch_url,
        f"INSERT INTO {TABLE} (order_id, line_no, sku, product_name, unit_price, quantity) "
        "VALUES ('ORD-DUAL', 1, 'SKU-KEPT', 'Kept', 1, 1)",
    )
    return scratch_url


def _assert_no_customer_data(output: str) -> None:
    for secret in (*ORDERS, "c@example.test", "SKU-A", "SKU-B", "Alpha", "Beta", "19.99"):
        assert secret not in output, f"log line holds {secret!r}"


def test_upgrade_backfills_old_orders_and_keeps_dual_written_ones(before_backfill, alembic_config, caplog, capsys):
    orders_before = _orders_snapshot(before_backfill)
    caplog.set_level(logging.INFO, logger="alembic.runtime.migration")

    command.upgrade(alembic_config, REVISION)

    assert _lines(before_backfill) == EXPECTED
    assert _orders_snapshot(before_backfill) == orders_before  # ecommerce_orders (and items) only read
    logged = caplog.text + capsys.readouterr().out
    assert SUMMARY in logged and "1 orders with an empty item list" in logged
    _assert_no_customer_data(logged)


def test_backfilled_old_order_reads_the_same_items_through_the_api(client, before_backfill, alembic_config):
    """GET /ecommerce/orders/{id} (#241's read path) answers a backfilled old order from its new rows,
    with the same items as its JSON, as it did from the JSON before the backfill."""
    order_id = "ORD-OLD-1"
    scratch = create_engine(before_backfill)
    session = sessionmaker(bind=scratch)

    def scratch_db():
        db = session()
        try:
            yield db
        finally:
            db.close()

    def get_items() -> list[dict]:
        ecommerce_router._ORDER_STORE.pop(order_id, None)  # answer from the database, not memory
        resp = client.get(f"/ecommerce/orders/{order_id}", headers=auth_headers("admin@qahub.io"))
        assert resp.status_code == 200, resp.text
        return resp.json()["items"]

    previous = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = scratch_db
    try:
        assert _query(before_backfill, f"SELECT COUNT(*) FROM {TABLE} WHERE order_id = '{order_id}'") == [(0,)]
        from_json = get_items()  # no rows yet: the JSON fallback

        command.upgrade(alembic_config, REVISION)

        assert _query(before_backfill, f"SELECT COUNT(*) FROM {TABLE} WHERE order_id = '{order_id}'") == [(2,)]
        from_rows = get_items()
    finally:
        if previous is None:
            app.dependency_overrides.pop(get_db, None)
        else:
            app.dependency_overrides[get_db] = previous
        scratch.dispose()

    assert from_json == ORDERS[order_id]
    assert from_rows == ORDERS[order_id]  # same skus, names, prices, quantities, in JSON order
    assert all(isinstance(line["unit_price"], float) for line in from_rows)  # rows answer floats, as checkout stores


def test_rerun_and_downgrade_round_trip_change_nothing(before_backfill, alembic_config, caplog):
    command.upgrade(alembic_config, REVISION)
    orders_before = _orders_snapshot(before_backfill)

    command.downgrade(alembic_config, PREVIOUS)  # documented no-op
    assert _lines(before_backfill) == EXPECTED
    assert _query(before_backfill, "SELECT version_num FROM alembic_version") == [(PREVIOUS,)]

    caplog.set_level(logging.INFO, logger="alembic.runtime.migration")
    command.upgrade(alembic_config, REVISION)  # idempotent: every fillable order has rows now
    assert _lines(before_backfill) == EXPECTED
    assert _orders_snapshot(before_backfill) == orders_before
    assert "0 orders backfilled, 0 lines inserted, 4 orders skipped" in caplog.text


def test_small_batches_give_the_same_rows(before_backfill):
    db = create_engine(before_backfill)
    try:
        with db.begin() as conn:
            counts = migration.backfill(conn, batch_size=1)
    finally:
        db.dispose()
    assert counts == {"orders_backfilled": 3, "lines_inserted": 4, "orders_skipped": 4, "orders_empty": 1}
    assert _lines(before_backfill) == EXPECTED


def test_an_order_whose_insert_fails_is_skipped_not_the_deploy(before_backfill, alembic_config, caplog):
    """A line the database rejects (here a trigger) costs that order only; the rest go in."""
    _execute(
        before_backfill,
        "INSERT INTO ecommerce_orders (order_id, customer_id, customer_email, items, status, subtotal, "
        "discount_amount, shipping_cost, tax_amount, total_amount, shipping_tier, shipping_address, "
        "payment_transaction_id) VALUES ('ORD-REJECT', 'C', 'c@example.test', "
        '\'[{"sku": "SKU-REJECT", "product_name": "R", "unit_price": 1, "quantity": 1}]\', '
        "'PAYMENT_AUTHORIZED', 10, 0, 0, 0, 10, 'STANDARD', '{}', 'TXN-LINES-REJECT')",
    )
    if engine.dialect.name == "postgresql":
        _execute(
            before_backfill,
            "CREATE FUNCTION reject_sku() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN "
            "IF NEW.sku = 'SKU-REJECT' THEN RAISE EXCEPTION 'rejected'; END IF; RETURN NEW; END $$",
            f"CREATE TRIGGER reject_sku BEFORE INSERT ON {TABLE} FOR EACH ROW EXECUTE FUNCTION reject_sku()",
        )
    else:
        _execute(
            before_backfill,
            f"CREATE TRIGGER reject_sku BEFORE INSERT ON {TABLE} WHEN NEW.sku = 'SKU-REJECT' "
            "BEGIN SELECT RAISE(ABORT, 'rejected'); END",
        )
    caplog.set_level(logging.INFO, logger="alembic.runtime.migration")

    command.upgrade(alembic_config, REVISION)

    assert _lines(before_backfill) == EXPECTED  # nothing of ORD-REJECT, everything else
    assert "3 orders backfilled, 4 lines inserted, 5 orders skipped" in caplog.text
    assert "one order skipped, its insert failed" in caplog.text
    _assert_no_customer_data(caplog.text)
    assert "SKU-REJECT" not in caplog.text and "ORD-REJECT" not in caplog.text


def test_lock_or_statement_timeouts_still_fail_the_upgrade(monkeypatch):
    """Live traffic (not old data) must fail the build so the next deploy retries."""
    timeout = sa.exc.OperationalError("INSERT", {}, SimpleNamespace(sqlstate="57014"))

    def fail(_conn, _rows):
        raise timeout

    monkeypatch.setattr(migration, "_insert", fail)
    conn = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))
    with pytest.raises(sa.exc.OperationalError):
        migration._insert_orders(
            conn, [[{"order_id": "X"}]], dict.fromkeys(("orders_backfilled", "lines_inserted", "orders_skipped"), 0)
        )


@pytest.mark.parametrize(
    "items",
    [
        GOOD,
        [],
        None,
        "[]",
        {"sku": "A"},
        [1],
        [GOOD[0], "x"],
        [{"sku": "", "product_name": "x", "unit_price": 1, "quantity": 1}],
        [{"sku": "A", "unit_price": 1, "quantity": 1}],
        [{"sku": "A", "product_name": "x", "unit_price": True, "quantity": 1}],
        [{"sku": "A", "product_name": "x", "unit_price": "abc", "quantity": 1}],
        [{"sku": "A", "product_name": "x", "unit_price": "12.50", "quantity": 3}],
        [{"sku": "A", "product_name": "x", "unit_price": -1, "quantity": 1}],
        [{"sku": "A", "product_name": "x", "unit_price": "NaN", "quantity": 1}],
        [{"sku": "A", "product_name": "x", "unit_price": 0, "quantity": 0}],
        [{"sku": "A", "product_name": "x", "unit_price": 1, "quantity": 1.5}],
        [{"sku": "A", "product_name": "x", "unit_price": 1, "quantity": True}],
    ],
)
def test_parse_lines_is_the_scripts_rule(items):
    """The migration's frozen parse_lines must agree with scripts/db/backfill_order_lines.py."""
    rows, _why = script.parse_lines(items)
    assert migration.parse_lines(items) == rows


def test_downgrade_is_a_documented_no_op():
    source = MIGRATION_FILE.read_text()
    assert "downgrade() does nothing" in source
    body = source.split("def downgrade() -> None:", 1)[1]
    assert [line.strip() for line in body.splitlines() if line.strip() and not line.strip().startswith("#")] == ["pass"]


def test_loads_the_way_vercel_migrate_runs_it():
    """vercel_migrate.py runs from backend/ with only backend/ on sys.path; head upgrades through this revision."""
    probe = (
        "import sys; sys.path.insert(0, '.'); import vercel_migrate; "
        "_, script = vercel_migrate.load_script_directory(); "
        f"m = script.get_revision('{REVISION}').module; "
        "head = script.get_current_head(); "
        "chain = [r.revision for r in script.walk_revisions('base', head)]; "
        f"print('{REVISION}' in chain, m.down_revision)"
    )
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    result = subprocess.run(
        [sys.executable, "-I", "-c", probe], cwd=ROOT / "backend", env=env, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr[-2000:]
    assert result.stdout.split() == ["True", PREVIOUS]
