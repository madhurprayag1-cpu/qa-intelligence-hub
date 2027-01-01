"""Narrow native pytest evidence for simple HTTP status assertions only.

Never evaluate source or inspect live response data here. Native pytest's
evaluated explanation is not independent semantic proof.
"""

from __future__ import annotations

import ast
import re
import tokenize
from http import HTTPStatus
from pathlib import Path


_EXPRESSION = re.compile(r"[A-Za-z_]\w*\.status_code == ([1-5][0-9]{2})", re.ASCII)
_NATIVE = re.compile(
    r"([1-5][0-9]{2}) == ([1-5][0-9]{2})\n"
    r" \+  where ([1-5][0-9]{2}) = <Response \[([1-5][0-9]{2}) ([A-Za-z][A-Za-z -]*)\]>\.status_code"
)


def status_comparison(
    root: Path,
    source: dict | None,
    expected_file: str | None,
    *,
    native_explanation: str,
    passed: bool,
    orig: str | None = None,
) -> dict | None:
    """Accept only exact assertion source and a tightly constrained native explanation."""
    if not isinstance(source, dict) or source.get("path") != expected_file:
        return None
    path = source.get("path")
    line = source.get("line")
    if not isinstance(path, str) or not path.startswith(("tests/", "backend/tests/")):
        return None
    if type(line) is not int or line < 1 or type(passed) is not bool:
        return None
    # Fast rejection means non-status assertions do not read a source file.
    if passed and (not isinstance(orig, str) or not _EXPRESSION.fullmatch(orig)):
        return None
    if not isinstance(native_explanation, str) or len(native_explanation) > 256:
        return None
    match = _NATIVE.fullmatch(native_explanation)
    if match is None:
        return None
    actual, expected, where_value, repr_status = map(int, match.groups()[:4])
    if actual != where_value or actual != repr_status or passed != (actual == expected):
        return None
    try:
        if match[5] != HTTPStatus(actual).phrase:
            return None
        file = (root / path).resolve()
        if file.relative_to(root.resolve()).as_posix() != path or file.suffix != ".py":
            return None
        with tokenize.open(file) as stream:
            lines = stream.read().splitlines()
        statement = lines[line - 1].strip()
        if not statement.startswith("assert "):
            return None
        expression = statement[len("assert ") :]
        match_expr = _EXPRESSION.fullmatch(expression)
        if match_expr is None or int(match_expr[1]) != expected or (passed and expression != orig):
            return None
        # Independent static shape check: single assertion, one direct status
        # attribute and one integer literal; no calls, message, or chains.
        (node,) = ast.parse(statement).body
        if not isinstance(node, ast.Assert) or node.msg is not None:
            return None
        test = node.test
        if (
            not isinstance(test, ast.Compare)
            or len(test.ops) != 1
            or not isinstance(test.ops[0], ast.Eq)
            or not isinstance(test.left, ast.Attribute)
            or test.left.attr != "status_code"
            or not isinstance(test.left.value, ast.Name)
            or len(test.comparators) != 1
            or not isinstance(test.comparators[0], ast.Constant)
            or type(test.comparators[0].value) is not int
            or test.comparators[0].value != expected
        ):
            return None
    except (ValueError, OSError, IndexError, SyntaxError, UnicodeError):
        return None
    return {
        "expected": expected,
        "actual": actual,
        "passed": passed,
        "comparison": "native_http_status_equality",
        "source": source,
    }
