"""Calendar helpers for tests that build dates relative to today.

``value.replace(year=value.year + n)`` raises ``ValueError`` when ``value`` is
29 February and the target year is not a leap year, so a suite that shifts
"today" by whole years fails on every 29 February (next: 2028-02-29).
"""

from datetime import date
from typing import TypeVar

D = TypeVar("D", bound=date)  # date or datetime


def shift_years(value: D, years: int) -> D:
    """Return ``value`` moved by ``years`` calendar years.

    29 February moves to 28 February when the target year has no 29 February,
    the same rule the f3b4c5d6e7f8 migration uses for its boundary dates. Every
    other day gives exactly what ``value.replace(year=...)`` gives.
    """
    target = value.year + years
    try:
        return value.replace(year=target)
    except ValueError:
        return value.replace(year=target, day=28)
