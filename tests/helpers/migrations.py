"""Shared helpers of the Alembic migration tests in tests/database (import-only).

Those tests run migrations on a throwaway database: a PostgreSQL database
created next to the test database and force-dropped afterwards, or a SQLite
file on the hermetic SQLite runs. Alembic's env.py reads
``settings.database_url`` on every command, so fixtures patch it for one test.

A scratch PostgreSQL database is only created on a loopback server (the CI
service container is mapped to localhost), never on a shared or production
cluster. Other hosts, such as a docker-compose "postgres" alias, need explicit
opt-in through MIGRATION_ROUNDTRIP_ALLOWED_HOSTS.
"""

import os
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from app.core.config import settings
from app.db.database import engine

MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "backend" / "migrations"
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
ALLOWED_HOSTS = LOCAL_HOSTS | {
    h.strip() for h in os.environ.get("MIGRATION_ROUNDTRIP_ALLOWED_HOSTS", "").split(",") if h.strip()
}


def scratch_database_allowed() -> bool:
    """True if the configured database is PostgreSQL on an allowed host and the environment is not production."""
    url = make_url(settings.database_url)
    return (
        url.get_backend_name() == "postgresql"
        and (url.host or "localhost") in ALLOWED_HOSTS
        and settings.environment.lower() not in {"production", "prod"}
    )


def migration_config() -> Config:
    """Config without an ini file, so env.py does not reconfigure pytest logging."""
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    return config


@contextmanager
def scratch_postgres_database(suffix: str, *setup_sql: str) -> Iterator[str]:
    """Create an empty database ``<test db>_<suffix>_<8 hex>``, yield its URL and force-drop it afterwards.

    Each ``setup_sql`` statement runs on the admin connection right after the
    CREATE; ``{name}`` in it is the new database's name.
    """
    base_url = make_url(settings.database_url)
    name = f"{base_url.database}_{suffix}_{uuid.uuid4().hex[:8]}"
    admin = create_engine(base_url, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}"'))
        for sql in setup_sql:
            conn.execute(text(sql.format(name=name)))
    try:
        yield base_url.set(database=name).render_as_string(hide_password=False)
    finally:
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


def scratch_url_for(monkeypatch, tmp_path, suffix: str, sqlite_name: str, *setup_sql: str) -> Iterator[str]:
    """Body of a ``scratch_url`` fixture: ``yield from`` it.

    On SQLite runs the database is ``tmp_path / sqlite_name``; on PostgreSQL it
    is a scratch database (see scratch_postgres_database). Either way
    ``settings.database_url`` points at it for the test.
    """
    if engine.dialect.name != "postgresql":
        url = f"sqlite:///{tmp_path / sqlite_name}"
        monkeypatch.setattr(settings, "database_url", url)
        yield url
        return
    assert scratch_database_allowed(), "refusing to create a scratch database on a non-local server"
    with scratch_postgres_database(suffix, *setup_sql) as url:
        monkeypatch.setattr(settings, "database_url", url)
        yield url


def query(url: str, sql: str, params: dict | None = None) -> list:
    """All rows of ``sql`` on ``url`` as tuples (a fresh engine, disposed afterwards)."""
    eng = create_engine(url)
    try:
        with eng.connect() as conn:
            return [tuple(row) for row in conn.execute(text(sql), params or {})]
    finally:
        eng.dispose()
