"""Migration c4d5e6f7a8b9: at most one active payment per booking (roadmap P1-4).

The partial unique index ``uq_payments_one_active_per_booking`` makes the
database enforce what POST /payments already checks: a booking has at most one
payment whose status is "active" (routers/payments.py ACTIVE_PAYMENT_STATUSES).
These tests check that:

* upgrade creates the index (unique, on booking_id, partial on exactly the
  active statuses) and downgrade drops it, then upgrade again works;
* a second active payment for a booking is rejected by the database, while
  finished payments (FAILED, DECLINED, CANCELLED, TIMEOUT, REFUNDED) still
  allow retries;
* on a database that already has duplicates the migration REFUSES through the
  production path (vercel_migrate.upgrade_with_guards): it raises a message
  with counts only (no ids, references or personal data), the revision stays
  where it was and not one row changes; once the owner resolves them it runs;
* the model, the migration and the router agree on "active";
* the API path is unchanged: a second payment gets the same 409 as before.

Migration tests run on a throwaway local PostgreSQL database when the suite
uses PostgreSQL (CI), otherwise on a throwaway SQLite file.
"""

from __future__ import annotations

import importlib.util
import uuid
from datetime import datetime

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError

from app.core.config import settings
from app.db.database import engine
from app.models.payment import ACTIVE_PAYMENT_STATUSES, ACTIVE_PAYMENT_WHERE, Payment, PaymentStatus
from app.routers import payments as payments_router
from tests.conftest import auth_headers
from tests.database.test_migration_roundtrip import MIGRATIONS_DIR, _scratch_database_allowed
from vercel_migrate import upgrade_with_guards

REVISION = "c4d5e6f7a8b9"
PREVIOUS = "b3c4d5e6f7a8"
INDEX = "uq_payments_one_active_per_booking"
MIGRATION_FILE = MIGRATIONS_DIR / "versions" / f"{REVISION}_one_active_payment_per_booking.py"
FINISHED = ("FAILED", "DECLINED", "CANCELLED", "TIMEOUT", "REFUNDED")


def _load_migration():
    spec = importlib.util.spec_from_file_location("one_active_payment_migration", MIGRATION_FILE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


migration = _load_migration()


@pytest.fixture()
def scratch_url(monkeypatch, tmp_path):
    """Empty database for one test; Alembic's env.py reads settings.database_url."""
    if engine.dialect.name != "postgresql":
        url = f"sqlite:///{tmp_path / 'one_active_payment.db'}"
        monkeypatch.setattr(settings, "database_url", url)
        yield url
        return
    assert _scratch_database_allowed(), "refusing to create a scratch database on a non-local server"
    base_url = make_url(settings.database_url)
    name = f"{base_url.database}_payidx_{uuid.uuid4().hex[:8]}"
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


def _query(url: str, sql: str, params: dict | None = None) -> list:
    eng = create_engine(url)
    try:
        with eng.connect() as conn:
            return [tuple(row) for row in conn.execute(text(sql), params or {})]
    finally:
        eng.dispose()


def _revision(url: str) -> list:
    return [row[0] for row in _query(url, "SELECT version_num FROM alembic_version")]


def _index(url: str) -> dict | None:
    eng = create_engine(url)
    try:
        for ix in inspect(eng).get_indexes("payments"):
            if ix["name"] == INDEX:
                return ix
        return None
    finally:
        eng.dispose()


def _insert_booking(conn, reference: str) -> int:
    flight_id = conn.execute(text("SELECT min(id) FROM flights")).scalar_one()
    assert flight_id is not None, "the migrations seed flights; a booking needs one"
    conn.execute(
        text(
            "INSERT INTO bookings (reference, flight_id, passenger_name, passenger_email, seats, "
            "base_fare, ancillary_amount, total_amount, status, created_at) VALUES "
            "(:ref, :flight_id, :name, :email, 1, 100, 0, 100, 'CONFIRMED', :now)"
        ),
        {
            "ref": reference,
            "flight_id": flight_id,
            "name": f"Private Person {reference}",
            "email": f"{reference.lower()}@private.example",
            "now": datetime(2026, 1, 1),
        },
    )
    return conn.execute(text("SELECT id FROM bookings WHERE reference = :ref"), {"ref": reference}).scalar_one()


def _insert_payment(conn, booking_id: int, status: str, reference: str) -> None:
    conn.execute(
        text(
            "INSERT INTO payments (booking_id, amount, currency, method, status, three_ds_required, "
            "three_ds_status, authorization_status, transaction_reference, retry_count, created_at, "
            "updated_at) VALUES (:booking_id, 100, 'EUR', 'CREDIT_CARD', :status, :false, "
            "'NOT_REQUIRED', 'PENDING', :ref, 0, :now, :now)"
        ),
        {"booking_id": booking_id, "status": status, "ref": reference, "false": False, "now": datetime(2026, 1, 1)},
    )


def _snapshot(url: str) -> list:
    return _query(url, "SELECT id, booking_id, status, transaction_reference FROM payments ORDER BY id") + _query(
        url, "SELECT id, reference, status FROM bookings ORDER BY id"
    )


# --- definition of "active" -------------------------------------------------


def test_model_migration_and_router_agree_on_active_statuses():
    assert tuple(payments_router.ACTIVE_PAYMENT_STATUSES) == ACTIVE_PAYMENT_STATUSES
    assert migration.ACTIVE_PAYMENT_STATUSES == ACTIVE_PAYMENT_STATUSES
    assert migration.ACTIVE_WHERE == ACTIVE_PAYMENT_WHERE
    assert migration.INDEX_NAME == INDEX
    # Finished statuses never block a retry.
    assert not set(FINISHED) & set(ACTIVE_PAYMENT_STATUSES)
    assert set(FINISHED) | set(ACTIVE_PAYMENT_STATUSES) >= {s.value for s in PaymentStatus}


def test_model_declares_the_same_partial_unique_index():
    # Exactly one such index (a test that attached another would break create_all()).
    (index,) = [ix for ix in Payment.__table__.indexes if ix.name == INDEX]
    assert index.unique is True
    assert [c.name for c in index.columns] == ["booking_id"]
    for dialect in ("postgresql", "sqlite"):
        assert str(index.dialect_options[dialect]["where"]) == ACTIVE_PAYMENT_WHERE


def test_migration_chain():
    assert migration.revision == REVISION
    assert migration.down_revision == PREVIOUS


# --- the index on the app database (migrated on PostgreSQL, create_all on SQLite) ---


def test_database_rejects_a_second_active_payment(db_rollback_session):
    conn = db_rollback_session.connection()
    booking_id = _insert_booking(conn, "PAYIDX" + uuid.uuid4().hex[:6].upper())
    other_id = _insert_booking(conn, "PAYIDX" + uuid.uuid4().hex[:6].upper())
    _insert_payment(conn, booking_id, "PAID", "TXN-A")
    _insert_payment(conn, other_id, "PENDING", "TXN-B")  # another booking: fine

    for status in ACTIVE_PAYMENT_STATUSES:
        savepoint = conn.begin_nested()
        with pytest.raises(IntegrityError):
            _insert_payment(conn, booking_id, status, f"TXN-DUP-{status}")
        savepoint.rollback()


def test_finished_payments_still_allow_retries(db_rollback_session):
    conn = db_rollback_session.connection()
    booking_id = _insert_booking(conn, "PAYIDX" + uuid.uuid4().hex[:6].upper())
    for status in FINISHED + FINISHED:
        _insert_payment(conn, booking_id, status, f"TXN-{status}")
    _insert_payment(conn, booking_id, "PAID", "TXN-RETRY")  # one active after many finished
    count = conn.execute(text("SELECT count(*) FROM payments WHERE booking_id = :b"), {"b": booking_id}).scalar_one()
    assert count == len(FINISHED) * 2 + 1


# --- the migration ------------------------------------------------------------


def test_upgrade_creates_index_and_downgrade_drops_it(scratch_url, alembic_config):
    command.upgrade(alembic_config, PREVIOUS)
    assert _index(scratch_url) is None

    command.upgrade(alembic_config, REVISION)
    index = _index(scratch_url)
    assert index is not None
    assert bool(index["unique"]) is True
    assert index["column_names"] == ["booking_id"]
    where = str(index.get("dialect_options", {}).get(f"{make_url(scratch_url).get_backend_name()}_where", ""))
    if make_url(scratch_url).get_backend_name() == "postgresql":
        # PostgreSQL reflects the predicate in its own normalised form.
        for status in ACTIVE_PAYMENT_STATUSES:
            assert status in where, where
        for status in FINISHED:
            assert status not in where, where

    command.downgrade(alembic_config, PREVIOUS)
    assert _index(scratch_url) is None
    assert _revision(scratch_url) == [PREVIOUS]

    command.upgrade(alembic_config, REVISION)
    assert _index(scratch_url) is not None


def test_upgrade_through_the_production_path_with_clean_data(scratch_url, alembic_config):
    command.upgrade(alembic_config, PREVIOUS)
    eng = create_engine(scratch_url)
    with eng.begin() as conn:
        booking_id = _insert_booking(conn, "CLEAN1")
        _insert_payment(conn, booking_id, "FAILED", "TXN-C1")
        _insert_payment(conn, booking_id, "PAID", "TXN-C2")
    eng.dispose()
    before = _snapshot(scratch_url)

    assert upgrade_with_guards(scratch_url, log=lambda _l: None) == _head()
    assert _index(scratch_url) is not None
    assert _snapshot(scratch_url) == before


def _head() -> str:
    from vercel_migrate import load_script_directory

    return load_script_directory()[1].get_current_head()


def test_refuses_when_duplicates_exist_and_changes_nothing(scratch_url, alembic_config, caplog):
    command.upgrade(alembic_config, PREVIOUS)
    eng = create_engine(scratch_url)
    with eng.begin() as conn:
        dup1 = _insert_booking(conn, "SECRETREF01")
        _insert_payment(conn, dup1, "PAID", "TXN-SECRET-1")
        _insert_payment(conn, dup1, "PENDING", "TXN-SECRET-2")
        dup2 = _insert_booking(conn, "SECRETREF02")
        _insert_payment(conn, dup2, "PAID", "TXN-SECRET-3")
        _insert_payment(conn, dup2, "PROCESSING", "TXN-SECRET-4")
        _insert_payment(conn, dup2, "FAILED", "TXN-SECRET-5")  # finished: not counted
        fine = _insert_booking(conn, "SECRETREF03")
        _insert_payment(conn, fine, "DECLINED", "TXN-SECRET-6")
        _insert_payment(conn, fine, "PAID", "TXN-SECRET-7")
    eng.dispose()
    before = _snapshot(scratch_url)

    with pytest.raises(Exception) as raised:
        upgrade_with_guards(scratch_url, log=lambda _l: None)

    assert type(raised.value).__name__ == "DuplicateActivePayments"
    message = str(raised.value)
    assert message == (
        f"Refusing to create {INDEX}: 2 booking(s) already have more than one active payment "
        "(4 active payments in total; by status: PAID=2, PENDING=1, PROCESSING=1). "
        "Active means status in PENDING, PROCESSING, AUTHENTICATED, PAID, AUTHORIZED. "
        "This migration never deletes or changes data and nothing was applied. "
        "Decide which payment stays active for each of those bookings, mark the others "
        "finished (for example CANCELLED), then run the migration again."
    )
    # Counts only: no booking reference, payment reference, name or email (the
    # exact message above also proves no booking id is listed).
    logged = message + "\n" + caplog.text
    for private in ("SECRETREF", "TXN-SECRET", "private.example", "Private Person"):
        assert private not in logged, private

    # Nothing applied, nothing changed.
    assert _revision(scratch_url) == [PREVIOUS]
    assert _index(scratch_url) is None
    assert _snapshot(scratch_url) == before

    # The owner resolves the duplicates; the next run creates the index.
    eng = create_engine(scratch_url)
    with eng.begin() as conn:
        conn.execute(
            text(
                "UPDATE payments SET status = 'CANCELLED' WHERE transaction_reference IN ('TXN-SECRET-2', 'TXN-SECRET-4')"
            )
        )
    eng.dispose()
    assert upgrade_with_guards(scratch_url, log=lambda _l: None) == _head()
    assert _index(scratch_url) is not None


def test_migration_checks_before_indexing_and_never_writes_rows():
    """The refusal comes from the explicit check (clear message), not from a raw unique-violation."""
    source = MIGRATION_FILE.read_text()
    upgrade = source.split("def upgrade() -> None:", 1)[1].split("def downgrade", 1)[0]
    assert upgrade.index("duplicate_summary(bind)") < upgrade.index("op.create_index(")
    assert "LOCK TABLE" in upgrade and "SHARE MODE" in upgrade
    # Additive only: the migration never writes rows.
    for verb in ("DELETE", "UPDATE ", "INSERT", "TRUNCATE", "op.bulk_insert", "op.drop_table", "drop_column"):
        assert verb not in source.split('"""', 2)[2], verb


# --- the API path ---------------------------------------------------------------


def test_second_payment_still_gets_the_same_409(client):
    flights = [f for f in client.get("/flights").json() if f.get("available_seats", 0) > 2]
    flight_id = flights[0]["id"]
    booking = client.post(
        "/bookings",
        headers=auth_headers(),
        json={
            "flight_id": flight_id,
            "passenger_name": "Index QA",
            "passenger_email": "index-qa@synthetic.qahub.io",
            "seats": 1,
            "payment_method": "CASH",
        },
    )
    assert booking.status_code == 201, booking.text
    booking_id = booking.json()["id"]
    first = client.post("/payments", headers=auth_headers(), json={"booking_id": booking_id, "method": "CASH"})
    assert first.status_code == 201, first.text
    second = client.post("/payments", headers=auth_headers(), json={"booking_id": booking_id, "method": "CASH"})
    assert second.status_code == 409
    assert second.json() == {"detail": "Payment already exists for this booking"}


def test_migration_frozen_sql_is_valid_for_both_dialects():
    # A standalone table: an Index built on Payment.__table__ would attach itself
    # to the app's shared metadata and break every later create_all().
    payments = sa.Table("payments", sa.MetaData(), sa.Column("booking_id", sa.Integer), sa.Column("status", sa.String))
    for dialect in (sa.dialects.postgresql.dialect(), sa.dialects.sqlite.dialect()):
        index = sa.Index(
            INDEX,
            payments.c.booking_id,
            unique=True,
            postgresql_where=sa.text(migration.ACTIVE_WHERE),
            sqlite_where=sa.text(migration.ACTIVE_WHERE),
        )
        ddl = str(sa.schema.CreateIndex(index).compile(dialect=dialect))
        assert f"WHERE {ACTIVE_PAYMENT_WHERE}" in ddl


def test_loads_the_way_vercel_migrate_runs_it():
    """vercel_migrate.py runs from backend/ with only backend/ on sys.path; head upgrades through this revision."""
    import os
    import subprocess
    import sys
    from pathlib import Path

    probe = (
        "import sys; sys.path.insert(0, '.'); import vercel_migrate; "
        "_, script = vercel_migrate.load_script_directory(); "
        f"m = script.get_revision('{REVISION}').module; "
        "chain = [r.revision for r in script.walk_revisions('base', script.get_current_head())]; "
        f"print('{REVISION}' in chain, m.down_revision)"
    )
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    backend = Path(__file__).resolve().parents[2] / "backend"
    result = subprocess.run([sys.executable, "-I", "-c", probe], cwd=backend, env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr[-2000:]
    assert result.stdout.split() == ["True", PREVIOUS]
