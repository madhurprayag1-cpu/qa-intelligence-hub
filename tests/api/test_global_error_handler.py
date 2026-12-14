"""P1-10: one global error handler and one error format.

Unhandled errors must come back as JSON ``{detail, error_code, request_id}``
with CORS headers and an X-Request-ID, never as a plain-text 500 or a stack
trace; database integrity conflicts map to 409 in the same shape.
"""
import logging
from contextlib import contextmanager

import pytest
from sqlalchemy.exc import IntegrityError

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


def test_integrity_error_returns_409_in_same_shape(client):
    exc = IntegrityError("INSERT INTO bookings ...", {}, Exception(f"duplicate key {SECRET_TEXT}"))
    with _db_dependency_raises(exc):
        response = client.get(
            "/airlines",
            headers={"Origin": ALLOWED_ORIGIN, "X-Request-ID": "req-p1-10-409"},
        )

    assert response.status_code == 409
    assert response.json() == {
        "detail": "The request conflicts with existing data. Retry, or change the conflicting value.",
        "error_code": "CONFLICT",
        "request_id": "req-p1-10-409",
    }
    assert response.headers.get("access-control-allow-origin") == ALLOWED_ORIGIN
    assert SECRET_TEXT not in response.text
    assert "INSERT" not in response.text


@pytest.mark.parametrize("path", ["/health", "/airlines"])
def test_normal_responses_keep_request_id_and_cors(client, path):
    response = client.get(path, headers={"Origin": ALLOWED_ORIGIN})
    assert response.status_code == 200
    assert response.headers.get("access-control-allow-origin") == ALLOWED_ORIGIN
    assert response.headers.get("x-request-id")
