"""P1-10: one global error handler and one error format.

Unhandled errors must come back as JSON ``{detail, error_code, request_id}``
with CORS headers and an X-Request-ID, never as a plain-text 500 or a stack
trace; database integrity conflicts map to 409 in the same shape.
"""

import asyncio
import json
import logging
import sqlite3
import types
from contextlib import contextmanager

import pytest
from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from sqlalchemy.exc import IntegrityError, InterfaceError, InternalError, OperationalError, ProgrammingError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from app.core.errors import UnhandledErrorMiddleware
from app.db.database import get_db
from app.main import app

ALLOWED_ORIGIN = "http://localhost:5173"
SECRET_TEXT = "db-password=hunter2 at /srv/internal/path.py"


@contextmanager
def _db_dependency_raises(exc: Exception):
    """Make every route that uses the database raise ``exc``; restore afterwards."""
    previous = app.dependency_overrides.get(get_db)

    def _raise():
        raise exc

    app.dependency_overrides[get_db] = _raise
    try:
        yield
    finally:
        if previous is None:
            app.dependency_overrides.pop(get_db, None)
        else:
            app.dependency_overrides[get_db] = previous


def test_unhandled_exception_returns_json_500_with_cors_and_request_id(client, caplog):
    with caplog.at_level(logging.ERROR, logger="qahub.errors"):
        with _db_dependency_raises(RuntimeError(SECRET_TEXT)):
            response = client.get(
                "/airlines",
                headers={"Origin": ALLOWED_ORIGIN, "X-Request-ID": "req-p1-10-500"},
            )

    assert response.status_code == 500
    assert response.headers["content-type"].startswith("application/json")
    assert response.json() == {
        "detail": "An unexpected error occurred. Quote the request ID when reporting it.",
        "error_code": "INTERNAL_SERVER_ERROR",
        "request_id": "req-p1-10-500",
    }
    assert response.headers.get("access-control-allow-origin") == ALLOWED_ORIGIN
    assert response.headers.get("x-request-id") == "req-p1-10-500"
    # Nothing internal leaks to the client.
    assert SECRET_TEXT not in response.text
    assert "Traceback" not in response.text
    assert "RuntimeError" not in response.text
    # The failure is logged server-side with the request ID and the traceback.
    records = [r for r in caplog.records if getattr(r, "request_id", None) == "req-p1-10-500"]
    assert records, "unhandled error was not logged with its request id"
    assert records[0].exc_info is not None


def test_unhandled_exception_generates_request_id_when_none_supplied(client):
    with _db_dependency_raises(RuntimeError("boom")):
        response = client.get("/airlines", headers={"Origin": ALLOWED_ORIGIN})

    assert response.status_code == 500
    body = response.json()
    assert body["error_code"] == "INTERNAL_SERVER_ERROR"
    assert body["request_id"].startswith("req_")
    assert response.headers.get("x-request-id") == body["request_id"]


def test_disallowed_origin_gets_no_cors_header_on_500(client):
    with _db_dependency_raises(RuntimeError("boom")):
        response = client.get("/airlines", headers={"Origin": "https://evil.example"})

    assert response.status_code == 500
    assert "access-control-allow-origin" not in response.headers


class _FakePgError(Exception):
    """Stands in for a psycopg error: carries the SQLSTATE like the real driver."""

    def __init__(self, message: str, sqlstate: str):
        super().__init__(message)
        self.sqlstate = sqlstate


def _sqlite_integrity_error(statement: str) -> sqlite3.IntegrityError:
    """Run ``statement`` against a real SQLite schema and return the error it raises."""
    conn = sqlite3.connect(":memory:")
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("CREATE TABLE parent (id INTEGER PRIMARY KEY)")
        conn.execute(
            "CREATE TABLE child (id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE, "
            "parent_id INTEGER REFERENCES parent(id))"
        )
        conn.execute("INSERT INTO child (id, code) VALUES (1, 'taken')")
        with pytest.raises(sqlite3.IntegrityError) as info:
            conn.execute(statement)
        return info.value
    finally:
        conn.close()


def _get_with_integrity_error(client, orig: Exception, request_id: str):
    exc = IntegrityError("INSERT INTO bookings ...", {}, orig)
    with _db_dependency_raises(exc):
        return client.get(
            "/airlines",
            headers={"Origin": ALLOWED_ORIGIN, "X-Request-ID": request_id},
        )


CONFLICT_BODY = {
    "detail": "The request conflicts with existing data. Retry, or change the conflicting value.",
    "error_code": "CONFLICT",
}


@pytest.mark.parametrize(
    "orig",
    [
        pytest.param(_FakePgError(f"duplicate key {SECRET_TEXT}", "23505"), id="postgres-unique"),
        pytest.param(_FakePgError(f"violates foreign key {SECRET_TEXT}", "23503"), id="postgres-fk"),
        pytest.param(_sqlite_integrity_error("INSERT INTO child (id, code) VALUES (2, 'taken')"), id="sqlite-unique"),
        pytest.param(
            _sqlite_integrity_error("INSERT INTO child (id, code, parent_id) VALUES (3, 'new', 99)"),
            id="sqlite-fk",
        ),
    ],
)
def test_unique_and_foreign_key_violations_return_409_in_same_shape(client, orig):
    response = _get_with_integrity_error(client, orig, "req-p1-10-409")

    assert response.status_code == 409
    assert response.json() == {**CONFLICT_BODY, "request_id": "req-p1-10-409"}
    assert response.headers.get("access-control-allow-origin") == ALLOWED_ORIGIN
    assert SECRET_TEXT not in response.text
    assert "INSERT" not in response.text


@pytest.mark.parametrize(
    "orig",
    [
        pytest.param(_sqlite_integrity_error("INSERT INTO child (id, code) VALUES (4, NULL)"), id="sqlite-not-null"),
        pytest.param(_FakePgError(f"null value in column {SECRET_TEXT}", "23502"), id="postgres-not-null"),
        pytest.param(_FakePgError(f"violates check constraint {SECRET_TEXT}", "23514"), id="postgres-check"),
        pytest.param(Exception(f"duplicate key {SECRET_TEXT}"), id="unknown"),
    ],
)
def test_other_integrity_errors_return_500_and_log_traceback(client, caplog, orig):
    with caplog.at_level(logging.ERROR, logger="qahub.errors"):
        response = _get_with_integrity_error(client, orig, "req-p1-10-ie500")

    assert response.status_code == 500
    assert response.json() == {
        "detail": "An unexpected error occurred. Quote the request ID when reporting it.",
        "error_code": "INTERNAL_SERVER_ERROR",
        "request_id": "req-p1-10-ie500",
    }
    assert response.headers.get("access-control-allow-origin") == ALLOWED_ORIGIN
    assert SECRET_TEXT not in response.text
    records = [r for r in caplog.records if getattr(r, "request_id", None) == "req-p1-10-ie500"]
    assert records and records[0].exc_info is not None


def test_error_after_streaming_started_is_reraised_without_second_response():
    stream_app = FastAPI()

    @stream_app.get("/stream")
    def stream():
        def body():
            yield b"first chunk"
            raise RuntimeError("stream broke")

        return StreamingResponse(body(), media_type="text/plain")

    asgi = UnhandledErrorMiddleware(stream_app)
    sent: list[dict] = []
    requested = False

    async def receive():
        # Hand over the (empty) body once, then behave like a client that stays
        # connected: StreamingResponse listens for a disconnect while it streams.
        nonlocal requested
        if not requested:
            requested = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await asyncio.Event().wait()

    async def send(message):
        sent.append(message)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": "/stream",
        "raw_path": b"/stream",
        "root_path": "",
        "query_string": b"",
        "headers": [],
        "client": ("testclient", 123),
        "server": ("testserver", 80),
    }

    with pytest.raises(RuntimeError, match="stream broke"):
        asyncio.run(asgi(scope, receive, send))

    starts = [m for m in sent if m["type"] == "http.response.start"]
    assert len(starts) == 1
    assert starts[0]["status"] == 200
    assert all(b"INTERNAL_SERVER_ERROR" not in m.get("body", b"") for m in sent)


@pytest.mark.parametrize("path", ["/health", "/airlines"])
def test_normal_responses_keep_request_id_and_cors(client, path):
    response = client.get(path, headers={"Origin": ALLOWED_ORIGIN})
    assert response.status_code == 200
    assert response.headers.get("access-control-allow-origin") == ALLOWED_ORIGIN
    assert response.headers.get("x-request-id")


# --------------------------------------------------------------------------
# Exact log records, headers and handler wiring (keeps the mutation gate on
# backend/app/core/errors.py meaningful: each assertion pins one behaviour).

INTERNAL_BODY = {
    "detail": "An unexpected error occurred. Quote the request ID when reporting it.",
    "error_code": "INTERNAL_SERVER_ERROR",
}
STORAGE_BODY = {
    "detail": [
        {
            "loc": ["request"],
            "msg": (
                "A value cannot be stored: a number is out of range, a text is too long, "
                "or a text contains a NUL character."
            ),
            "type": "value_error.storage",
        }
    ]
}


def _records(caplog, request_id):
    return [r for r in caplog.records if r.name == "qahub.errors" and getattr(r, "request_id", None) == request_id]


def test_500_is_not_cached_and_logs_method_path_and_exception(client, caplog):
    error = RuntimeError("boom")
    with caplog.at_level(logging.ERROR, logger="qahub.errors"):
        with _db_dependency_raises(error):
            response = client.get("/airlines", headers={"X-Request-ID": "req-log-500"})

    assert response.status_code == 500
    assert response.headers.get("cache-control") == "no-store"
    [record] = _records(caplog, "req-log-500")
    assert record.levelno == logging.ERROR
    assert record.getMessage() == "unhandled request failure"
    assert record.method == "GET"
    assert record.path == "/airlines"
    assert record.exc_info[0] is RuntimeError
    assert record.exc_info[1] is error


def test_non_conflict_integrity_error_logs_method_path_and_exception(client, caplog):
    exc = IntegrityError("INSERT ...", {}, _FakePgError("null value", "23502"))
    with caplog.at_level(logging.ERROR, logger="qahub.errors"):
        with _db_dependency_raises(exc):
            response = client.get("/airlines", headers={"X-Request-ID": "req-log-ie"})

    assert response.status_code == 500
    assert response.headers.get("cache-control") == "no-store"
    [record] = _records(caplog, "req-log-ie")
    assert record.getMessage() == "unhandled request failure"
    assert record.method == "GET"
    assert record.path == "/airlines"
    assert record.exc_info[0] is IntegrityError
    assert record.exc_info[1] is exc


@pytest.mark.parametrize(
    "orig, error_name",
    [
        pytest.param(_FakePgError("duplicate key", "23505"), "_FakePgError", id="postgres"),
        pytest.param(
            _sqlite_integrity_error("INSERT INTO child (id, code) VALUES (5, 'taken')"),
            "IntegrityError",
            id="sqlite",
        ),
    ],
)
def test_conflict_logs_one_warning_with_error_class_only(client, caplog, orig, error_name):
    with caplog.at_level(logging.DEBUG, logger="qahub.errors"):
        response = _get_with_integrity_error(client, orig, "req-log-409")

    assert response.status_code == 409
    [record] = _records(caplog, "req-log-409")
    assert record.levelno == logging.WARNING
    assert record.getMessage() == "database integrity conflict"
    assert record.path == "/airlines"
    assert record.error == error_name
    assert record.exc_info is None


class _FakePsycopg2Error(Exception):
    """psycopg2 exposes the SQLSTATE as ``pgcode`` (no ``sqlstate`` attribute)."""

    def __init__(self, message: str, pgcode: str):
        super().__init__(message)
        self.pgcode = pgcode


@pytest.mark.parametrize("pgcode, expected", [("23505", 409), ("23503", 409), ("23502", 500)])
def test_psycopg2_pgcode_decides_conflict(client, pgcode, expected):
    response = _get_with_integrity_error(client, _FakePsycopg2Error("UNIQUE constraint failed", pgcode), "req-pg2")
    assert response.status_code == expected


def test_integrity_error_without_driver_error_is_500(client):
    response = _get_with_integrity_error(client, None, "req-no-orig")
    assert response.status_code == 500
    assert response.json() == {**INTERNAL_BODY, "request_id": "req-no-orig"}


def test_database_value_error_returns_422_and_logs_warning(client, caplog):
    from sqlalchemy.exc import DataError

    exc = DataError("INSERT ...", {}, _FakePgError(f"value too long {SECRET_TEXT}", "22001"))
    with caplog.at_level(logging.DEBUG, logger="qahub.errors"):
        with _db_dependency_raises(exc):
            response = client.get("/airlines", headers={"Origin": ALLOWED_ORIGIN, "X-Request-ID": "req-422"})

    assert response.status_code == 422
    assert response.json() == STORAGE_BODY
    assert response.headers.get("access-control-allow-origin") == ALLOWED_ORIGIN
    assert SECRET_TEXT not in response.text
    [record] = _records(caplog, "req-422")
    assert record.levelno == logging.WARNING
    assert record.getMessage() == "database rejected a request value"
    assert record.path == "/airlines"
    assert record.error == "_FakePgError"
    assert SECRET_TEXT not in record.getMessage()


def _bare_app():
    """An app with only the exception handlers: no request-ID or JSON-500 middleware."""
    from sqlalchemy.exc import DataError

    from app.core.errors import register_error_handlers

    bare = FastAPI()
    register_error_handlers(bare)

    @bare.get("/integrity")
    def integrity():
        raise IntegrityError("INSERT ...", {}, _FakePgError("duplicate key", "23505"))

    @bare.get("/data")
    def data():
        raise DataError("INSERT ...", {}, _FakePgError("value too long", "22001"))

    @bare.get("/boom")
    def boom():
        raise RuntimeError("boom")

    return bare


def test_registered_handlers_work_without_request_id_middleware(caplog):
    from fastapi.testclient import TestClient

    with TestClient(_bare_app(), raise_server_exceptions=False) as bare_client:
        conflict = bare_client.get("/integrity")
        stored = bare_client.get("/data")
        with caplog.at_level(logging.ERROR, logger="qahub.errors"):
            crashed = bare_client.get("/boom")

    assert conflict.status_code == 409
    assert conflict.json() == {**CONFLICT_BODY, "request_id": None}
    assert stored.status_code == 422
    assert stored.json() == STORAGE_BODY
    # The last-resort Exception handler still answers in the JSON shape.
    assert crashed.status_code == 500
    assert crashed.json() == {**INTERNAL_BODY, "request_id": None}
    assert crashed.headers.get("cache-control") == "no-store"
    [record] = [r for r in caplog.records if r.name == "qahub.errors" and r.levelno == logging.ERROR]
    assert record.getMessage() == "unhandled request failure"
    assert record.request_id is None
    assert record.method == "GET"
    assert record.path == "/boom"
    assert record.exc_info[0] is RuntimeError


def test_last_resort_handler_quotes_request_id_from_state():
    from fastapi.testclient import TestClient

    bare = _bare_app()

    @bare.middleware("http")
    async def set_request_id(request, call_next):
        request.state.request_id = "req-state"
        return await call_next(request)

    with TestClient(bare, raise_server_exceptions=False) as bare_client:
        response = bare_client.get("/boom")

    assert response.status_code == 500
    assert response.json() == {**INTERNAL_BODY, "request_id": "req-state"}


@pytest.mark.parametrize(
    "scope, expected",
    [
        ({}, None),
        ({"state": None}, None),
        ({"state": {"request_id": "req-dict"}}, "req-dict"),
        ({"state": {}}, None),
        ({"state": types.SimpleNamespace(request_id="req-obj")}, "req-obj"),
        ({"state": types.SimpleNamespace()}, None),
    ],
)
def test_request_id_from_scope(scope, expected):
    from app.core.errors import _request_id_from_scope

    assert _request_id_from_scope(scope) == expected


def _http_scope(path: str, state: dict | None = None) -> dict:
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "root_path": "",
        "query_string": b"",
        "headers": [],
        "client": ("testclient", 123),
        "server": ("testserver", 80),
    }
    if state is not None:
        scope["state"] = state
    return scope


async def _receive():
    return {"type": "http.request", "body": b"", "more_body": False}


def test_middleware_answers_json_500_and_logs_scope_details(caplog):
    error = RuntimeError("inner failure")

    async def failing_app(scope, receive, send):
        raise error

    sent: list[dict] = []

    async def send(message):
        sent.append(message)

    with caplog.at_level(logging.ERROR, logger="qahub.errors"):
        asyncio.run(
            UnhandledErrorMiddleware(failing_app)(_http_scope("/raw", {"request_id": "req-mw"}), _receive, send)
        )

    start = sent[0]
    assert start["type"] == "http.response.start"
    assert start["status"] == 500
    headers = dict(start["headers"])
    assert headers[b"cache-control"] == b"no-store"
    assert headers[b"content-type"] == b"application/json"
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    assert json.loads(body) == {**INTERNAL_BODY, "request_id": "req-mw"}
    [record] = _records(caplog, "req-mw")
    assert record.method == "POST"
    assert record.path == "/raw"
    assert record.exc_info[1] is error


def test_error_after_headers_sent_but_before_body_is_reraised():
    async def start_then_fail(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        raise RuntimeError("failed after start")

    sent: list[dict] = []

    async def send(message):
        sent.append(message)

    with pytest.raises(RuntimeError, match="failed after start"):
        asyncio.run(UnhandledErrorMiddleware(start_then_fail)(_http_scope("/half"), _receive, send))

    assert [m["type"] for m in sent] == ["http.response.start"]
    assert sent[0]["status"] == 200


def test_middleware_passes_non_http_scopes_through():
    seen: list[str] = []

    async def lifespan_app(scope, receive, send):
        seen.append(scope["type"])
        raise RuntimeError("lifespan failure is not turned into a response")

    async def send(message):
        raise AssertionError("no response may be sent for a non-HTTP scope")

    with pytest.raises(RuntimeError, match="lifespan failure"):
        asyncio.run(UnhandledErrorMiddleware(lifespan_app)({"type": "lifespan"}, _receive, send))
    assert seen == ["lifespan"]


def test_require_finite_rejects_overflow_with_given_message():
    from fastapi import HTTPException

    from app.core.errors import require_finite

    require_finite([1.0, -2.5, 0.0], "unused")
    with pytest.raises(HTTPException) as info:
        require_finite([1.0, float("inf")], "Total overflowed")
    assert info.value.status_code == 422
    assert info.value.detail == [{"loc": ["body"], "msg": "Total overflowed", "type": "value_error.overflow"}]
    with pytest.raises(HTTPException):
        require_finite([float("nan")], "nan")


# --------------------------------------------------------------------------
# Database unavailable: 503 with a request ID, and nothing else is one.

UNAVAILABLE_BODY = {
    "detail": "The database is temporarily unavailable. Retry later.",
    "error_code": "DATABASE_UNAVAILABLE",
}
OUTAGES = [
    pytest.param(OperationalError("SELECT 1", {}, Exception(SECRET_TEXT)), id="operational"),
    pytest.param(OperationalError("SELECT 1", {}, sqlite3.OperationalError("database is locked")), id="sqlite-locked"),
    pytest.param(InterfaceError("SELECT 1", {}, Exception(SECRET_TEXT)), id="interface"),
    pytest.param(PoolTimeoutError(f"QueuePool limit reached {SECRET_TEXT}"), id="pool-timeout"),
]


@pytest.mark.parametrize("error", OUTAGES)
@pytest.mark.parametrize("path", ["/airports", "/airlines", "/flights", "/search/flights?origin=ATH&destination=SKG"])
def test_unavailable_database_returns_503_with_request_id(client, path, error):
    with _db_dependency_raises(error):
        response = client.get(path, headers={"Origin": ALLOWED_ORIGIN, "X-Request-ID": "req-503"})

    assert response.status_code == 503
    assert response.json() == {**UNAVAILABLE_BODY, "request_id": "req-503"}
    assert response.headers.get("retry-after") == "5"
    assert response.headers.get("cache-control") == "no-store"
    assert response.headers.get("access-control-allow-origin") == ALLOWED_ORIGIN
    assert response.headers.get("x-request-id") == "req-503"
    assert SECRET_TEXT not in response.text


def test_unavailable_database_is_logged_once_with_the_exception(client, caplog):
    error = OperationalError("SELECT 1", {}, Exception("connection refused"))
    with caplog.at_level(logging.DEBUG, logger="qahub.errors"):
        with _db_dependency_raises(error):
            client.get("/airlines", headers={"X-Request-ID": "req-log-503"})

    [record] = _records(caplog, "req-log-503")
    assert record.levelno == logging.ERROR
    assert record.getMessage() == "database unavailable"
    assert record.method == "GET"
    assert record.path == "/airlines"
    assert record.exc_info[0] is OperationalError
    assert record.exc_info[1] is error


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT * FROM missing",
        "SELECT missing FROM parent",
        "SELEC 1",
        "SELECT missing(1)",
        "INSERT INTO parent (x) VALUES (1)",
    ],
)
def test_sqlite_statement_bug_stays_a_500(client, caplog, statement):
    # SQLite reports a wrong statement with the class it uses for an outage.
    conn = sqlite3.connect(":memory:")
    try:
        conn.execute("CREATE TABLE parent (id INTEGER PRIMARY KEY)")
        with pytest.raises(sqlite3.OperationalError) as info:
            conn.execute(statement)
    finally:
        conn.close()

    with caplog.at_level(logging.ERROR, logger="qahub.errors"):
        with _db_dependency_raises(OperationalError(statement, {}, info.value)):
            response = client.get("/airlines", headers={"X-Request-ID": "req-sqlite-bug"})

    assert response.status_code == 500
    assert response.json() == {**INTERNAL_BODY, "request_id": "req-sqlite-bug"}
    [record] = _records(caplog, "req-sqlite-bug")
    assert record.getMessage() == "unhandled request failure"


@pytest.mark.parametrize(
    "error",
    [
        pytest.param(
            ProgrammingError("SELECT", {}, _FakePgError("relation does not exist", "42P01")), id="missing-table"
        ),
        pytest.param(InternalError("SELECT", {}, Exception("driver state")), id="internal"),
        pytest.param(TimeoutError("a Python timeout that is not the pool's"), id="python-timeout"),
        pytest.param(KeyError("bug"), id="code-bug"),
    ],
)
def test_code_and_schema_faults_stay_a_500(client, error):
    with _db_dependency_raises(error):
        response = client.get("/airlines", headers={"X-Request-ID": "req-bug"})
    assert response.status_code == 500
    assert response.json() == {**INTERNAL_BODY, "request_id": "req-bug"}
