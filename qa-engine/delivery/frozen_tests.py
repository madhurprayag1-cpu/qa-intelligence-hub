"""Frozen test source: tests are written and digested before any code is written.

The developer role may not change a frozen file or any protected file. This is a
deterministic check on file bytes and changed paths; it grants no authority.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Mapping

from delivery.analysis import classify_paths


# Test files: anything under tests/, or a frontend unit test next to its source.
_FRONTEND_TEST = re.compile(r"frontend/src/[A-Za-z0-9_./-]+\.(test|spec)\.(ts|tsx)")


def is_test_path(path: str) -> bool:
    if not isinstance(path, str) or ".." in path.split("/"):
        return False
    return path.startswith("tests/") or _FRONTEND_TEST.fullmatch(path) is not None


@dataclass(frozen=True)
class FrozenTests:
    analysis_digest: str
    files: tuple[tuple[str, str], ...]  # (path, sha256 of bytes), sorted
    digest: str


def _file_digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def freeze(analysis_digest: str, files: Mapping[str, bytes]) -> FrozenTests:
    """Bind test file bytes to one analysis. Only test files (see is_test_path) may be frozen."""
    if not analysis_digest or not files:
        raise ValueError("Need an analysis digest and at least one test file")
    entries = []
    for path, data in sorted(files.items()):
        if not is_test_path(path) or not isinstance(data, bytes) or not data:
            raise ValueError(f"Not a non-empty test file (tests/ or frontend *.test.ts[x]): {path!r}")
        entries.append((path, _file_digest(data)))
    raw = json.dumps({"analysis": analysis_digest, "files": entries}, sort_keys=True, separators=(",", ":"))
    return FrozenTests(analysis_digest, tuple(entries), hashlib.sha256(raw.encode()).hexdigest())


def verify_frozen(frozen: FrozenTests, files: Mapping[str, bytes]) -> tuple[str, ...]:
    """Return reasons the current bytes differ from the frozen set. Empty means intact."""
    problems = []
    for path, digest in frozen.files:
        data = files.get(path)
        if data is None:
            problems.append(f"frozen test missing: {path}")
        elif _file_digest(data) != digest:
            problems.append(f"frozen test changed: {path}")
    return tuple(problems)


def check_dev_diff(frozen: FrozenTests, changed_paths: list[str], approved_paths: tuple[str, ...]) -> tuple[str, ...]:
    """Reasons a developer diff must be rejected. Empty means it may proceed to review."""
    problems = []
    frozen_paths = {p for p, _ in frozen.files}
    approved = set(approved_paths)
    if not changed_paths:
        problems.append("empty diff")
    for path in changed_paths:
        if path in frozen_paths:
            problems.append(f"developer edited frozen test: {path}")
        elif path not in approved:
            problems.append(f"path outside approved scope: {path}")
        elif classify_paths([path]).tier >= 2:
            problems.append(f"protected path: {path}")
    return tuple(problems)
