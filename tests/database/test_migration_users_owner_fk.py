"""Migration e6f7a8b9c0d1: users table and owner_user_id foreign keys (gap-review S2).

Checks on a throwaway database (local PostgreSQL when the suite runs on
PostgreSQL, as in CI; otherwise a SQLite file):

* the migration's frozen demo users equal app/core/auth.py DEMO_USERS (no
  passwords) and the foreign key names equal the models';
* backfill: rows that already name an owner with no user get one
  source='legacy' user per distinct id; the log has counts only (no ids); no
  row of the five tables is changed or deleted, also after a downgrade;
* the production path (vercel_migrate.upgrade_with_guards) applies it;
* PostgreSQL: the five foreign keys exist with ON DELETE RESTRICT and reject
  an orphan; downgrade drops them and the table; upgrade again works.
"""

from __future__ import annotations

import importlib.util
import logging
import uuid
from datetime import datetime

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError

from app.core.auth import DEMO_USERS
from app.core.config import settings
from app.core.timeutil import to_aware
from app.db.database import Base, engine
from app.models.user import UserModel, owner_fk_name
from tests.database.test_migration_roundtrip import MIGRATIONS_DIR, _scratch_database_allowed
from vercel_migrate import upgrade_with_guards

REVISION = "e6f7a8b9c0d1"
PREVIOUS = "c4d5e6f7a8b9"
MIGRATION_FILE = MIGRATIONS_DIR / "versions" / f"{REVISION}_users_table_and_owner_foreign_keys.py"
OWNER_TABLES = ("bookings", "healthcare_patients", "fintech_accounts", "telecom_subscribers", "ecommerce_orders")
DEMO_IDS = sorted(int(u["id"]) for u in DEMO_USERS.values())


def _load_migration():
    spec = importlib.util.spec_from_file_location("users_owner_fk_migration", MIGRATION_FILE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


migration = _load_migration()


@pytest.fixture()
def scratch_url(monkeypatch, tmp_path):
    """Empty database for one test; Alembic's env.py reads settings.database_url."""
    if engine.dialect.name != "postgresql":
        url = f"sqlite:///{tmp_path / 'users_owner_fk.db'}"
        monkeypatch.setattr(settings, "database_url", url)
        yield url
        return
    assert _scratch_database_allowed(), "refusing to create a scratch database on a non-local server"
    base_url = make_url(settings.database_url)
    name = f"{base_url.database}_users_{uuid.uuid4().hex[:8]}"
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


def _is_postgres(url: str) -> bool:
    return make_url(url).get_backend_name() == "postgresql"


def _query(url: str, sql: str, params: dict | None = None) -> list:
    eng = create_engine(url)
    try:
        with eng.connect() as conn:
            return [tuple(row) for row in conn.execute(text(sql), params or {})]
    finally:
        eng.dispose()


def _tables(url: str) -> set[str]:
    eng = create_engine(url)
    try:
        return set(inspect(eng).get_table_names())
    finally:
        eng.dispose()


def _owner_fks(url: str) -> dict[str, list[dict]]:
    eng = create_engine(url)
    try:
        insp = inspect(eng)
        return {
            table: [fk for fk in insp.get_foreign_keys(table) if fk["constrained_columns"] == ["owner_user_id"]]
            for table in OWNER_TABLES
        }
    finally:
        eng.dispose()


NOW = datetime(2026, 1, 1)


def _insert_owned_rows(conn, owners: dict[str, list[int | None]]) -> None:
    """Rows at revision c4d5e6f7a8b9 (before the users table), one per owner id given."""
    flight_id = conn.execute(text("SELECT min(id) FROM flights")).scalar_one()
    for n, owner in enumerate(owners.get("bookings", [])):
        conn.execute(
            text(
                "INSERT INTO bookings (reference, flight_id, passenger_name, passenger_email, owner_user_id, "
                "seats, base_fare, ancillary_amount, total_amount, status, created_at) VALUES "
                "(:ref, :flight, 'Synthetic', :email, :owner, 1, 100, 0, 100, 'CONFIRMED', :now)"
            ),
            {"ref": f"USR{n:05d}", "flight": flight_id, "email": f"b{n}@example.test", "owner": owner, "now": NOW},
        )
    for n, owner in enumerate(owners.get("healthcare_patients", [])):
        conn.execute(
            text(
                "INSERT INTO healthcare_patients (id, owner_user_id, family_name, given_names, gender, "
                "birth_date, active, created_at) VALUES (:id, :owner, 'Synthetic', '[\"Pat\"]', 'unknown', "
                "'1990-01-01', :true, :now)"
            ),
            {"id": f"MRN-USR-{n}", "owner": owner, "true": True, "now": NOW},
        )
    for n, owner in enumerate(owners.get("fintech_accounts", [])):
        conn.execute(
            text(
                "INSERT INTO fintech_accounts (account_id, owner_user_id, iban, bic_swift, account_holder, email, "
                "account_type, currency, balance, kyc_tier, is_active, created_at) VALUES (:id, :owner, :iban, "
                "'QAHBUS00XXX', 'Synthetic', :email, 'CHECKING', 'USD', 0, 'TIER_2_VERIFIED', :true, :now)"
            ),
            {
                "id": f"ACC-USR-{n}",
                "owner": owner,
                "iban": f"US00USR{n:010d}",
                "email": f"f{n}@example.test",
                "true": True,
                "now": NOW,
            },
        )
    for n, owner in enumerate(owners.get("telecom_subscribers", [])):
        conn.execute(
            text(
                "INSERT INTO telecom_subscribers (subscriber_id, owner_user_id, msisdn, iccid, imsi, plan_id, "
                "status, balance, minutes_used, sms_used, data_used_mb, roaming_allowed, kyc_verified, created_at) "
                "VALUES (:id, :owner, :msisdn, :iccid, :imsi, 'PLAN-BASIC', 'active', 0, 0, 0, 0, :false, :true, :now)"
            ),
            {
                "id": f"SUB-USR-{n}",
                "owner": owner,
                "msisdn": f"+1555000{n:04d}",
                "iccid": f"890100000{n:04d}",
                "imsi": f"3102600{n:04d}",
                "true": True,
                "false": False,
                "now": NOW,
            },
        )
    for n, owner in enumerate(owners.get("ecommerce_orders", [])):
        conn.execute(
            text(
                "INSERT INTO ecommerce_orders (order_id, owner_user_id, customer_id, customer_email, items, status, "
                "subtotal, discount_amount, shipping_cost, tax_amount, total_amount, shipping_tier, "
                "shipping_address, payment_transaction_id, created_at) VALUES (:id, :owner, 'CUST', :email, '[]', "
                "'PAYMENT_AUTHORIZED', 0, 0, 0, 0, 0, 'STANDARD', '{}', :txn, :now)"
            ),
            {"id": f"ORD-USR-{n}", "owner": owner, "email": f"o{n}@example.test", "txn": f"TXN-USR-{n}", "now": NOW},
        )


def _snapshot(url: str) -> dict[str, list]:
    keys = {
        "bookings": "id",
        "healthcare_patients": "id",
        "fintech_accounts": "account_id",
        "telecom_subscribers": "subscriber_id",
        "ecommerce_orders": "order_id",
    }
    # Compare timestamps as instants: upgrading to head also runs d5e6f7a8b9c0,
    # which turns naive UTC created_at values into the same instants as timestamptz.
    return {
        table: [
            tuple(to_aware(value) if isinstance(value, datetime) else value for value in row)
            for row in _query(url, f"SELECT * FROM {table} ORDER BY {key}")  # noqa: S608
        ]
        for table, key in keys.items()
    }


# Owner ids before the migration: demo ids, NULL, and ids no demo user has
# (9001 twice and in two tables, so 4 distinct legacy owners for 5 orphan rows).
OWNERS = {
    "bookings": [101, None, 9001],
    "healthcare_patients": [9004, 201],
    "fintech_accounts": [9001, 401],
    "telecom_subscribers": [9003, None],
    "ecommerce_orders": [9002, 301],
}
LEGACY_IDS = [9001, 9002, 9003, 9004]
ORPHAN_ROWS = 5


# --- frozen values ------------------------------------------------------------


def test_migration_chain():
    assert migration.revision == REVISION
    assert migration.down_revision == PREVIOUS


def test_frozen_demo_users_match_the_code_without_passwords():
    expected = sorted(
        ({"id": u["id"], "email": u["email"], "name": u["name"], "role": u["role"]} for u in DEMO_USERS.values()),
        key=lambda u: u["id"],
    )
    assert sorted(migration.DEMO_USERS, key=lambda u: u["id"]) == expected
    assert all("password" not in u for u in migration.DEMO_USERS)


def test_foreign_key_names_and_tables_match_the_models():
    assert set(migration.OWNER_TABLES) == set(OWNER_TABLES)
    for table in OWNER_TABLES:
        assert migration.fk_name(table) == owner_fk_name(table)
        (fk,) = [fk for fk in Base.metadata.tables[table].foreign_keys if fk.parent.name == "owner_user_id"]
        assert fk.target_fullname == "users.id"
        assert fk.ondelete == "RESTRICT"
        assert fk.constraint.name == owner_fk_name(table)
    assert UserModel.__tablename__ == migration.USERS


# --- the migration ------------------------------------------------------------


def test_backfill_creates_legacy_users_and_changes_no_row(scratch_url, alembic_config, caplog):
    command.upgrade(alembic_config, PREVIOUS)
    eng = create_engine(scratch_url)
    with eng.begin() as conn:
        _insert_owned_rows(conn, OWNERS)
    eng.dispose()
    before = _snapshot(scratch_url)

    caplog.set_level(logging.INFO, logger="alembic.runtime.migration")
    command.upgrade(alembic_config, REVISION)

    users = _query(scratch_url, "SELECT id, email, name, role, source FROM users ORDER BY id")
    assert [u[0] for u in users if u[4] == "demo"] == DEMO_IDS
    legacy = [u for u in users if u[4] == "legacy"]
    assert [u[0] for u in legacy] == LEGACY_IDS
    assert all(u[3] is None and u[1].endswith("@users.invalid") for u in legacy)
    assert len({u[1] for u in users}) == len(users)  # emails unique
    created = _query(scratch_url, "SELECT count(*) FROM users WHERE created_at IS NOT NULL")
    assert created == [(len(users),)]

    assert _snapshot(scratch_url) == before, "the migration must not change or delete any row"

    messages = [r.getMessage() for r in caplog.records if "legacy users backfilled" in r.getMessage()]
    assert messages == [
        f"users: 4 demo users inserted; {len(LEGACY_IDS)} legacy users backfilled for {ORPHAN_ROWS} orphan rows "
        "(bookings=1, healthcare_patients=1, fintech_accounts=1, telecom_subscribers=1, ecommerce_orders=1); "
        "no row changed or deleted"
    ]
    log_text = " ".join(r.getMessage() for r in caplog.records)
    assert not any(str(owner) in log_text for owner in LEGACY_IDS), "the log must hold counts only, never ids"

    command.downgrade(alembic_config, PREVIOUS)
    assert "users" not in _tables(scratch_url)
    assert _snapshot(scratch_url) == before, "downgrade must not change or delete any owner row"
    assert all(not fks for fks in _owner_fks(scratch_url).values())

    command.upgrade(alembic_config, REVISION)
    assert [u[0] for u in _query(scratch_url, "SELECT id FROM users WHERE source = 'legacy' ORDER BY id")] == (
        LEGACY_IDS
    )


def test_clean_database_gets_only_the_demo_users(scratch_url, alembic_config):
    command.upgrade(alembic_config, REVISION)
    rows = _query(scratch_url, "SELECT id, email, name, role, source FROM users ORDER BY id")
    expected = [
        (u["id"], u["email"], u["name"], u["role"], "demo") for u in sorted(DEMO_USERS.values(), key=lambda u: u["id"])
    ]
    assert rows == expected


def test_upgrade_through_the_production_path(scratch_url, alembic_config):
    command.upgrade(alembic_config, PREVIOUS)
    eng = create_engine(scratch_url)
    with eng.begin() as conn:
        _insert_owned_rows(conn, OWNERS)
    eng.dispose()
    before = _snapshot(scratch_url)

    from vercel_migrate import load_script_directory

    assert upgrade_with_guards(scratch_url, log=lambda _line: None) == load_script_directory()[1].get_current_head()
    assert _snapshot(scratch_url) == before
    assert _query(scratch_url, "SELECT count(*) FROM users WHERE source = 'legacy'") == [(len(LEGACY_IDS),)]


def test_foreign_keys_on_postgres_restrict_and_reject_orphans(scratch_url, alembic_config):
    command.upgrade(alembic_config, REVISION)
    fks = _owner_fks(scratch_url)
    if not _is_postgres(scratch_url):
        # SQLite cannot add a constraint without a table rebuild; the migration skips them there.
        assert all(not table_fks for table_fks in fks.values())
        return
    for table in OWNER_TABLES:
        (fk,) = fks[table]
        assert fk["name"] == owner_fk_name(table)
        assert fk["referred_table"] == "users"
        assert fk["referred_columns"] == ["id"]
        assert fk["options"].get("ondelete") == "RESTRICT"

    eng = create_engine(scratch_url)
    try:
        with pytest.raises(IntegrityError):
            with eng.begin() as conn:
                _insert_owned_rows(conn, {"fintech_accounts": [123456789]})
        with eng.begin() as conn:
            _insert_owned_rows(conn, {"fintech_accounts": [101]})
        with pytest.raises(IntegrityError):
            with eng.begin() as conn:
                conn.execute(text("DELETE FROM users WHERE id = 101"))
    finally:
        eng.dispose()

    command.downgrade(alembic_config, PREVIOUS)
    assert all(not table_fks for table_fks in _owner_fks(scratch_url).values())
    assert "users" not in _tables(scratch_url)
