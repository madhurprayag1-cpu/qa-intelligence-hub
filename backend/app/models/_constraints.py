"""Helpers for the CHECK constraints declared in model ``__table_args__``.

Migration c8d9e0f1a2b3 creates the same constraints (NOT VALID on PostgreSQL).
Migrations keep their own frozen copy of each condition, so editing a value
list here needs a new migration as well.
"""

from typing import Iterable


def one_of(column: str, values: Iterable[str]) -> str:
    """SQL condition ``column IN ('A', 'B')`` for a closed set of status strings."""
    items = list(values)
    if not items or any("'" in value for value in items):
        raise ValueError(f"invalid value list for {column}: {items!r}")
    return f"{column} IN ({', '.join(repr(str(value)) for value in items)})"
