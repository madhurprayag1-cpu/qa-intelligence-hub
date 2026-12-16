"""Shared rate-limit store (W21 RL1): app/core/rate_limit.py on a real database.

Runs on the suite's database: the migrated PostgreSQL of DATABASE_URL (CI), or,
offline, a throwaway SQLite file with only the counters table. Synthetic client
IPs from the documentation ranges (RFC 5737); a fake clock, no sleeps.
"""

from __future__ import annotations

import logging
import os
import re
import secrets
from collections.abc import Iterator

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.core import rate_limit
from app.core.production_safety import ProductionSafetyMiddleware
from app.db.database import engine as app_engine
from app.models.rate_limit import RateLimitCounterModel

WINDOW_START = 1_800_000_000.0  # a multiple of 60


class FakeClock:
    def __init__(self, now: float = WINDOW_START) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def store_engine(tmp_path) -> Iterator[Engine]:
    if "DATABASE_URL" in os.environ:
        yield app_engine  # migrated by alembic upgrade head, like CI
        return
    engine = create_engine(f"sqlite:///{tmp_path / 'rate_limit.db'}")
    RateLimitCounterModel.__table__.create(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def bucket() -> Iterator[str]:
    """A bucket name of this test only, so rows never collide with other tests."""
    ProductionSafetyMiddleware.reset_rate_limits()
    yield f"test/rl1/{secrets.token_hex(6)}"
    ProductionSafetyMiddleware.reset_rate_limits()


@pytest.fixture
def sessions(store_engine, bucket) -> Iterator[tuple[Session, Session]]:
    factory = sessionmaker(bind=store_engine, autoflush=False, autocommit=False)
    first, second = factory(), factory()
    yield first, second
    first.close()
    second.close()
    with store_engine.begin() as conn:
        conn.execute(text("DELETE FROM rate_limit_counters WHERE bucket = :b"), {"b": bucket})


def _rule(bucket: str, limit: int = 20) -> rate_limit.RateLimitRule:
    return rate_limit.RateLimitRule(bucket, limit, 60)


def test_rl4_two_instances_share_one_count(sessions, bucket, store_engine):
    """RL-4: two limiter objects (two instances) with their own sessions on one database."""
    clock = FakeClock()
    instance_a = rate_limit.SharedRateLimiter(clock=clock)
    instance_b = rate_limit.SharedRateLimiter(clock=clock)
    session_a, session_b = sessions
    key = rate_limit.client_key("192.0.2.10")
    rule = _rule(bucket)

    decisions = [
        (instance_a if i % 2 == 0 else instance_b).hit(session_a if i % 2 == 0 else session_b, rule, key)
        for i in range(21)
    ]

    assert [d.allowed for d in decisions] == [True] * 20 + [False]
    assert [d.count for d in decisions] == list(range(1, 22))
    assert {d.source for d in decisions} == {"shared"}
    assert decisions[-1].retry_after == 60
    with store_engine.connect() as conn:
        stored = conn.execute(
            text("SELECT request_count FROM rate_limit_counters WHERE bucket = :b"), {"b": bucket}
        ).scalar_one()
    assert stored == 21


def test_rl3_window_rolls_over_with_injected_clock(sessions, bucket):
    clock = FakeClock(WINDOW_START + 15.5)
    limiter = rate_limit.SharedRateLimiter(clock=clock)
    session, _ = sessions
    key = rate_limit.client_key("192.0.2.11")
    rule = _rule(bucket, limit=3)

    assert [limiter.hit(session, rule, key).allowed for _ in range(3)] == [True, True, True]
    blocked = limiter.hit(session, rule, key)
    assert not blocked.allowed
    assert blocked.retry_after == 45  # ceil(60 - 15.5)

    clock.now = WINDOW_START + 59.2
    assert limiter.hit(session, rule, key).retry_after == 1  # never 0

    clock.now = WINDOW_START + 60  # next window
    fresh = limiter.hit(session, rule, key)
    assert fresh.allowed and fresh.count == 1 and fresh.retry_after == 60


def test_rl5_clients_have_separate_budgets(sessions, bucket):
    limiter = rate_limit.SharedRateLimiter(clock=FakeClock())
    session, _ = sessions
    rule = _rule(bucket, limit=2)
    first = rate_limit.client_key("192.0.2.12")
    second = rate_limit.client_key("192.0.2.13")

    assert [limiter.hit(session, rule, first).allowed for _ in range(3)] == [True, True, False]
    assert limiter.hit(session, rule, second).allowed


def test_rl7_only_a_keyed_hash_of_the_ip_is_stored(sessions, bucket, store_engine):
    ip = "192.0.2.14"
    limiter = rate_limit.SharedRateLimiter(clock=FakeClock())
    session, _ = sessions
    limiter.hit(session, _rule(bucket), rate_limit.client_key(ip))

    with store_engine.connect() as conn:
        rows = conn.execute(select(RateLimitCounterModel.__table__).where(text("bucket = :b")), {"b": bucket}).all()
    assert len(rows) == 1
    stored = rows[0]._mapping
    assert re.fullmatch(r"[0-9a-f]{64}", stored["client_key"])
    assert all(ip not in str(value) for value in stored.values())
    assert stored["client_key"] == rate_limit.client_key(ip)
    assert stored["client_key"] != rate_limit.client_key("192.0.2.15")


def test_rl7_rows_older_than_two_windows_are_deleted(sessions, bucket, store_engine):
    clock = FakeClock()
    limiter = rate_limit.SharedRateLimiter(clock=clock, cleanup_every=1000)
    session, _ = sessions
    rule = _rule(bucket)
    key = rate_limit.client_key("192.0.2.16")
    for offset in (0, 60, 120):  # three consecutive windows
        clock.now = WINDOW_START + offset
        limiter.hit(session, rule, key)

    sweeper = rate_limit.SharedRateLimiter(clock=clock, cleanup_every=1)  # cleans on its first hit
    clock.now = WINDOW_START + 180
    sweeper.hit(session, rule, key)

    with store_engine.connect() as conn:
        windows = sorted(
            conn.execute(
                text("SELECT window_start FROM rate_limit_counters WHERE bucket = :b"), {"b": bucket}
            ).scalars()
        )
    # Current window (180) and the previous one (120) stay; 0 and 60 are >= 2 windows old.
    assert windows == [int(WINDOW_START) + 120, int(WINDOW_START) + 180]


def test_cleanup_runs_only_every_nth_hit(sessions, bucket):
    limiter = rate_limit.SharedRateLimiter(clock=FakeClock(), cleanup_every=5)
    session, _ = sessions
    due = [limiter._cleanup_due() for _ in range(10)]
    assert due == [False, False, False, False, True] * 2


def test_rl6_missing_table_falls_back_with_same_limit(sessions, bucket, monkeypatch, caplog):
    """RL-6: the real database answers "no such table"; the limiter still limits, never raises."""
    monkeypatch.setattr(
        rate_limit,
        "_UPSERT",
        text(
            "INSERT INTO rate_limit_counters_absent (bucket, client_key, window_start, request_count) "
            "VALUES (:bucket, :client_key, :window_start, 1) RETURNING request_count"
        ),
    )
    limiter = rate_limit.SharedRateLimiter(clock=FakeClock(WINDOW_START + 10))
    session, _ = sessions
    ip = "192.0.2.17"
    key = rate_limit.client_key(ip)

    with caplog.at_level(logging.WARNING, logger="qahub.rate_limit"):
        decisions = [limiter.hit(session, _rule(bucket), key) for _ in range(21)]

    assert [d.allowed for d in decisions] == [True] * 20 + [False]
    assert {d.source for d in decisions} == {"fallback"}
    assert decisions[-1].retry_after == 60  # oldest counted request was at +10 s
    warnings = [r for r in caplog.records if r.name == "qahub.rate_limit"]
    assert len(warnings) == 1
    assert ip not in warnings[0].getMessage() and key not in warnings[0].getMessage()
    # The session is usable again (rolled back, not left in a failed transaction).
    assert session.execute(text("SELECT 1")).scalar_one() == 1


class _BrokenSession:
    """Stands in for a session whose database is unreachable."""

    def __init__(self) -> None:
        self.executes = 0
        self.rollbacks = 0

    def execute(self, *args, **kwargs):
        self.executes += 1
        raise OperationalError("SELECT 1", {}, Exception("connection refused"))

    def commit(self) -> None:  # pragma: no cover - never reached
        raise AssertionError("commit after a failed execute")

    def rollback(self) -> None:
        self.rollbacks += 1
        raise OperationalError("ROLLBACK", {}, Exception("connection lost"))


def test_rl6_database_down_uses_fallback_and_skips_store_for_a_while(bucket):
    clock = FakeClock()
    limiter = rate_limit.SharedRateLimiter(clock=clock)
    broken = _BrokenSession()
    key = rate_limit.client_key("192.0.2.18")
    rule = _rule(bucket, limit=2)

    decisions = [limiter.hit(broken, rule, key) for _ in range(3)]  # type: ignore[arg-type]  # fake session stands in for an unreachable DB
    assert [d.allowed for d in decisions] == [True, True, False]
    # Only the first request paid for the failed store; the next ones went straight to the fallback.
    assert broken.executes == 1 and broken.rollbacks == 1

    clock.now = WINDOW_START + rate_limit.STORE_RETRY_SECONDS + 1
    limiter.hit(broken, rule, key)  # type: ignore[arg-type]  # fake session stands in for an unreachable DB
    assert broken.executes == 2  # the store is tried again after the pause


def test_reset_rate_limits_starts_a_fresh_budget(sessions, bucket):
    """Existing fixtures call ProductionSafetyMiddleware.reset_rate_limits(): it resets this store too."""
    limiter = rate_limit.SharedRateLimiter(clock=FakeClock())
    session, _ = sessions
    rule = _rule(bucket, limit=1)
    ip = "192.0.2.19"
    assert limiter.hit(session, rule, rate_limit.client_key(ip)).allowed
    assert not limiter.hit(session, rule, rate_limit.client_key(ip)).allowed

    ProductionSafetyMiddleware.reset_rate_limits()

    assert limiter.hit(session, rule, rate_limit.client_key(ip)).allowed
