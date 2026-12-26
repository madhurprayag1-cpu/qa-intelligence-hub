"""One place for "now" and for UTC timestamp normalisation (roadmap P2-7).

The timestamp columns are moving from ``timestamp without time zone`` (naive,
UTC by convention) to ``timestamptz`` in two steps:

1. this code, which works on both column types, goes live first;
2. a later revision converts the columns (``USING col AT TIME ZONE 'UTC'``).

Production migrates before it promotes new code, so for a few minutes the
code of step 1 reads ``timestamptz`` columns. The PostgreSQL driver then
returns aware datetimes (in the session time zone, pinned to UTC by
``app.db.database``), where the old columns return naive ones. Everything
that compares, subtracts or prints a stored timestamp therefore goes through
the helpers here, which give the same answer for either kind of value.

API output: the JSON the API has always sent for a stored timestamp is a
naive ISO 8601 string, ``2026-10-15T09:00:00`` or ``2026-10-15T09:00:00.123456``
(``datetime.isoformat()`` of a naive UTC value: no offset, no ``Z``).
``isoformat_utc`` keeps exactly that text whatever the driver returns;
``isoformat_utc_z`` keeps the ``...Z`` text of the few fields that appended a
literal ``Z``.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated, Optional, overload

from pydantic import AfterValidator, WithJsonSchema

UTC = timezone.utc

__all__ = [
    "UTC",
    "NaiveUtcDateTime",
    "as_naive_utc",
    "isoformat_utc",
    "isoformat_utc_z",
    "to_aware",
    "utc_now",
]


def utc_now() -> datetime:
    """The current instant as an aware UTC datetime (replaces ``datetime.utcnow()``)."""
    return datetime.now(UTC)


def to_aware(value: Optional[datetime]) -> Optional[datetime]:
    """``value`` as an aware UTC datetime; a naive value is read as UTC. None stays None."""
    if value is None:
        return None
    if value.tzinfo is None or value.tzinfo.utcoffset(value) is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


@overload
def as_naive_utc(value: datetime) -> datetime: ...
@overload
def as_naive_utc(value: None) -> None: ...
@overload
def as_naive_utc(value: Optional[datetime]) -> Optional[datetime]: ...
def as_naive_utc(value: Optional[datetime]) -> Optional[datetime]:
    """``value`` as a naive datetime holding the UTC wall time. None stays None.

    An aware value (any offset) is converted to UTC first; a naive value is
    already UTC by convention and comes back unchanged.
    """
    if value is None:
        return None
    if value.tzinfo is None or value.tzinfo.utcoffset(value) is None:
        return value.replace(tzinfo=None)
    return value.astimezone(UTC).replace(tzinfo=None)


def isoformat_utc(value: datetime) -> str:
    """The API's text for a stored timestamp: naive UTC ISO 8601, no offset."""
    return as_naive_utc(value).isoformat()


def isoformat_utc_z(value: datetime) -> str:
    """Naive UTC ISO 8601 followed by a literal ``Z`` (fields that always sent one)."""
    return isoformat_utc(value) + "Z"


# A response-model field for a stored timestamp. Validation turns any value
# into naive UTC, so pydantic serialises it exactly as before
# (``2026-10-15T09:00:00``, never ``...Z`` or ``+00:00``). The OpenAPI schema is
# a plain string: the ``date-time`` format (RFC 3339) would require an offset.
NaiveUtcDateTime = Annotated[
    datetime,
    AfterValidator(as_naive_utc),
    WithJsonSchema({"type": "string", "description": "UTC, ISO 8601, sent without an offset."}),
]
