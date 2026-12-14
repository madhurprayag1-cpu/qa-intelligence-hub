"""Production migration guards in backend/vercel_migrate.py on real PostgreSQL.

Covers what SQLite cannot: the transaction-level advisory lock that stops two
concurrent deploys from migrating at once, and the lock_timeout /
statement_timeout that stop a blocked migration from hanging the build.

Like test_migration_roundtrip.py, these create and drop a scratch database, so
they run only against a local/CI PostgreSQL server and never in production.
"""
import contextlib
import os
import subprocess
import sys
import threading
import time
import uuid

import pytest
from alembic import command
from app.core.config import settings
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError
from vercel_migrate import (
    BACKEND_DIR,
    MIGRATION_LOCK_KEY,
    MigrationRefused,
    load_script_directory,
    upgrade_with_guards,
)

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
ALLOWED_HOSTS = LOCAL_HOSTS | {
    h.strip() for h in os.environ.get("MIGRATION_ROUNDTRIP_ALLOWED_HOSTS", "").split(",") if h.strip()
}


def _scratch_database_allowed() -> bool:
    url = make_url(settings.database_url)
    return (
        url.get_backend_name() == "postgresql"
        and (url.host or "localhost") in ALLOWED_HOSTS
        and settings.environment.lower() not in {"production", "prod"}
    )


pytestmark = pytest.mark.skipif(
    not _scratch_database_allowed(),
    reason="needs a local/CI PostgreSQL server (advisory locks, timeouts); never production",
)

CONFIG, SCRIPT = load_script_directory()
HEAD = SCRIPT.get_current_head()
PREVIOUS = SCRIPT.get_revision(HEAD).down_revision


@pytest.fixture()
def scratch_url():
    base_url = make_url(settings.database_url)
    name = f"{base_url.database}_vmig_{uuid.uuid4().hex[:8]}"
    admin = create_engine(base_url, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}"'))
    try:
        yield base_url.set(database=name).render_as_string(hide_password=False)
    finally:
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


@pytest.fixture()
def other_session(scratch_url):
    """A second connection to the scratch database, as another deploy or live traffic."""
    engine = create_engine(scratch_url)
    conn = engine.connect()
    # If a regression drops the guards, the migration would wait on this
    # session forever; end its transaction server-side so the test fails instead.
    conn.execute(text("SET idle_in_transaction_session_timeout = '20s'"))
    conn.commit()
    try:
        yield conn
    finally:
        with contextlib.suppress(Exception):  # the server may have ended it already
            conn.close()
        engine.dispose()


def _revisions(url):
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            if conn.execute(text("SELECT to_regclass('alembic_version')")).scalar() is None:
                return []
            return [r[0] for r in conn.execute(text("SELECT version_num FROM alembic_version"))]
    finally:
        engine.dispose()


def _quiet(_line):
    pass


def _waiting_advisory_locks(conn) -> int:
    return conn.execute(
        text("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted")
    ).scalar()


def test_waiting_deploy_blocks_on_the_lock_then_migrates(scratch_url, other_session):
    other_session.begin()
    other_session.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": MIGRATION_LOCK_KEY})

    logs, errors = [], []

    def deploy():
        try:
            upgrade_with_guards(scratch_url, log=logs.append)
        except Exception as exc:  # noqa: BLE001 - surfaced by the assertion below
            errors.append(exc)

    worker = threading.Thread(target=deploy)
    worker.start()
    observer = create_engine(scratch_url)
    try:
        with observer.connect() as conn:
            deadline = time.monotonic() + 15
            while _waiting_advisory_locks(conn) == 0 and time.monotonic() < deadline:
                time.sleep(0.1)
            assert _waiting_advisory_locks(conn) == 1, "the deploy must wait for the migration lock"
    finally:
        observer.dispose()
    assert worker.is_alive()
    assert _revisions(scratch_url) == []

    other_session.commit()  # the other deploy finishes and releases the lock
    worker.join(timeout=120)
    assert not worker.is_alive() and errors == []
    assert _revisions(scratch_url) == [HEAD]
    assert f"[QAH] Database revision: <empty database> -> {HEAD}" in logs


_DEPLOY_SCRIPT = (
    "import sys, vercel_migrate; "
    "vercel_migrate.upgrade_with_guards(sys.argv[1])"
)


def test_concurrent_deploys_migrate_exactly_once(scratch_url):
    """Three separate processes (as three deploys) race; one migrates, two find nothing to do."""
    deploys = [
        subprocess.Popen(
            [sys.executable, "-c", _DEPLOY_SCRIPT, scratch_url],
            cwd=BACKEND_DIR,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        for _ in range(3)
    ]
    outputs = []
    try:
        for proc in deploys:
            out, _ = proc.communicate(timeout=180)
            outputs.append((proc.returncode, out))
    finally:
        for proc in deploys:
            proc.kill()

    assert [code for code, _ in outputs] == [0, 0, 0], outputs
    migrated = [out for _, out in outputs if f"[QAH] Database migrated to {HEAD}." in out]
    noops = [out for _, out in outputs if "nothing to apply" in out]
    assert len(migrated) == 1 and len(noops) == 2, outputs
    assert _revisions(scratch_url) == [HEAD]


def test_lock_wait_timeout_refuses_and_changes_nothing(scratch_url, other_session):
    other_session.begin()
    other_session.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": MIGRATION_LOCK_KEY})
    started = time.monotonic()
    with pytest.raises(MigrationRefused, match="held the migration lock for longer than 300ms"):
        upgrade_with_guards(scratch_url, lock_wait_timeout="300ms", log=_quiet)
    assert time.monotonic() - started < 30
    other_session.rollback()
    assert _revisions(scratch_url) == []


@pytest.fixture()
def at_previous_release(scratch_url, monkeypatch):
    monkeypatch.setattr(settings, "database_url", scratch_url)  # env.py reads settings
    command.upgrade(CONFIG, PREVIOUS)
    assert _revisions(scratch_url) == [PREVIOUS]
    return scratch_url


def _block_live_tables(conn):
    """Hold every application table, as long-running live traffic would.

    Locks all tables, not one named table, so the test keeps blocking the
    newest migration whichever tables it alters (a hard-coded "flights" lock
    stopped blocking anything once the head migration moved elsewhere).
    """
    conn.begin()
    tables = conn.execute(
        text(
            "SELECT quote_ident(tablename) FROM pg_tables "
            "WHERE schemaname = 'public' AND tablename <> 'alembic_version' "
            "ORDER BY tablename"
        )
    ).scalars().all()
    assert tables, "the previous release must have created tables"
    conn.execute(text(f"LOCK TABLE {', '.join(tables)} IN ACCESS EXCLUSIVE MODE"))


def test_lock_timeout_stops_ddl_blocked_by_live_traffic(at_previous_release, other_session):
    _block_live_tables(other_session)
    with pytest.raises(OperationalError) as excinfo:
        upgrade_with_guards(at_previous_release, lock_timeout="300ms", log=_quiet)
    assert excinfo.value.orig.sqlstate == "55P03"  # lock_not_available
    other_session.rollback()
    assert _revisions(at_previous_release) == [PREVIOUS]  # whole upgrade rolled back


def test_statement_timeout_stops_a_stuck_statement(at_previous_release, other_session):
    _block_live_tables(other_session)
    with pytest.raises(OperationalError) as excinfo:
        upgrade_with_guards(at_previous_release, lock_timeout="60s", statement_timeout="300ms", log=_quiet)
    assert excinfo.value.orig.sqlstate == "57014"  # query_canceled
    other_session.rollback()
    assert _revisions(at_previous_release) == [PREVIOUS]


def test_upgrade_from_previous_release_succeeds_with_default_guards(at_previous_release):
    logs = []
    assert upgrade_with_guards(at_previous_release, log=logs.append) == HEAD
    assert f"[QAH] Database revision: {PREVIOUS} -> {HEAD}" in logs
    assert _revisions(at_previous_release) == [HEAD]
