"""The test database must be safe to use from several threads at once (CF1).

Offline (no DATABASE_URL) the suite used one in-memory SQLite connection for
every session (StaticPool + check_same_thread=False). Sessions on different
threads then shared one DBAPI connection and one transaction: one thread's
commit or rollback ended another thread's work, and concurrent requests
returned 500s or crashed the interpreter (segmentation fault). The app's own
``SessionLocal`` also pointed at a different, empty SQLite file, so tests that
used it saw "no such table".

These tests run on PostgreSQL in CI too, where they hold as well.
"""

import os
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from sqlalchemy import delete, func, inspect, select

from app.db.database import SessionLocal
from app.models.user import UserModel
from tests.conftest import _offline_session_factory

# Synthetic ids far above demo (1xx-6xx) and legacy owner ids.
FIRST_ID = 9_310_000


def _suite_session_factory():
    """The session factory the API uses in this run (same rule as ``db_session``)."""
    return SessionLocal if "DATABASE_URL" in os.environ else _offline_session_factory


def _synthetic_user(user_id: int) -> UserModel:
    return UserModel(id=user_id, email=f"cf1-{user_id}@users.invalid", name=f"CF1 {user_id}", source="legacy")


def _delete_users(ids: list[int]) -> None:
    with _suite_session_factory()() as db:
        db.execute(delete(UserModel).where(UserModel.id.in_(ids)))
        db.commit()


def test_sessions_do_not_share_one_connection_or_transaction():
    """A session must not see, or be able to end, another session's uncommitted work."""
    factory = _suite_session_factory()
    user_id = FIRST_ID
    writer = factory()
    reader = factory()
    try:
        writer.add(_synthetic_user(user_id))
        writer.flush()  # written, not committed

        seen = reader.scalar(select(func.count()).select_from(UserModel).where(UserModel.id == user_id))
        assert seen == 0, "an uncommitted row of one session is visible to another session"

        # Ending the reader's transaction must not end the writer's.
        reader.rollback()
        writer.commit()
    finally:
        reader.close()
        writer.close()
    try:
        with factory() as check:
            assert check.get(UserModel, user_id) is not None, "another session's rollback discarded this commit"
    finally:
        _delete_users([user_id])


def test_concurrent_sessions_on_threads_keep_their_own_writes():
    """Eight threads write and read back their own rows at the same time."""
    factory = _suite_session_factory()
    ids = [FIRST_ID + 100 + i for i in range(48)]
    start = threading.Barrier(8)

    def work(chunk: list[int]) -> list[int]:
        start.wait(timeout=30)
        stored = []
        for user_id in chunk:
            with factory() as db:
                db.add(_synthetic_user(user_id))
                db.commit()
            with factory() as db:
                row = db.get(UserModel, user_id)
                stored.append(row.id if row else -1)
        return stored

    chunks = [ids[i::8] for i in range(8)]
    try:
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(work, chunks))
        assert sorted(sum(results, [])) == ids
    finally:
        _delete_users(ids)


def test_concurrent_api_requests_all_succeed(client):
    """Concurrent requests through the app (threadpool endpoints) all return 200."""
    travel_date = (date.today() + timedelta(days=1)).isoformat()
    paths = [
        f"/search/flights?origin=ATH&destination=SKG&travel_date={travel_date}",
        "/airports",
        "/airlines",
    ]

    def call(i: int) -> int:
        return client.get(paths[i % len(paths)]).status_code

    with ThreadPoolExecutor(max_workers=8) as pool:
        statuses = list(pool.map(call, range(240)))

    failures = {code: statuses.count(code) for code in set(statuses) if code != 200}
    assert failures == {}, f"non-200 responses under concurrency: {failures}"


def test_app_session_factory_reaches_the_suite_database():
    """Code that opens ``SessionLocal`` directly sees the same, migrated schema as the API."""
    with SessionLocal() as db:
        tables = set(inspect(db.connection()).get_table_names())
    assert {"flights", "users", "healthcare_patients", "healthcare_appointments"} <= tables
