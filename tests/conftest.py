import atexit
import os
import shutil
import tempfile
from contextlib import contextmanager
from datetime import date, timedelta
import pytest

# Safety guard first, before anything can open a database connection: the
# suite writes and deletes rows, so it refuses a non-local DATABASE_URL (see
# tests/helpers/db_safety.py) and, with REQUIRE_POSTGRES=1, anything but
# PostgreSQL. Importing settings only reads configuration.
from app.core.config import settings as _settings
from tests.helpers.db_safety import (
    REQUIRE_POSTGRES_ENV,
    non_local_database_error,
    postgres_required,
    require_postgres_error,
    skip_reason,
)

_db_safety_error = non_local_database_error(os.environ, _settings.database_url) or require_postgres_error(
    os.environ, _settings.database_url
)
if _db_safety_error:
    raise pytest.UsageError(_db_safety_error)
_REQUIRE_POSTGRES = postgres_required(os.environ)

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from app.db.database import Base, get_db, SessionLocal, engine as _app_engine
from app.main import app
from app.models.airline import Airline
from app.models.airport import Airport
from app.models.flight import Flight
from app.models.user import UserModel
from app.core.auth import DEMO_USERS, User, create_access_token
from app.db.seed import AIRLINES
from app.db.seed_airports import AIRPORTS
from app.db.seed_flights import FLIGHTS, generate_schedule_flights, get_id, rolling_schedule_window
from tests.helpers.dates import shift_years


# Frozen anchor of the schedule window loaded by migrations f2a3b4c5d6e7 and
# f3b4c5d6e7f8 (tests/database/test_frozen_schedule_migrations.py keeps the
# two in step). The window is 2024-12-14 .. 2029-12-14 on every day. Beyond
# it, every seed run adds a rolling window from tomorrow
# (app.db.seed_flights.rolling_schedule_window), so "tomorrow" always has
# flights, also after 2029-12-13.
SCHEDULE_ANCHOR = date(2026, 12, 14)


def schedule_fixture_dates(today: date) -> list[date]:
    """Days the hermetic fixture seeds: both ends of the rolling window and a few in between.

    Uses shift_years so 29 February maps to 28 February instead of raising
    ValueError, matching the boundary dates of migration f3b4c5d6e7f8.
    """
    return [
        shift_years(today, -2),
        today - timedelta(days=365),
        today + timedelta(days=1),
        today + timedelta(days=365),
        today + timedelta(days=730),
        shift_years(today, 3),
    ]


def hermetic_fixture_dates(today: date) -> set[date]:
    """Days the hermetic SQLite fixture seeds for a run on ``today``.

    Days around the fixed migration anchor, plus tomorrow (searched by route
    coverage and performance tests), which the rolling seed window always
    covers, whatever the year.
    """
    return set(schedule_fixture_dates(SCHEDULE_ANCHOR)) | {rolling_schedule_window(today)[0]}


# Seconds a connection waits for SQLite's write lock before "database is
# locked". Writers queue behind each other instead of failing at once.
OFFLINE_SQLITE_BUSY_TIMEOUT_SECONDS = 30
# Connections kept per thread-safe pool: enough for concurrent request tests
# (8 threads) plus the sessions a test holds open itself.
OFFLINE_SQLITE_POOL_SIZE = 10
OFFLINE_SQLITE_MAX_OVERFLOW = 20


def _offline_sqlite_url() -> str:
    """A fresh SQLite file in a private temporary folder, removed when the run ends.

    A file, not ``:memory:``: an in-memory database lives inside one
    connection, so every session (on every thread) had to share that one
    connection and its transaction (StaticPool). Concurrent requests then
    committed, rolled back or read through each other's cursor: 500s and
    segmentation faults (CF1). A file lets each thread use its own connection
    while all of them see the same data. One file per pytest process, so
    parallel runs never share it.
    """
    directory = tempfile.mkdtemp(prefix="qahub-offline-db-")
    atexit.register(shutil.rmtree, directory, ignore_errors=True)
    return f"sqlite:///{os.path.join(directory, 'offline.db')}"


def _set_offline_sqlite_pragmas(dbapi_connection, _connection_record) -> None:
    cursor = dbapi_connection.cursor()
    try:
        # WAL: readers do not wait for the writer, the writer does not wait
        # for readers. synchronous=OFF: throwaway test data, skip fsyncs.
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=OFF")
    finally:
        cursor.close()


def _create_seeded_sqlite_engine():
    """Create a file-backed SQLite engine seeded with flights, airlines, and airports.

    Each pooled connection is used by one thread at a time (the pool hands it
    out and takes it back), so ``check_same_thread=False`` only lets a
    connection move to another thread between uses, never during one.
    """
    engine = create_engine(
        _offline_sqlite_url(),
        connect_args={"check_same_thread": False, "timeout": OFFLINE_SQLITE_BUSY_TIMEOUT_SECONDS},
        pool_size=OFFLINE_SQLITE_POOL_SIZE,
        max_overflow=OFFLINE_SQLITE_MAX_OVERFLOW,
    )
    event.listen(engine, "connect", _set_offline_sqlite_pragmas)
    atexit.register(engine.dispose)
    Base.metadata.create_all(engine)
    TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    with TestingSession() as db:
        for a in AIRLINES:
            db.add(Airline(**a))
        for ap in AIRPORTS:
            db.add(Airport(**ap))
        db.commit()

        for f in FLIGHTS:
            airline_id = get_id(db, Airline, f["airline"])
            origin_id = get_id(db, Airport, f["origin"])
            dest_id = get_id(db, Airport, f["destination"])
            arrival = f["departure"] + timedelta(minutes=f["duration_minutes"])
            db.add(
                Flight(
                    flight_number=f["flight_number"],
                    airline_id=airline_id,
                    origin_id=origin_id,
                    destination_id=dest_id,
                    departure_time=f["departure"],
                    arrival_time=arrival,
                    duration_minutes=f["duration_minutes"],
                    total_seats=f["total_seats"],
                    available_seats=f["available_seats"],
                    base_price=f["base_price"],
                    active=True,
                )
            )
        db.commit()

        # Keep the hermetic API fixture representative of the production
        # schedule model without loading the full five-year migration dataset.
        generated = []
        for fixture_date in sorted(hermetic_fixture_dates(date.today())):
            generated.extend(generate_schedule_flights(fixture_date, fixture_date))

        for f in generated:
            airline_id = get_id(db, Airline, f["airline"])
            origin_id = get_id(db, Airport, f["origin"])
            dest_id = get_id(db, Airport, f["destination"])
            arrival = f["departure"] + timedelta(minutes=f["duration_minutes"])
            db.add(
                Flight(
                    flight_number=f["flight_number"],
                    airline_id=airline_id,
                    origin_id=origin_id,
                    destination_id=dest_id,
                    departure_time=f["departure"],
                    arrival_time=arrival,
                    duration_minutes=f["duration_minutes"],
                    total_seats=f["total_seats"],
                    available_seats=f["available_seats"],
                    base_price=f["base_price"],
                    active=True,
                )
            )
        db.commit()

    return engine, TestingSession


def auth_headers(email: str = "passenger@qahub.io") -> dict[str, str]:
    record = DEMO_USERS[email]
    token = create_access_token(User(**{key: record[key] for key in ("id", "email", "name", "role")}))
    return {"Authorization": f"Bearer {token}"}


def ensure_user_row(user_id: int) -> None:
    """Give a synthetic test identity its ``users`` row (gap-review S2).

    owner_user_id is a foreign key to users.id, so an identity that is not a
    demo user needs a row before the API can store records it owns. Insert-only
    and idempotent; the row uses an undeliverable address of its own (the
    token's email may repeat across ids) and is never a demo user.
    """
    bind = _app_engine if "DATABASE_URL" in os.environ else _offline_engine
    if bind.dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert as dialect_insert
    else:
        from sqlalchemy.dialects.sqlite import insert as dialect_insert
    row = {
        "id": int(user_id),
        "email": f"test-user-{int(user_id)}@users.invalid",
        "name": f"Test user {int(user_id)}",
        "source": "legacy",
    }
    with bind.begin() as conn:
        conn.execute(dialect_insert(UserModel.__table__).values(**row).on_conflict_do_nothing(index_elements=["id"]))


def auth_headers_for_user(user: User) -> dict[str, str]:
    """Issue a signed test identity without adding a production/demo account.

    The identity gets a ``users`` row (test data only), so records it creates
    satisfy the owner_user_id foreign key.
    """
    ensure_user_row(user.id)
    return {"Authorization": f"Bearer {create_access_token(user)}"}


@contextmanager
def authenticated(client, email: str = "passenger@qahub.io"):
    original = client.headers.get("Authorization")
    client.headers["Authorization"] = auth_headers(email)["Authorization"]
    try:
        yield
    finally:
        if original is None:
            client.headers.pop("Authorization", None)
        else:
            client.headers["Authorization"] = original


@contextmanager
def authenticated_as(client, user: User):
    """Temporarily authenticate a test request as a synthetic identity."""
    original = client.headers.get("Authorization")
    client.headers["Authorization"] = auth_headers_for_user(user)["Authorization"]
    try:
        yield
    finally:
        if original is None:
            client.headers.pop("Authorization", None)
        else:
            client.headers["Authorization"] = original


# Create session-scoped SQLite fallback engine for offline testing
_offline_engine, _offline_session_factory = _create_seeded_sqlite_engine()

if "DATABASE_URL" not in os.environ:
    # Code that opens the app's SessionLocal directly (seeders, tests that set
    # up rows before an API call) must reach the same database as the API's
    # get_db override, not the app's default ./qa_intelligence.db, which has
    # no tables ("no such table", CF1). sessionmaker.configure changes the
    # factory in place, so modules that already imported SessionLocal follow.
    # With DATABASE_URL set (CI, PostgreSQL) nothing changes.
    SessionLocal.configure(bind=_offline_engine)


def _get_offline_db():
    db = _offline_session_factory()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture(autouse=True)
def ensure_offline_ai_provider(monkeypatch):
    """Guarantees tests execute hermetically using mock AI provider."""
    monkeypatch.setenv("AI_PROVIDER", "mock")
    yield


@pytest.fixture(autouse=True)
def ensure_db_override():
    """Autouse fixture guaranteeing get_db override remains active for all tests when offline."""
    if "DATABASE_URL" not in os.environ:
        app.dependency_overrides[get_db] = _get_offline_db
    yield


@pytest.fixture(scope="session")
def client():
    """FastAPI TestClient with automatic offline SQLite fallback when PostgreSQL is not configured."""
    if "DATABASE_URL" not in os.environ:
        app.dependency_overrides[get_db] = _get_offline_db
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(scope="function")
def db_session():
    """Database session fixture routing to seeded SQLite offline, or PostgreSQL in CI."""
    if "DATABASE_URL" not in os.environ:
        db = _offline_session_factory()
    else:
        db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def rollback_session(bind_engine):
    """Session whose writes, commits included, are all rolled back at the end.

    The session joins one outer transaction on a dedicated connection; its
    commit()/rollback() only release or roll back SAVEPOINTs, and the outer
    transaction is rolled back on exit. Only this session sees the data: an
    API call made through ``client`` uses other connections and does not.
    """
    connection = bind_engine.connect()
    outer = connection.begin()
    if connection.dialect.name == "sqlite":
        # pysqlite defers BEGIN until the first DML statement, so a SAVEPOINT
        # would open (and its RELEASE commit) a transaction of its own. Open
        # the outer transaction explicitly so it really wraps the savepoints.
        connection.exec_driver_sql("BEGIN")
    session = Session(bind=connection, join_transaction_mode="create_savepoint", autoflush=False)
    try:
        yield session
    finally:
        session.close()
        if outer.is_active:
            outer.rollback()
        connection.close()


@pytest.fixture(scope="function")
def db_rollback_session():
    """Per-test isolated session for pure database tests (no ``client`` calls).

    PostgreSQL when DATABASE_URL is set, else the seeded offline SQLite. Nothing
    the test writes survives it, so reruns on a shared local database are
    clean. Use ``db_session`` instead when the test also calls the API and the
    API must see the rows.
    """
    bind_engine = _app_engine if "DATABASE_URL" in os.environ else _offline_engine
    with rollback_session(bind_engine) as session:
        yield session


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item, call):
    """With REQUIRE_POSTGRES=1 a skipped test is a failure, never a silent skip."""
    report = yield
    if _REQUIRE_POSTGRES and report.skipped and not hasattr(report, "wasxfail"):
        report.outcome = "failed"
        report.longrepr = (
            f"{REQUIRE_POSTGRES_ENV}=1: test was skipped ({skip_reason(report.longrepr)}); "
            "PostgreSQL-only tests must run, not skip, in this run."
        )
    return report
