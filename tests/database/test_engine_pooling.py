"""Engine pool selection for serverless (Vercel) and Neon PostgreSQL (roadmap P2-8).

Pure unit tests: engines are created but never connected, so no database is needed.
"""

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.pool import NullPool, QueuePool

from app.core.config import settings
from app.db.database import (
    PG_MAX_OVERFLOW,
    PG_POOL_RECYCLE_SECONDS,
    PG_POOL_SIZE,
    engine_kwargs,
)

DIRECT_PG = "postgresql+psycopg://u:p@ep-cool-name-123456.eu-central-1.aws.neon.tech/db"
POOLER_PG = "postgresql+psycopg://u:p@ep-cool-name-123456-pooler.eu-central-1.aws.neon.tech/db"
LOCAL_PG = "postgresql+psycopg://u:p@localhost:5432/db"
SQLITE = "sqlite:///./qa_intelligence.db"


def _pool(url: str, env: dict):
    eng = create_engine(url, **engine_kwargs(url, env=env))
    try:
        return eng.pool
    finally:
        eng.dispose()


@pytest.mark.parametrize("env", [{}, {"VERCEL": "1"}])
def test_sqlite_behaviour_unchanged(env):
    assert engine_kwargs(SQLITE, env=env) == {"pool_pre_ping": True, "connect_args": {}, "hide_parameters": True}


@pytest.mark.parametrize("url", [LOCAL_PG, DIRECT_PG])
def test_long_lived_postgres_gets_bounded_recycled_pool(url):
    kwargs = engine_kwargs(url, env={})
    assert "poolclass" not in kwargs
    assert kwargs["pool_pre_ping"] is True
    assert kwargs["connect_args"] == {"connect_timeout": settings.db_connect_timeout_seconds}
    assert kwargs["pool_size"] == PG_POOL_SIZE
    assert kwargs["max_overflow"] == PG_MAX_OVERFLOW
    # Warm enough for the load benchmark's 6 concurrent requests without
    # opening throwaway overflow connections, and capped per instance.
    assert PG_POOL_SIZE >= 5
    assert PG_POOL_SIZE + PG_MAX_OVERFLOW <= 10
    # Below Neon's default 5-minute idle suspend.
    assert 0 < kwargs["pool_recycle"] == PG_POOL_RECYCLE_SECONDS < 300

    pool = _pool(url, {})
    assert isinstance(pool, QueuePool)
    assert pool.size() == PG_POOL_SIZE


@pytest.mark.parametrize(
    "url,env",
    [
        (DIRECT_PG, {"VERCEL": "1"}),
        (LOCAL_PG, {"VERCEL": "1"}),
        (POOLER_PG, {}),
        (POOLER_PG, {"VERCEL": "1"}),
        (POOLER_PG.replace("-pooler", "-POOLER"), {}),
    ],
)
def test_serverless_or_neon_pooler_uses_nullpool(url, env):
    kwargs = engine_kwargs(url, env=env)
    assert kwargs["poolclass"] is NullPool
    assert kwargs["pool_pre_ping"] is True
    assert kwargs["connect_args"] == {"connect_timeout": settings.db_connect_timeout_seconds}
    for queue_only in ("pool_size", "max_overflow", "pool_recycle", "pool_timeout"):
        assert queue_only not in kwargs
    assert isinstance(_pool(url, env), NullPool)


@pytest.mark.parametrize("value", ["", "   "])
def test_empty_vercel_variable_is_not_serverless(value):
    assert "poolclass" not in engine_kwargs(DIRECT_PG, env={"VERCEL": value})


def test_defaults_to_process_environment(monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    assert engine_kwargs(DIRECT_PG)["poolclass"] is NullPool
    monkeypatch.delenv("VERCEL")
    assert "poolclass" not in engine_kwargs(DIRECT_PG)


@pytest.mark.parametrize("url", [SQLITE, LOCAL_PG, DIRECT_PG, POOLER_PG])
def test_every_engine_hides_bound_parameters(url):
    assert engine_kwargs(url, env={})["hide_parameters"] is True


def test_sql_error_does_not_contain_parameter_values():
    from app.db.database import engine as app_engine

    assert app_engine.hide_parameters is True
    eng = create_engine("sqlite://", **engine_kwargs("sqlite://", env={}))
    secret = "person@example.com"
    try:
        with eng.connect() as conn, pytest.raises(DBAPIError) as raised:
            conn.execute(text("SELECT * FROM missing_table WHERE email = :email"), {"email": secret})
    finally:
        eng.dispose()
    assert secret not in str(raised.value)
    assert "hidden due to hide_parameters" in str(raised.value)
