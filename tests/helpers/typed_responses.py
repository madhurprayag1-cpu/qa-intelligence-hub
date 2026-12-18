"""Helpers of the typed-response contract tests (import-only)."""

from datetime import datetime

from app.core.timeutil import as_naive_utc


def as_naive_columns(value):
    """``value`` with every datetime as naive UTC: what the columns returned before they became
    timestamptz (P2-7). The untyped route sent naive text; the API still does."""
    if isinstance(value, datetime):
        return as_naive_utc(value)
    if isinstance(value, dict):
        return {key: as_naive_columns(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [as_naive_columns(item) for item in value]
    return value
