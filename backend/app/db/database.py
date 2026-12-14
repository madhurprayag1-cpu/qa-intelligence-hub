import os
from collections.abc import Mapping
from typing import Optional

from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from sqlalchemy.pool import NullPool

from app.core.config import settings

# Long-lived (non-serverless) PostgreSQL pool: small, because every app
# instance holds its own pool against a database with a low connection cap.
PG_POOL_SIZE = 2
PG_MAX_OVERFLOW = 3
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


def engine_kwargs(database_url: str, env: Optional[Mapping[str, str]] = None) -> dict:
    """Keyword arguments for create_engine() for this URL and environment.

    SQLite keeps SQLAlchemy's defaults. PostgreSQL on Vercel functions, or
    behind Neon's PgBouncer pooler, uses NullPool: a frozen function must not
    hold connections that go stale while it is suspended, and the pooler
    already does the pooling. Elsewhere PostgreSQL gets a small QueuePool.
    """
    env = os.environ if env is None else env
    kwargs: dict = {
        "pool_pre_ping": True,
        "connect_args": engine_connect_args(database_url),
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


engine = create_engine(settings.database_url, **engine_kwargs(settings.database_url))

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
