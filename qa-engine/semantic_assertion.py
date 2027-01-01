"""Opt-in comparison of explicitly synthetic, non-sensitive numeric or boolean test data.

Do not call this on user/customer data, identifiers, credentials, or production traces.
An emitted comparison is an individual proof item, never proof of an entire test.
"""

from __future__ import annotations

import inspect
import math
from typing import Any

import pytest


def assert_synthetic_equal(actual: Any, expected: Any, *, request: pytest.FixtureRequest) -> None:
    """Compare safe scalars without bypassing or altering a failing native assertion."""
    if type(actual) not in (bool, int, float) or type(expected) not in (bool, int, float):
        raise TypeError("Synthetic proof accepts boolean or finite numeric scalars only")
    for value in (actual, expected):
        if type(value) is not bool and (not math.isfinite(value) or abs(value) > 1_000_000):
            raise ValueError("Synthetic proof scalar outside supported demonstration range")
    result = type(actual) is type(expected) and actual == expected
    reporter = request.config.pluginmanager.get_plugin("qa-case-evidence")
    if reporter is not None:
        frame = inspect.currentframe()
        caller = frame.f_back if frame else None
        try:
            reporter.synthetic_comparison(
                request.node,
                actual=actual,
                expected=expected,
                passed=result,
                source={"path": reporter._relative(caller.f_code.co_filename), "line": caller.f_lineno}
                if caller is not None
                else None,
            )
        finally:
            del frame, caller
    assert result, "Synthetic numeric/boolean equality failed"
