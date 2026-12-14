"""Run Alembic migrations during a Vercel build, but only for production.

Vercel sets ``VERCEL_ENV`` to ``production``, ``preview`` or ``development``.
Preview builds must never migrate a database: while Preview and Production
share one ``DATABASE_URL``, a preview build would otherwise apply unreviewed
branch migrations to the live database.

The gate fails safe: migrations run only when ``VERCEL_ENV`` is exactly
``production`` (case and surrounding spaces ignored). An unset, empty or any
other value skips them and logs why.

A production build then applies the guards below and fails the build (exit 1)
with a clear message when one refuses:

* ``DATABASE_URL`` must be set and must point at PostgreSQL. A missing value
  or a SQLite URL is refused instead of silently migrating a throwaway file.
* The whole upgrade runs in ONE transaction that first takes a PostgreSQL
  transaction-level advisory lock, so two concurrent deploys cannot migrate
  at once: the second waits, then finds the schema already at head and does
  nothing. A transaction-level lock also works through Neon's PgBouncer
  pooler (transaction mode), where session-level locks do not.
* ``lock_timeout`` and ``statement_timeout`` are set for that transaction, so
  a migration blocked by live traffic or a runaway statement fails the build
  instead of hanging it.
* The current database revision is read after the lock is held. The build's
  target revision (the single Alembic head) must be the same revision or a
  descendant of every current one. A revision this build does not know (for
  example one applied by an abandoned branch or a newer deploy) is refused,
  so an older build can never run against a newer schema or downgrade it.
* ``current -> target`` is logged before anything is applied. The URL is
  never logged.

The upgrade runs in-process on that locked connection (Alembic's
``EnvironmentContext``), equivalent to ``alembic upgrade head``; it does not
go through ``migrations/env.py``, which opens its own connection.

Usage (from ``backend/``, as ``vercel.json`` ``buildCommand`` does)::

    python3 vercel_migrate.py
"""
from __future__ import annotations

import os
import sys
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path

PRODUCTION = "production"
BACKEND_DIR = Path(__file__).resolve().parent
ALEMBIC_INI = BACKEND_DIR / "alembic.ini"

# Fixed key for pg_advisory_xact_lock; every deploy of this app uses the same one.
MIGRATION_LOCK_KEY = 7_311_150_829_134_201_001
# How long a deploy waits for another deploy's migration lock.
LOCK_WAIT_TIMEOUT = "300s"
# Once the lock is held: how long DDL may wait on a table lock held by live
# traffic, and how long any single migration statement may run.
LOCK_TIMEOUT = "10s"
STATEMENT_TIMEOUT = "300s"

_LOCK_NOT_AVAILABLE = "55P03"  # PostgreSQL SQLSTATE raised when lock_timeout expires


class MigrationRefused(RuntimeError):
    """A guard refused to migrate; the message says why and what to do."""


def should_run_migrations(env: Mapping[str, str]) -> bool:
    """Return True only for a Vercel production build."""
    return env.get("VERCEL_ENV", "").strip().lower() == PRODUCTION


def resolve_database_url(env: Mapping[str, str]) -> str:
    """Return the production PostgreSQL URL, normalised like the app does.

    Fails closed: a missing/blank ``DATABASE_URL`` or a non-PostgreSQL URL
    raises :class:`MigrationRefused`. The URL itself is never echoed.
    """
    raw = env.get("DATABASE_URL", "").strip()
    if not raw:
        raise MigrationRefused(
            "DATABASE_URL is not set for this production build. Set it in the "
            "Vercel project's Production environment variables; refusing to "
            "fall back to a default database."
        )

    from app.core.config import Settings
    from sqlalchemy.engine import make_url
    from sqlalchemy.exc import ArgumentError

    url = Settings(database_url=raw).database_url
    try:
        backend = make_url(url).get_backend_name()
    except ArgumentError:
        raise MigrationRefused("DATABASE_URL is not a valid database URL.") from None
    if backend != "postgresql":
        raise MigrationRefused(
            f"DATABASE_URL points at '{backend}', not PostgreSQL. Production "
            "migrations run only against PostgreSQL."
        )
    return url


def load_script_directory():
    """Return (Config, ScriptDirectory) for backend/alembic.ini."""
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    config = Config(str(ALEMBIC_INI))
    return config, ScriptDirectory.from_config(config)


def check_upgrade_path(script, current_heads: Iterable[str]) -> str:
    """Return the target revision, or refuse if upgrading is not forward-only.

    ``current_heads`` are the revisions stored in ``alembic_version`` (empty
    for a new database). The target is the script directory's single head; it
    must equal or descend from every current revision.
    """
    heads = script.get_heads()
    if len(heads) != 1:
        raise MigrationRefused(
            f"this build has {len(heads)} Alembic heads "
            f"({', '.join(sorted(heads)) or 'none'}); expected exactly one. "
            "Merge the migration branches first."
        )
    target = heads[0]
    lineage = {rev.revision for rev in script.walk_revisions(base="base", head=target)}
    for current in current_heads:
        if current not in lineage:
            raise MigrationRefused(
                f"the database is at revision {current}, which is not an ancestor of "
                f"this build's head {target}. It was probably applied by a newer deploy "
                "or an unmerged branch. Refusing to migrate so the schema is never "
                "downgraded or forked; deploy a build that contains that revision, or "
                "repair the database by hand."
            )
    return target


def describe(current_heads: Iterable[str]) -> str:
    heads = sorted(current_heads)
    return ", ".join(heads) if heads else "<empty database>"


def _set_local(connection, name: str, value: str) -> None:
    from sqlalchemy import text

    connection.execute(
        text("SELECT set_config(:name, :value, true)"), {"name": name, "value": value}
    )


def _sqlstate(exc: BaseException) -> str | None:
    orig = getattr(exc, "orig", None)
    return getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)


def _acquire_lock(connection, wait_timeout: str) -> None:
    from sqlalchemy import text
    from sqlalchemy.exc import OperationalError

    _set_local(connection, "lock_timeout", wait_timeout)
    _set_local(connection, "statement_timeout", "0")
    try:
        connection.execute(
            text("SELECT pg_advisory_xact_lock(:key)"), {"key": MIGRATION_LOCK_KEY}
        )
    except OperationalError as exc:
        if _sqlstate(exc) == _LOCK_NOT_AVAILABLE:
            raise MigrationRefused(
                f"another deploy held the migration lock for longer than {wait_timeout}. "
                "Let it finish, then redeploy."
            ) from None
        raise


def upgrade_with_guards(
    url: str,
    *,
    lock_wait_timeout: str = LOCK_WAIT_TIMEOUT,
    lock_timeout: str = LOCK_TIMEOUT,
    statement_timeout: str = STATEMENT_TIMEOUT,
    log: Callable[[str], None] = print,
) -> str:
    """Upgrade ``url`` to head under the guards; return the target revision.

    On PostgreSQL the advisory lock and timeouts apply. Other dialects (only
    reachable from tests; production URLs are PostgreSQL-only) skip them.
    """
    from alembic.runtime.environment import EnvironmentContext
    from alembic.runtime.migration import MigrationContext
    from sqlalchemy import create_engine, pool

    config, script = load_script_directory()
    engine = create_engine(url, poolclass=pool.NullPool)
    try:
        with engine.connect() as connection, connection.begin():
            if engine.dialect.name == "postgresql":
                log("[QAH] Waiting for the database migration lock...")
                _acquire_lock(connection, lock_wait_timeout)
                _set_local(connection, "lock_timeout", lock_timeout)
                _set_local(connection, "statement_timeout", statement_timeout)

            current = MigrationContext.configure(connection).get_current_heads()
            target = check_upgrade_path(script, current)
            log(f"[QAH] Database revision: {describe(current)} -> {target}")
            if tuple(current) == (target,):
                log("[QAH] Database is already at the target revision; nothing to apply.")
                return target

            def _upgrade(rev, _context):
                return script._upgrade_revs(target, rev)

            with EnvironmentContext(
                config, script, fn=_upgrade, destination_rev=target
            ) as environment:
                environment.configure(connection=connection)
                with environment.begin_transaction():
                    environment.run_migrations()
        log(f"[QAH] Database migrated to {target}.")
        return target
    finally:
        engine.dispose()


def main(
    env: Mapping[str, str] | None = None,
    migrate: Callable[[str], object] | None = None,
) -> int:
    """Apply guarded migrations on production builds; skip and log otherwise."""
    env = os.environ if env is None else env
    migrate = migrate or upgrade_with_guards

    vercel_env = env.get("VERCEL_ENV", "").strip() or "<unset>"
    if not should_run_migrations(env):
        print(
            f"[QAH] Skipping database migrations: VERCEL_ENV={vercel_env} "
            "(migrations run only on production builds).",
            flush=True,
        )
        return 0

    print("[QAH] VERCEL_ENV=production: applying database migrations...", flush=True)
    try:
        migrate(resolve_database_url(env))
    except MigrationRefused as exc:
        print(
            f"[QAH] Refusing to migrate the production database: {exc}",
            file=sys.stderr,
            flush=True,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
