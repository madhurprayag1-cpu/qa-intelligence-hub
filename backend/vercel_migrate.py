"""Guarded production database migrations, run only on request.

A merge to ``main`` no longer migrates anything: the Vercel build
(``vercel.json`` ``buildCommand``) builds the frontend only. Production
migrations run from the ``migrate-production`` GitHub workflow, which the
nightly gated deploy triggers before it promotes a build.

Modes (mutually exclusive)::

    python3 vercel_migrate.py            # does nothing, exit 0 (never connects)
    python3 vercel_migrate.py --check    # read-only: report current -> head
    python3 vercel_migrate.py --apply    # migrate to head under the guards

Without a flag the script prints ``[QAH] migrations skipped: run with --apply``
and exits 0 without connecting, so an old build command or a stray call can
never touch a database.

``--apply`` migrates only when ``VERCEL_ENV`` is exactly ``production`` (case
and surrounding spaces ignored); an unset, empty or any other value skips and
logs why. Preview environments must never migrate a database they may share
with production. It then applies the guards below and exits 1 with a clear
message when one refuses:

* ``DATABASE_URL`` must be set and must point at PostgreSQL. A missing value
  or a SQLite URL is refused instead of silently migrating a throwaway file.
* The whole upgrade runs in ONE transaction that first takes a PostgreSQL
  transaction-level advisory lock, so two concurrent runs cannot migrate at
  once: the second waits, then finds the schema already at head and does
  nothing. A transaction-level lock also works through Neon's PgBouncer
  pooler (transaction mode), where session-level locks do not.
* ``lock_timeout`` and ``statement_timeout`` are set for that transaction, so
  a migration blocked by live traffic or a runaway statement fails instead of
  hanging.
* The current database revision is read after the lock is held. The target
  revision (the single Alembic head) must be the same revision or a
  descendant of every current one. A revision this code does not know (for
  example one applied by an abandoned branch or a newer deploy) is refused,
  so an older checkout can never run against a newer schema or downgrade it.
* ``current -> target`` is logged before anything is applied. The URL is
  never logged.

``--check`` needs the same PostgreSQL ``DATABASE_URL`` (it does not need
``VERCEL_ENV``) and changes nothing: it reads ``alembic_version`` in a
``READ ONLY`` transaction with the same timeouts, refuses an unknown or newer
revision exactly like ``--apply`` (exit 1) and otherwise prints
``[QAH] Database revision: <current> -> <head>`` or
``[QAH] Database revision: <head> (up to date)`` and exits 0.

The upgrade runs in-process on that locked connection (Alembic's
``EnvironmentContext``), equivalent to ``alembic upgrade head``; it does not
go through ``migrations/env.py``, which opens its own connection.

Run from ``backend/``, as the migrate-production workflow does::

    VERCEL_ENV=production DATABASE_URL=... python3 vercel_migrate.py --check
    VERCEL_ENV=production DATABASE_URL=... python3 vercel_migrate.py --apply
"""
from __future__ import annotations

import argparse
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


SKIPPED_MESSAGE = "[QAH] migrations skipped: run with --apply"


class MigrationRefused(RuntimeError):
    """A guard refused to migrate; the message says why and what to do."""


def should_run_migrations(env: Mapping[str, str]) -> bool:
    """Return True only when ``VERCEL_ENV`` says production (the ``--apply`` gate)."""
    return env.get("VERCEL_ENV", "").strip().lower() == PRODUCTION


def resolve_database_url(env: Mapping[str, str]) -> str:
    """Return the production PostgreSQL URL, normalised like the app does.

    Fails closed: a missing/blank ``DATABASE_URL`` or a non-PostgreSQL URL
    raises :class:`MigrationRefused`. The URL itself is never echoed.
    """
    raw = env.get("DATABASE_URL", "").strip()
    if not raw:
        raise MigrationRefused(
            "DATABASE_URL is not set. Set it to the production PostgreSQL URL "
            "(the migrate-production workflow passes the PRODUCTION_DATABASE_URL "
            "secret); refusing to fall back to a default database."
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


def check_with_guards(
    url: str,
    *,
    lock_timeout: str = LOCK_TIMEOUT,
    statement_timeout: str = STATEMENT_TIMEOUT,
    log: Callable[[str], None] = print,
) -> tuple[tuple[str, ...], str]:
    """Report ``current -> target`` for ``url`` without changing anything.

    Reads ``alembic_version`` in a ``READ ONLY`` transaction (PostgreSQL) that
    is rolled back, takes no migration lock and runs no migration. Refuses an
    unknown or newer revision exactly like :func:`upgrade_with_guards`.
    Returns ``(current_heads, target)``.
    """
    from alembic.runtime.migration import MigrationContext
    from sqlalchemy import create_engine, pool, text

    _config, script = load_script_directory()
    engine = create_engine(url, poolclass=pool.NullPool)
    try:
        with engine.connect() as connection:
            connection.begin()
            try:
                if engine.dialect.name == "postgresql":
                    # Must be the first statement of the transaction.
                    connection.execute(text("SET TRANSACTION READ ONLY"))
                    _set_local(connection, "lock_timeout", lock_timeout)
                    _set_local(connection, "statement_timeout", statement_timeout)

                current = tuple(MigrationContext.configure(connection).get_current_heads())
                target = check_upgrade_path(script, current)
            finally:
                connection.rollback()
        if current == (target,):
            log(f"[QAH] Database revision: {target} (up to date)")
        else:
            log(f"[QAH] Database revision: {describe(current)} -> {target}")
        return current, target
    finally:
        engine.dispose()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="vercel_migrate.py",
        description="Guarded production database migrations. Without a flag: do nothing.",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--apply",
        action="store_true",
        help="migrate to head (only when VERCEL_ENV=production and DATABASE_URL is PostgreSQL)",
    )
    mode.add_argument(
        "--check",
        action="store_true",
        help="read-only: print the current and target revision, change nothing",
    )
    return parser


def main(
    env: Mapping[str, str] | None = None,
    migrate: Callable[[str], object] | None = None,
    argv: list[str] | None = None,
    check: Callable[[str], object] | None = None,
) -> int:
    """Run the mode ``argv`` asks for; return the process exit code.

    ``argv`` is the argument list without the program name. ``None`` means no
    arguments (the script's ``__main__`` passes ``sys.argv[1:]``), so a bare
    call does nothing and never connects.
    """
    args = build_parser().parse_args([] if argv is None else argv)
    if not (args.apply or args.check):
        print(SKIPPED_MESSAGE, flush=True)
        return 0

    env = os.environ if env is None else env

    if args.check:
        check = check or check_with_guards
        print("[QAH] Checking the database revision (read-only)...", flush=True)
        try:
            check(resolve_database_url(env))
        except MigrationRefused as exc:
            print(
                f"[QAH] Refusing to check the production database: {exc}",
                file=sys.stderr,
                flush=True,
            )
            return 1
        return 0

    migrate = migrate or upgrade_with_guards
    vercel_env = env.get("VERCEL_ENV", "").strip() or "<unset>"
    if not should_run_migrations(env):
        print(
            f"[QAH] Skipping database migrations: VERCEL_ENV={vercel_env} "
            "(migrations run only for production).",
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
    sys.exit(main(argv=sys.argv[1:]))
