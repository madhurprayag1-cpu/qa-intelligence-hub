"""Opt-in proof for native, single-line pytest synthetic scalar equality.

Only annotated assertions with an exact built-in scalar local on the left and
a same-type scalar literal on the right are supported. No source evaluation,
attribute lookup, operand callbacks or arbitrary value serialization.
"""

from __future__ import annotations

import ast
import io
import math
import re
import tokenize
from functools import lru_cache
from pathlib import Path


_MARKER = "# qa-evidence: synthetic scalar"
_NATIVE = re.compile(r"(?:True|False|[0-9]+(?:\.[0-9]+)?) == (?:True|False|[0-9]+(?:\.[0-9]+)?)")


def _scalar(value) -> bool:
    return type(value) is bool or (type(value) in (int, float) and abs(value) <= 1_000_000 and math.isfinite(value))


def marked_assertion(root: Path, source: dict | None, *, orig: str | None = None) -> bool:
    """Recognize explicit comment opt-in without serializing source or operands."""
    if orig is not None:
        # Native passing assertions supply the original expression, including
        # its comment. Avoid reading source for all ordinary assertions.
        if not isinstance(orig, str) or _MARKER not in orig:
            return False
        try:
            return any(
                token.type == tokenize.COMMENT and token.string.strip() == _MARKER
                for token in tokenize.generate_tokens(io.StringIO(orig).readline)
            )
        except (SyntaxError, tokenize.TokenError):
            return False
    if not isinstance(source, dict):
        return False
    path, line = source.get("path"), source.get("line")
    if not isinstance(path, str) or not path.startswith(("tests/", "backend/tests/")) or type(line) is not int:
        return False
    try:
        file = (root / path).resolve()
        if file.relative_to(root.resolve()).as_posix() != path or file.suffix != ".py":
            return False
        stat = file.stat()
        return line in _marked_lines(file, stat.st_mtime_ns, stat.st_size)
    except (OSError, SyntaxError, ValueError, UnicodeError, tokenize.TokenError):
        return False


@lru_cache(maxsize=1024)
def _marked_lines(file: Path, mtime_ns: int, size: int) -> frozenset[int]:
    # Cache only annotated assertion line numbers, never source text or data.
    with tokenize.open(file) as stream:
        contents = stream.read()
    if _MARKER not in contents:
        return frozenset()
    marked = {
        token.start[0]
        for token in tokenize.generate_tokens(io.StringIO(contents).readline)
        if token.type == tokenize.COMMENT and token.string.strip() == _MARKER
    }
    return frozenset(
        line
        for node in ast.walk(ast.parse(contents))
        if isinstance(node, ast.Assert)
        and node.end_lineno is not None
        and any(node.lineno <= annotation <= node.end_lineno for annotation in marked)
        for line in range(node.lineno, node.end_lineno + 1)
    )


def scalar_comparison(
    root: Path,
    source: dict | None,
    expected_file: str | None,
    *,
    frame_locals: dict,
    native_explanation: str,
    passed: bool,
    orig: str | None = None,
) -> dict | None:
    """Correlate native explanation with a marked source site and actual frame.

    The annotation is an explicit declaration that both operands are synthetic
    and safe to publish. It is not independent approval of an expected value.
    """
    if not isinstance(source, dict) or source.get("path") != expected_file:
        return None
    path, line = source.get("path"), source.get("line")
    if (
        not isinstance(path, str)
        or not path.startswith(("tests/", "backend/tests/"))
        or type(line) is not int
        or line < 1
        or type(passed) is not bool
        or not isinstance(native_explanation, str)
        or len(native_explanation) > 128
        or not _NATIVE.fullmatch(native_explanation)
        or (passed and (not isinstance(orig, str) or not orig.endswith(_MARKER)))
    ):
        return None
    try:
        file = (root / path).resolve()
        if file.relative_to(root.resolve()).as_posix() != path or file.suffix != ".py":
            return None
        with tokenize.open(file) as stream:
            statement = stream.read().splitlines()[line - 1].strip()
        if not statement.startswith("assert ") or not statement.endswith(_MARKER):
            return None
        marked = statement[len("assert ") :]
        if passed and orig != marked:
            return None
        (node,) = ast.parse(statement).body
        if not isinstance(node, ast.Assert) or node.msg is not None:
            return None
        test = node.test
        if (
            not isinstance(test, ast.Compare)
            or len(test.ops) != 1
            or not isinstance(test.ops[0], ast.Eq)
            or not isinstance(test.left, ast.Name)
            or len(test.comparators) != 1
            or not isinstance(test.comparators[0], ast.Constant)
        ):
            return None
        # Reading the already evaluated operand from the matching native frame
        # does not execute the test expression a second time. A changing frame
        # (for example during exception unwinding) fails the native repr check.
        actual = frame_locals.get(test.left.id)
        expected = test.comparators[0].value
        if (
            not _scalar(actual)
            or not _scalar(expected)
            or type(actual) is not type(expected)
            or native_explanation != f"{actual!r} == {expected!r}"
            or passed != (actual == expected)
        ):
            return None
    except (ValueError, OSError, IndexError, SyntaxError, UnicodeError):
        return None
    return {"actual": actual, "expected": expected, "passed": passed, "source": source}
