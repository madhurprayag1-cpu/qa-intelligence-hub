"""P1-10: one global error handler and one error format.

Unhandled errors must come back as JSON ``{detail, error_code, request_id}``
with CORS headers and an X-Request-ID, never as a plain-text 500 or a stack
trace; database integrity conflicts map to 409 in the same shape.
"""
import asyncio
import logging
import sqlite3
from contextlib import contextmanager

import pytest
from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from sqlalchemy.exc import IntegrityError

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
        pytest.param(
            _sqlite_integrity_error("INSERT INTO child (id, code) VALUES (2, 'taken')"), id="sqlite-unique"
        ),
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
        pytest.param(
            _sqlite_integrity_error("INSERT INTO child (id, code) VALUES (4, NULL)"), id="sqlite-not-null"
        ),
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
