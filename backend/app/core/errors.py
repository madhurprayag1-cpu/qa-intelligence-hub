"""Structured error responses.

FastAPI documents every 422 response as ``HTTPValidationError``: ``detail`` is
a list of ``{"loc", "msg", "type"}`` objects. Errors raised by handlers use the
same shape, so clients (and the API fuzz gate, ``qa-engine/api_fuzz.py``) can
parse every 422 the same way. FastAPI's own validation errors are cut down to
those three keys, so an answer never repeats the submitted body.

Server faults, an unavailable database (503) and database conflicts (unique
and foreign-key violations only) use one JSON shape,
``{"detail", "error_code", "request_id"}``, so a client always gets JSON it can
show and a request ID it can quote, never a plain-text 500 or a stack trace.
"""

from __future__ import annotations

import json
import logging
import math
from email.message import Message as EmailMessage
from typing import Any, Callable, Iterable, Sequence, Union, cast

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DataError, IntegrityError, InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from starlette.datastructures import Headers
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
UNAVAILABLE_MESSAGE = "The database is temporarily unavailable. Retry later."
UNAVAILABLE_ERROR_CODE = "DATABASE_UNAVAILABLE"
UNAVAILABLE_RETRY_AFTER_SECONDS = 5

# Bounds for a 422 answer. One bad body can hold an error per list item, and
# ``loc`` holds field names the client chose, so both are cut.
MAX_VALIDATION_ERRORS = 50
MAX_ERROR_TEXT_CHARS = 300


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


def _shorten(text: str) -> str:
    return text if len(text) <= MAX_ERROR_TEXT_CHARS else text[:MAX_ERROR_TEXT_CHARS] + "..."


async def _request_validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
    # FastAPI's default answer adds ``input`` and ``ctx``, which repeat the
    # submitted body: a password, a megabyte of text, or a value JSON cannot hold.
    errors = exc.errors()
    detail = [
        {
            "loc": [_shorten(part) if isinstance(part, str) else part for part in error["loc"]],
            "msg": _shorten(error["msg"]),
            "type": error["type"],
        }
        for error in errors[:MAX_VALIDATION_ERRORS]
    ]
    unlisted = len(errors) - len(detail)
    if unlisted:
        detail += validation_detail(f"{unlisted} more errors are not listed.", error_type="value_error.more_errors")
    return JSONResponse(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, content={"detail": detail})


def _is_json(content_type: str | None) -> bool:
    """The content types FastAPI parses as JSON: application/json and application/*+json."""
    if not content_type:
        return False
    message = EmailMessage()
    message["content-type"] = content_type
    subtype = message.get_content_subtype()
    return message.get_content_maintype() == "application" and (subtype == "json" or subtype.endswith("+json"))


def _published_field_names(app: Any) -> frozenset[str]:
    """Every field name in the app's own API document. Any other key in a body is one the caller chose."""
    schemas = app.openapi().get("components", {}).get("schemas", {}) if isinstance(app, FastAPI) else {}
    return frozenset(name for schema in schemas.values() for name in schema.get("properties", {}))


def _is_non_finite(value: Any) -> bool:
    return isinstance(value, float) and not math.isfinite(value)


def _has_half_surrogate_pair(value: Any) -> bool:
    return isinstance(value, str) and any("\ud800" <= char <= "\udfff" for char in value)


def _path_to(is_bad: Callable[[Any], bool], value: Any, field_names: frozenset[str]) -> list[str | int] | None:
    """The path to the first bad value in ``value``, or None. It ends before a key the caller chose."""
    if isinstance(value, dict):
        for key, item in value.items():
            if is_bad(key):
                return []
            path = _path_to(is_bad, item, field_names)
            if path is not None:
                return [key, *path] if key in field_names else []
        return None
    if isinstance(value, list):
        for index, item in enumerate(value):
            path = _path_to(is_bad, item, field_names)
            if path is not None:
                return [index, *path]
        return None
    return [] if is_bad(value) else None


def _loc_of(is_bad: Callable[[Any], bool], value: Any, app: Any) -> list[str | int]:
    try:
        return ["body", *(_path_to(is_bad, value, _published_field_names(app)) or [])]
    except RecursionError:
        return ["body"]


def _unsendable_value(body: bytes, app: Any = None) -> list | None:
    """The 422 detail when ``body`` parses but holds a value JSON cannot carry back, else None."""
    try:
        value = json.loads(body)
    except (ValueError, RecursionError):
        return None  # not readable as JSON: FastAPI answers that itself
    try:
        json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except UnicodeEncodeError:
        return validation_detail(
            "The body holds text that is not valid Unicode (half of a surrogate pair).",
            _loc_of(_has_half_surrogate_pair, value, app),
            error_type="value_error.invalid_text",
        )
    except ValueError:
        return validation_detail(
            "The body holds a number that is NaN or infinite.",
            _loc_of(_is_non_finite, value, app),
            error_type="value_error.non_finite_number",
        )
    except RecursionError:
        return None
    return None


class StrictJsonBodyMiddleware:
    """Answers 422 to a JSON body with NaN, Infinity or half a surrogate pair.

    Python's JSON parser accepts all three, but no JSON response and no UTF-8
    column can hold them, so they used to fail late as a 500. Checked here, in
    one place, because a free-form field (``dict[str, Any]``) or a plain
    ``float`` lets them through model validation.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] != "http"
            or scope["method"] in {"GET", "HEAD", "OPTIONS"}
            or not _is_json(Headers(scope=scope).get("content-type"))
        ):
            await self.app(scope, receive, send)
            return

        chunks: list[bytes] = []
        more_body = True
        while more_body:
            message = await receive()
            if message["type"] != "http.request":
                # The client left mid-body: hand the disconnect on.
                await self.app(scope, _replay_first(message, receive), send)
                return
            chunks.append(message.get("body", b""))
            more_body = message.get("more_body", False)
        body = b"".join(chunks)

        detail = _unsendable_value(body, scope.get("app"))
        if detail is not None:
            response = JSONResponse(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, content={"detail": detail})
            await response(scope, receive, send)
            return
        whole: Message = {"type": "http.request", "body": body, "more_body": False}
        await self.app(scope, _replay_first(whole, receive), send)


def _replay_first(message: Message, receive: Receive) -> Receive:
    """A ``receive`` that returns ``message`` once and then reads the connection again."""
    pending = [message]

    async def replay() -> Message:
        return pending.pop() if pending else await receive()

    return replay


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


# SQLite raises OperationalError for a wrong statement too (PostgreSQL uses
# ProgrammingError). Those are bugs, so they stay a 500.
_SQLITE_STATEMENT_BUGS = ("no such ", "has no column named", "syntax error")


async def _database_unavailable(request: Request, exc: Exception) -> JSONResponse:
    request_id = getattr(request.state, "request_id", None)
    message = str(getattr(exc, "orig", ""))
    if any(marker in message for marker in _SQLITE_STATEMENT_BUGS):
        _log_unhandled(exc, request_id, request.method, request.url.path)
        return internal_error_response(request_id)
    # No connection, a dropped connection, a statement timeout or no free
    # connection in the pool: the same request can work a moment later.
    logger.error(
        "database unavailable",
        exc_info=(type(exc), exc, exc.__traceback__),
        extra={"request_id": request_id, "method": request.method, "path": request.url.path},
    )
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content=error_body(UNAVAILABLE_MESSAGE, UNAVAILABLE_ERROR_CODE, request_id),
        headers={"Cache-Control": "no-store", "Retry-After": str(UNAVAILABLE_RETRY_AFTER_SECONDS)},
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
    app.add_exception_handler(RequestValidationError, cast(ExceptionHandler, _request_validation_error))
    app.add_exception_handler(DataError, cast(ExceptionHandler, _database_value_error))
    app.add_exception_handler(IntegrityError, cast(ExceptionHandler, _integrity_conflict))
    for unavailable in (OperationalError, InterfaceError, PoolTimeoutError):
        app.add_exception_handler(unavailable, _database_unavailable)
    app.add_exception_handler(Exception, _unhandled_error)
    # Added first, so it runs innermost: after the request ID, CORS and the
    # production write guard, right before the routes read the body.
    app.add_middleware(StrictJsonBodyMiddleware)
