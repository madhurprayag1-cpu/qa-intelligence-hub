"""Structured client errors that match the documented 422 contract.

FastAPI documents every 422 response as ``HTTPValidationError``: ``detail`` is
a list of ``{"loc", "msg", "type"}`` objects. Errors raised by handlers use the
same shape, so clients (and the API fuzz gate, ``qa-engine/api_fuzz.py``) can
parse every 422 the same way.
"""
from __future__ import annotations

import logging
import math
from typing import Iterable, Sequence, Union

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DataError

logger = logging.getLogger("qahub.errors")

Loc = Sequence[Union[str, int]]

STORAGE_ERROR_MESSAGE = (
    "A value cannot be stored: a number is out of range, a text is too long, "
    "or a text contains a NUL character."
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
            "error": type(getattr(exc, "orig", exc)).__name__,
        },
    )
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        content={"detail": validation_detail(STORAGE_ERROR_MESSAGE, ("request",), "value_error.storage")},
    )


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(DataError, _database_value_error)
