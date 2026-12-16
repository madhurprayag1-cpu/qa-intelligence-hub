import os
from collections.abc import Mapping

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from sqlalchemy.pool import NullPool

from app.core.config import settings

# Long-lived (non-serverless) PostgreSQL pool. It keeps 5 warm connections
# so a burst of concurrent requests does not pay connect cost on each one
# (a pool of 2 pushed the concurrent flight-search p95 over its 200 ms
# budget), and caps at 10 per instance, well under Neon's connection limit.
PG_POOL_SIZE = 5
PG_MAX_OVERFLOW = 5
PG_POOL_TIMEOUT_SECONDS = 10
# Neon suspends idle compute after 5 minutes by default; recycle well before
# that so a pooled connection is never older than the server side of it.
PG_POOL_RECYCLE_SECONDS = 240


def engine_connect_args(database_url: str) -> dict:
    """Driver connect options. libpq waits forever by default, so set a bound."""
    if database_url.startswith("postgresql"):
        return {"connect_timeout": settings.db_connect_timeout_seconds}
    return {}


def _is_neon_pooler(database_url: str) -> bool:
    host = make_url(database_url).host or ""
    return "-pooler" in host.lower()


def _is_serverless(env: Mapping[str, str]) -> bool:
    return bool((env.get("VERCEL") or "").strip())


def engine_kwargs(database_url: str, env: Mapping[str, str] | None = None) -> dict:
    """Keyword arguments for create_engine() for this URL and environment.

    Every engine hides bound parameter values in errors and logs. SQLite
    otherwise keeps SQLAlchemy's defaults. PostgreSQL on Vercel functions, or
    behind Neon's PgBouncer pooler, uses NullPool: a frozen function must not
    hold connections that go stale while it is suspended, and the pooler
    already does the pooling. Elsewhere PostgreSQL gets a small QueuePool.
    """
    env = os.environ if env is None else env
    kwargs: dict = {
        "pool_pre_ping": True,
        "connect_args": engine_connect_args(database_url),
        # SQL errors and echo logs show the statement but not its bound
        # values, so a failed query never writes user data (emails, names,
        # tokens) into logs or exception messages.
        "hide_parameters": True,
    }
    if not database_url.startswith("postgresql"):
        return kwargs

    if _is_serverless(env) or _is_neon_pooler(database_url):
        kwargs["poolclass"] = NullPool
    else:
        kwargs.update(
            pool_size=PG_POOL_SIZE,
            max_overflow=PG_MAX_OVERFLOW,
            pool_timeout=PG_POOL_TIMEOUT_SECONDS,
            pool_recycle=PG_POOL_RECYCLE_SECONDS,
        )
    return kwargs


def transaction_timeouts(database_url: str) -> dict[str, str]:
    """PostgreSQL settings every app transaction starts with (roadmap P2-8).

    ``statement_timeout`` stops a runaway query; ``idle_in_transaction_session_timeout``
    ends a session that holds a transaction (and its row locks) open while doing
    nothing. Both come from settings (DB_STATEMENT_TIMEOUT_MS,
    DB_IDLE_IN_TRANSACTION_TIMEOUT_MS); 0 turns one off. Empty for SQLite.
    """
    if not database_url.startswith("postgresql"):
        return {}
    timeouts = {}
    if settings.db_statement_timeout_ms > 0:
        timeouts["statement_timeout"] = f"{int(settings.db_statement_timeout_ms)}ms"
    if settings.db_idle_in_transaction_timeout_ms > 0:
        timeouts["idle_in_transaction_session_timeout"] = f"{int(settings.db_idle_in_transaction_timeout_ms)}ms"
    return timeouts


# Session time zone every app transaction pins (roadmap P2-7). PostgreSQL uses
# it whenever a value crosses between ``timestamp`` and ``timestamptz`` (a
# naive parameter against a timestamptz column, an aware one against a
# timestamp column) and for the offset of timestamptz values it returns. The
# stored timestamps are UTC, so pin UTC instead of trusting the server or
# role default (Neon: GMT; a self-hosted server may use local time).
SESSION_TIME_ZONE = "UTC"


def transaction_settings(database_url: str) -> dict[str, str]:
    """Everything set at the start of each app transaction: the timeouts plus the time zone.

    Empty for SQLite, which has neither.
    """
    if not database_url.startswith("postgresql"):
        return {}
    return {**transaction_timeouts(database_url), "TimeZone": SESSION_TIME_ZONE}


def install_transaction_timeouts(target: Engine, timeouts: Mapping[str, str]) -> None:
    """Apply ``timeouts`` with SET LOCAL semantics at the start of each transaction.

    Why per transaction and not per connection: Neon's pooled URL goes through
    PgBouncer in transaction mode. It rejects the libpq startup ``options``
    parameter, and a session-level ``SET`` would stick to whichever server
    connection PgBouncer hands out next, leaking into other clients.
    ``set_config(name, value, true)`` is transaction-scoped: it lasts exactly
    as long as the transaction PgBouncer pins to one server connection, and
    plain PostgreSQL treats it the same way. One round trip per transaction.

    Listens on this engine only, so other engines (Alembic's in
    migrations/env.py, vercel_migrate.py, the scripts) keep their own settings.
    A later ``set_config(..., true)`` in the same transaction (GET /health)
    still overrides these.
    """
    if not timeouts:
        return
    statement = "SELECT " + ", ".join(
        f"set_config('{name}', '{value}', true)" for name, value in timeouts.items()
    )

    @event.listens_for(target, "begin")
    def _set_transaction_timeouts(conn) -> None:
        conn.exec_driver_sql(statement)


engine = create_engine(settings.database_url, **engine_kwargs(settings.database_url))
install_transaction_timeouts(engine, transaction_settings(settings.database_url))

SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    autocommit=False,
)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
