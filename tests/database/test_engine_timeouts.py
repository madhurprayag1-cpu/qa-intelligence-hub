"""Engine-level statement and idle-in-transaction timeouts (roadmap P2-8).

The app engine starts every transaction with
``SELECT set_config('statement_timeout', ..., true), set_config('idle_in_transaction_session_timeout', ..., true)``
(app.db.database.install_transaction_timeouts). Transaction-scoped settings are
the method that works through Neon's pooled URL: PgBouncer in transaction mode
rejects the libpq startup ``options`` parameter, and a session ``SET`` would
stay on a server connection that PgBouncer then hands to another client.

Unit tests below run on any database. The live tests need PostgreSQL, so,
like test_migration_volume.py, they are only defined when the suite runs on
PostgreSQL (never skipped: the release gate counts skips as failures), and a
guard test makes sure the CI backend job (PostgreSQL) always defines them.
"""

from __future__ import annotations

import os
import time

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.pool import NullPool, QueuePool

from app.core.config import Settings, settings
from app.db.database import (
    SessionLocal,
    engine,
    engine_kwargs,
    install_transaction_timeouts,
    transaction_timeouts,
)

DIRECT_PG = "postgresql+psycopg://u:p@ep-cool-name-123456.eu-central-1.aws.neon.tech/db"
POOLER_PG = "postgresql+psycopg://u:p@ep-cool-name-123456-pooler.eu-central-1.aws.neon.tech/db"
LOCAL_PG = "postgresql+psycopg://u:p@localhost:5432/db"
SQLITE = "sqlite:///./qa_intelligence.db"
DEFAULTS = {"statement_timeout": "15000ms", "idle_in_transaction_session_timeout": "30000ms"}


# --- settings and the pure helpers (any database) ------------------------------


def test_defaults_are_sane():
    fresh = Settings(_env_file=None)
    assert fresh.db_statement_timeout_ms == 15000
    assert fresh.db_idle_in_transaction_timeout_ms == 30000
    # Idle in transaction must outlast a single statement, and both stay well
    # under Vercel's function limit so a stuck request fails inside it.
    assert fresh.db_idle_in_transaction_timeout_ms > fresh.db_statement_timeout_ms


def test_configurable_through_environment(monkeypatch):
    monkeypatch.setenv("DB_STATEMENT_TIMEOUT_MS", "5000")
    monkeypatch.setenv("DB_IDLE_IN_TRANSACTION_TIMEOUT_MS", "0")
    fresh = Settings(_env_file=None)
    assert fresh.db_statement_timeout_ms == 5000
    assert fresh.db_idle_in_transaction_timeout_ms == 0


def test_negative_timeouts_are_rejected(monkeypatch):
    monkeypatch.setenv("DB_STATEMENT_TIMEOUT_MS", "-1")
    with pytest.raises(ValueError):
        Settings(_env_file=None)


@pytest.mark.parametrize("url", [LOCAL_PG, DIRECT_PG, POOLER_PG])
def test_every_postgres_url_gets_both_timeouts(url, monkeypatch):
    monkeypatch.setattr(settings, "db_statement_timeout_ms", 15000)
    monkeypatch.setattr(settings, "db_idle_in_transaction_timeout_ms", 30000)
    assert transaction_timeouts(url) == DEFAULTS


def test_sqlite_gets_no_timeouts():
    assert transaction_timeouts(SQLITE) == {}
    assert transaction_timeouts("sqlite://") == {}


@pytest.mark.parametrize(
    "statement,idle,expected",
    [
        (0, 30000, {"idle_in_transaction_session_timeout": "30000ms"}),
        (15000, 0, {"statement_timeout": "15000ms"}),
        (0, 0, {}),
    ],
)
def test_zero_turns_a_timeout_off(statement, idle, expected, monkeypatch):
    monkeypatch.setattr(settings, "db_statement_timeout_ms", statement)
    monkeypatch.setattr(settings, "db_idle_in_transaction_timeout_ms", idle)
    assert transaction_timeouts(LOCAL_PG) == expected


@pytest.mark.parametrize("url", [POOLER_PG, DIRECT_PG, LOCAL_PG])
def test_no_startup_options_parameter(url):
    """PgBouncer (transaction mode) rejects libpq's startup ``options``; the engine never sends it."""
    for env in ({}, {"VERCEL": "1"}):
        connect_args = engine_kwargs(url, env=env)["connect_args"]
        assert "options" not in connect_args
        assert set(connect_args) == {"connect_timeout"}


def test_nothing_is_installed_without_timeouts():
    eng = create_engine("sqlite://")
    try:
        install_transaction_timeouts(eng, {})
        assert not eng.dispatch.begin
        with eng.begin() as conn:
            assert conn.execute(text("SELECT 1")).scalar() == 1
    finally:
        eng.dispose()


def test_listener_is_per_engine_not_global():
    """Migrations (migrations/env.py, vercel_migrate.py) and scripts build their own engines."""
    eng = create_engine("sqlite://")
    other = create_engine("sqlite://")
    try:
        install_transaction_timeouts(eng, {"statement_timeout": "1ms"})
        assert len(eng.dispatch.begin) == 1
        assert not other.dispatch.begin
    finally:
        eng.dispose()
        other.dispose()


def test_live_timeout_tests_are_defined_on_ci_postgres():
    on_postgres = engine.dialect.name == "postgresql"
    defined = "test_app_transactions_start_with_the_timeouts" in globals()
    assert defined == on_postgres
    if os.environ.get("CI") == "true" and os.environ.get("DATABASE_URL", "").startswith("postgresql"):
        assert defined, "CI runs on PostgreSQL but the live engine-timeout tests are not defined"


# --- live PostgreSQL ------------------------------------------------------------

if engine.dialect.name == "postgresql":

    def _engine_with(timeouts: dict, **kwargs):
        eng = create_engine(settings.database_url, **kwargs)
        install_transaction_timeouts(eng, timeouts)
        return eng

    def _server_default(name: str) -> str:
        eng = create_engine(settings.database_url, poolclass=NullPool)
        try:
            with eng.connect() as conn:
                return conn.execute(text(f"SHOW {name}")).scalar()
        finally:
            eng.dispose()

    def test_app_transactions_start_with_the_timeouts():
        assert transaction_timeouts(settings.database_url), "settings turned both timeouts off"
        with SessionLocal() as db:
            shown = dict(
                db.execute(
                    text(
                        "SELECT name, setting::int FROM pg_settings WHERE name IN "
                        "('statement_timeout', 'idle_in_transaction_session_timeout')"
                    )
                ).all()
            )
            db.rollback()
        assert shown == {
            "statement_timeout": settings.db_statement_timeout_ms,
            "idle_in_transaction_session_timeout": settings.db_idle_in_transaction_timeout_ms,
        }

    def test_statement_timeout_cancels_a_runaway_query():
        eng = _engine_with({"statement_timeout": "200ms"}, poolclass=NullPool)
        try:
            with eng.connect() as conn, pytest.raises(DBAPIError) as raised:
                conn.execute(text("SELECT pg_sleep(2)"))
        finally:
            eng.dispose()
        assert raised.value.orig.sqlstate == "57014"  # query_canceled

    def test_idle_in_transaction_timeout_ends_an_abandoned_transaction():
        eng = _engine_with({"idle_in_transaction_session_timeout": "300ms"}, poolclass=NullPool)
        try:
            with eng.connect() as conn:
                conn.execute(text("SELECT 1"))
                time.sleep(1.0)
                with pytest.raises(DBAPIError):
                    conn.execute(text("SELECT 1"))
        finally:
            eng.dispose()

    def test_settings_do_not_outlive_the_transaction():
        """What PgBouncer (transaction mode) would hand to the next client is untouched."""
        defaults = {name: _server_default(name) for name in DEFAULTS}
        eng = _engine_with(dict(DEFAULTS), poolclass=QueuePool, pool_size=1, max_overflow=0)
        try:
            with eng.connect() as conn:
                assert conn.execute(text("SHOW statement_timeout")).scalar() == "15s"
                conn.commit()
            assert eng.pool.checkedin() == 1  # the one server connection is back in the pool
            # The same server connection, used at driver level (no SQLAlchemy begin event).
            raw = eng.raw_connection()
            try:
                cursor = raw.cursor()
                for name, default in defaults.items():
                    cursor.execute(f"SHOW {name}")
                    assert cursor.fetchone()[0] == default, name
                raw.rollback()
            finally:
                raw.close()
        finally:
            eng.dispose()
        assert defaults["statement_timeout"] != "15s"

    def test_a_later_local_setting_still_wins():
        """GET /health lowers statement_timeout for its readiness query; that must still work."""
        with SessionLocal() as db:
            db.execute(text("SELECT set_config('statement_timeout', '2000ms', true)"))
            assert db.execute(text("SHOW statement_timeout")).scalar() == "2s"
            db.rollback()
        with SessionLocal() as db:
            assert db.execute(
                text("SELECT setting::int FROM pg_settings WHERE name = 'statement_timeout'")
            ).scalar() == (settings.db_statement_timeout_ms)

    def test_autocommit_connections_still_work():
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            assert conn.execute(text("SELECT 1")).scalar() == 1

    def test_migration_engines_are_not_affected():
        """Alembic's env.py builds its own engine (vercel_migrate.py sets its own guards)."""
        from sqlalchemy import engine_from_config, pool

        eng = engine_from_config(
            {"sqlalchemy.url": settings.database_url}, prefix="sqlalchemy.", poolclass=pool.NullPool
        )
        try:
            with eng.begin() as conn:
                assert conn.execute(text("SHOW statement_timeout")).scalar() == _server_default("statement_timeout")
                assert conn.execute(text("SHOW statement_timeout")).scalar() != "15s"
        finally:
            eng.dispose()

    def test_readiness_endpoint_still_answers(client):
        response = client.get("/health/ready")
        assert response.status_code == 200, response.text
        assert response.json()["checks"]["database"]["status"] == "up"
