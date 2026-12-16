"""Migration a9b0c1d2e3f4: flights.available_seats must stay between 0 and total_seats.

Runs on a scratch database: a new PostgreSQL database next to the test
database (CI), or a temporary SQLite file offline. On PostgreSQL the CHECK is
NOT VALID: an old out-of-range row survives the upgrade (a deploy can't fail
on it), while every new INSERT/UPDATE is checked. Up/down/up round-trips.
"""

import importlib.util
import os
import uuid
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError

from app.core.config import settings
from app.db.database import engine as app_engine
from app.models.flight import Flight

VERSIONS = Path(__file__).resolve().parents[2] / "backend" / "migrations" / "versions"
MIGRATIONS_DIR = VERSIONS.parent
BEFORE = "d1e2f3a4b5c6"
REVISION = "a9b0c1d2e3f4"
NAME = "ck_flights_available_seats_within_capacity"
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def _load_migration():
    path = VERSIONS / f"{REVISION}_flights_available_seats_within_capacity.py"
    spec = importlib.util.spec_from_file_location(f"_mig_{uuid.uuid4().hex}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def scratch_url(monkeypatch, tmp_path):
    """Empty database for one test; Alembic's env.py reads settings.database_url."""
    if app_engine.dialect.name != "postgresql":
        url = f"sqlite:///{tmp_path / 'scratch.db'}"
        monkeypatch.setattr(settings, "database_url", url)
        yield url
        return
    base_url = make_url(settings.database_url)
    assert (base_url.host or "localhost") in LOCAL_HOSTS | {
        h.strip() for h in os.environ.get("MIGRATION_ROUNDTRIP_ALLOWED_HOSTS", "").split(",") if h.strip()
    }, "refusing to create a scratch database on a non-local server"
    assert settings.environment.lower() not in {"production", "prod"}
    name = f"{base_url.database}_seats_{uuid.uuid4().hex[:8]}"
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


def _set_seats(conn, flight_id: int, seats: int) -> None:
    conn.execute(text("UPDATE flights SET available_seats = :seats WHERE id = :id"), {"seats": seats, "id": flight_id})


def _first_flight(conn) -> tuple[int, int]:
    return tuple(conn.execute(text("SELECT id, total_seats FROM flights ORDER BY id LIMIT 1")).one())


def _refused(scratch, flight_id: int, seats: int) -> bool:
    try:
        with scratch.begin() as conn:
            _set_seats(conn, flight_id, seats)
    except IntegrityError as err:
        assert NAME in str(err.orig) or "CHECK constraint failed" in str(err.orig)
        return True
    return False


def test_upgrade_downgrade_round_trip_and_new_rows_are_checked(scratch_url, alembic_config):
    command.upgrade(alembic_config, BEFORE)
    scratch = create_engine(scratch_url)
    postgres = scratch.dialect.name == "postgresql"
    try:
        with scratch.begin() as conn:
            old_bad, total = _first_flight(conn)
            good = conn.execute(text("SELECT max(id) FROM flights")).scalar_one()
            if postgres:
                # An old OVERBOOKING_RACE row written before the CHECK existed.
                _set_seats(conn, old_bad, -2)

        command.upgrade(alembic_config, REVISION)  # must not raise on the old row

        with scratch.connect() as conn:
            if postgres:
                assert (
                    conn.execute(
                        text("SELECT available_seats FROM flights WHERE id = :id"), {"id": old_bad}
                    ).scalar_one()
                    == -2
                )
                assert (
                    conn.execute(
                        text("SELECT convalidated FROM pg_constraint WHERE conname = :name"), {"name": NAME}
                    ).scalar_one()
                    is False
                )
            else:
                ddl = conn.execute(text("SELECT sql FROM sqlite_master WHERE name = 'flights'")).scalar_one()
                assert NAME in ddl
        assert _refused(scratch, good, -1)
        assert _refused(scratch, good, total + 1)
        assert not _refused(scratch, good, 0)
        assert not _refused(scratch, good, total)

        command.downgrade(alembic_config, BEFORE)
        assert not _refused(scratch, good, -1)  # constraint gone
        with scratch.begin() as conn:
            _set_seats(conn, good, total)
            if postgres:
                _set_seats(conn, old_bad, total)

        command.upgrade(alembic_config, REVISION)
        assert _refused(scratch, good, -1)
    finally:
        scratch.dispose()


def test_constraint_is_installed_and_validated_at_head_on_the_test_database(db_rollback_session):
    """Added NOT VALID by this revision (see the round-trip test above); migration
    a2b3c4d5e6f7 validates it on the clean test database."""
    db = db_rollback_session
    if db.bind.dialect.name == "postgresql":
        row = db.execute(
            text("SELECT convalidated, pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = :name"),
            {"name": NAME},
        ).one()
        assert row[0] is True
        assert "NOT VALID" not in row[1]
    else:
        ddl = db.execute(text("SELECT sql FROM sqlite_master WHERE name = 'flights'")).scalar_one()
        assert NAME in ddl


def test_model_and_migration_declare_the_same_condition():
    """alembic check ignores CHECKs, so compare the migration's frozen copy with the model."""
    migration = _load_migration()
    checks = {c.name: str(c.sqltext) for c in Flight.__table__.constraints if c.name == NAME}
    assert checks == {migration.NAME: migration.CONDITION}
    assert migration.down_revision == BEFORE
    assert "NOT VALID" in (VERSIONS / f"{REVISION}_flights_available_seats_within_capacity.py").read_text()


def test_validate_sql_is_documented():
    """The owner's later step is written in the migration docstring."""
    doc = _load_migration().__doc__
    assert f"ALTER TABLE flights VALIDATE CONSTRAINT {NAME};" in doc
