"""Structured error responses.

FastAPI documents every 422 response as ``HTTPValidationError``: ``detail`` is
a list of ``{"loc", "msg", "type"}`` objects. Errors raised by handlers use the
same shape, so clients (and the API fuzz gate, ``qa-engine/api_fuzz.py``) can
parse every 422 the same way.

Server faults and database conflicts (unique and foreign-key violations
only) use one JSON shape,
``{"detail", "error_code", "request_id"}``, so a client always gets JSON it can
show and a request ID it can quote, never a plain-text 500 or a stack trace.
"""

from __future__ import annotations

import logging
import math
from typing import Iterable, Sequence, Union, cast

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DataError, IntegrityError
from starlette.types import ASGIApp, ExceptionHandler, Message, Receive, Scope, Send

logger = logging.getLogger("qahub.errors")

Loc = Sequence[Union[str, int]]

STORAGE_ERROR_MESSAGE = (
    "A value cannot be stored: a number is out of range, a text is too long, or a text contains a NUL character."
)


INTERNAL_ERROR_MESSAGE = "An unexpected error occurred. Quote the request ID when reporting it."
INTERNAL_ERROR_CODE = "INTERNAL_SERVER_ERROR"
CONFLICT_MESSAGE = "The request conflicts with existing data. Retry, or change the conflicting value."
CONFLICT_ERROR_CODE = "CONFLICT"


def error_body(detail: str, error_code: str, request_id: str | None) -> dict:
    return {"detail": detail, "error_code": error_code, "request_id": request_id}


def _request_id_from_scope(scope: Scope) -> str | None:
    # ObservabilityMiddleware stores the ID on ``request.state``, which is
    # backed by ``scope["state"]``.
    state = scope.get("state") or {}
    return state.get("request_id") if isinstance(state, dict) else getattr(state, "request_id", None)


def internal_error_response(request_id: str | None) -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content=error_body(INTERNAL_ERROR_MESSAGE, INTERNAL_ERROR_CODE, request_id),
        headers={"Cache-Control": "no-store"},
    )


def validation_detail(msg: str, loc: Loc = ("body",), error_type: str = "value_error") -> list:
    return [{"loc": list(loc), "msg": msg, "type": error_type}]


def unprocessable(msg: str, loc: Loc = ("body",), error_type: str = "value_error") -> HTTPException:
    """A 422 ``HTTPException`` whose body matches ``HTTPValidationError``."""
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail=validation_detail(msg, loc, error_type),
    )


def require_finite(values: Iterable[float], msg: str) -> None:
    """Rejects results that overflowed: JSON has no infinity, so they would be sent as null."""
    if not all(math.isfinite(v) for v in values):
        raise unprocessable(msg, error_type="value_error.overflow")


async def _database_value_error(request: Request, exc: DataError) -> JSONResponse:
    # The database refused a client-supplied value (integer out of range,
    # VARCHAR overflow, NUL byte in text). That is a bad request, not a server
    # fault. Only the error class is logged: the value may be sensitive.
    logger.warning(
        "database rejected a request value",
        extra={
            "request_id": getattr(request.state, "request_id", None),
            "path": request.url.path,
            "error": type(exc.orig).__name__,
        },
    )
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        content={"detail": validation_detail(STORAGE_ERROR_MESSAGE, ("request",), "value_error.storage")},
    )


# SQLSTATE codes (Postgres) and SQLite messages for the constraint failures a
# client can cause by racing another request or naming a missing row. Every
# other integrity failure (NOT NULL, CHECK, unknown) is a server fault.
_CONFLICT_SQLSTATES = frozenset({"23505", "23503"})  # unique_violation, foreign_key_violation
_CONFLICT_SQLITE_MESSAGES = ("UNIQUE constraint failed", "FOREIGN KEY constraint failed")


def _is_conflict(exc: IntegrityError) -> bool:
    # DBAPIError always sets ``orig`` (the driver's exception, or None).
    orig = exc.orig
    sqlstate = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
    if sqlstate:
        return sqlstate in _CONFLICT_SQLSTATES
    message = str(orig)  # "None" when there is no driver error: no marker matches
    return any(marker in message for marker in _CONFLICT_SQLITE_MESSAGES)


async def _integrity_conflict(request: Request, exc: IntegrityError) -> JSONResponse:
    request_id = getattr(request.state, "request_id", None)
    if not _is_conflict(exc):
        # NOT NULL, CHECK or an unknown constraint: a bug, not a client conflict.
        _log_unhandled(exc, request_id, request.method, request.url.path)
        return internal_error_response(request_id)
    # A unique or foreign-key constraint refused the write (for example two
    # requests racing for the same value). Only the error class is logged.
    logger.warning(
        "database integrity conflict",
        extra={
            "request_id": request_id,
            "path": request.url.path,
            "error": type(exc.orig).__name__,
        },
    )
    return JSONResponse(
        status_code=status.HTTP_409_CONFLICT,
        content=error_body(CONFLICT_MESSAGE, CONFLICT_ERROR_CODE, request_id),
    )


def _log_unhandled(exc: BaseException, request_id: str | None, method: str | None, path: str | None) -> None:
    logger.error(
        "unhandled request failure",
        exc_info=(type(exc), exc, exc.__traceback__),
        extra={"request_id": request_id, "method": method, "path": path},
    )


class UnhandledErrorMiddleware:
    """Turns any exception that escapes the routes into the JSON 500 shape.

    Starlette sends ``Exception`` handlers to its outermost
    ``ServerErrorMiddleware``, outside ``CORSMiddleware``, so their responses
    carry no CORS headers and the browser reports a CORS error instead. This
    middleware sits inside CORS and the request-ID middleware, so the 500 gets
    both. If the response has already started, the error is re-raised.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        response_started = False

        async def tracking_send(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, receive, tracking_send)
        except Exception as exc:
            request_id = _request_id_from_scope(scope)
            _log_unhandled(exc, request_id, scope.get("method"), scope.get("path"))
            if response_started:
                raise
            await internal_error_response(request_id)(scope, receive, send)


async def _unhandled_error(request: Request, exc: Exception) -> JSONResponse:
    # Last resort for errors raised outside UnhandledErrorMiddleware (for
    # example in an outer middleware). Still JSON, never a stack trace.
    request_id = getattr(request.state, "request_id", None)
    _log_unhandled(exc, request_id, request.method, request.url.path)
    return internal_error_response(request_id)


def register_error_handlers(app: FastAPI) -> None:
    # Starlette dispatches by exception class but types every handler as taking
    # Exception, so the narrower handler signatures need a cast.
    app.add_exception_handler(DataError, cast(ExceptionHandler, _database_value_error))
    app.add_exception_handler(IntegrityError, cast(ExceptionHandler, _integrity_conflict))
    app.add_exception_handler(Exception, _unhandled_error)
