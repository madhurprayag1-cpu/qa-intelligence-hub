"""Shared response models: a generic page and the documented error shapes.

The API answers errors in three shapes. Each one is modelled here so a
route can document it with ``responses={...: {"model": ...}}``; none of them
changes what a client receives.

* ``ErrorDetail``: ``{"detail": "..."}``. Every ``HTTPException`` a route
  raises with a text detail (401, 403, 404, 409, 503 and so on).
* ``ErrorEnvelope``: ``{"detail", "error_code", "request_id"}``. Unexpected
  server faults (500), an unreachable database (503) and database
  unique/foreign-key conflicts (409), built by ``app.core.errors.error_body``.
* Validation errors (422) keep FastAPI's built-in ``HTTPValidationError``
  (``{"detail": [{"loc", "msg", "type"}]}``); ``app.core.errors.unprocessable``
  raises the same shape from handlers.

``Page[T]`` is the one model for paginated lists. No route returns it yet:
today's paginated lists (for example the healthcare lists with limit/offset)
return a bare JSON array, and wrapping them would break their clients. New
paginated routes should return ``Page[T]``.
"""

from __future__ import annotations

from typing import Generic, List, Optional, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class Page(BaseModel, Generic[T]):
    """One page of a list: the items plus what is needed to fetch the next page."""

    items: List[T] = Field(description="The items on this page, in the list's order.")
    total: int = Field(ge=0, description="Number of items across all pages.")
    limit: int = Field(ge=1, description="Maximum number of items on one page.")
    offset: int = Field(ge=0, description="Number of items skipped before this page.")


class ErrorDetail(BaseModel):
    """Body of an ``HTTPException`` raised by a route (``{"detail": "..."}``)."""

    detail: str = Field(description="Human-readable reason for the error.")


class ErrorEnvelope(BaseModel):
    """Body of a server fault (500), a database outage (503) or a database conflict (409).

    See ``app.core.errors.error_body``. Quote ``request_id`` when reporting it.
    """

    detail: str = Field(description="Human-readable reason for the error.")
    error_code: str = Field(description="Stable machine-readable code, e.g. INTERNAL_SERVER_ERROR or CONFLICT.")
    request_id: Optional[str] = Field(description="The request's X-Request-ID, or null when none was assigned.")
