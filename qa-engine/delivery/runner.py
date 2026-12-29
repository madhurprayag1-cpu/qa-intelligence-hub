"""Validate isolated candidate paths and actual runner-produced JUnit evidence.

There is intentionally no arbitrary command execution. A separately authorized
sandbox/CI runner must produce the report, and its trusted revision and run ID.
"""

from __future__ import annotations

import hashlib
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from delivery.intake import approved_path, normalize_paths, valid_sha


def checked_path(root: Path, relative: str) -> Path:
    relative = approved_path(relative)
    if root.is_symlink() or not root.is_dir():
        raise ValueError("Invalid worktree root")
    base = root.resolve(strict=True)
    current = base
    for component in relative.split("/"):
        current = current / component
        if current.is_symlink():
            raise ValueError("Symlink path forbidden")
    if not current.resolve().is_relative_to(base):
        raise ValueError("Path escaped worktree")
    return current


def validate_changes(changed: Iterable[str], approved: Iterable[str]) -> tuple[str, ...]:
    allow = set(normalize_paths(approved))
    changes = tuple(approved_path(path) for path in changed)
    if not changes or len(set(changes)) != len(changes) or set(changes) - allow:
        raise ValueError("Candidate contains no changes, duplicate paths, or unapproved changes")
    return changes


@dataclass(frozen=True)
class TestEvidence:
    revision: str
    run_id: str
    report_digest: str
    total: int
    failed: int
    skipped: int
    errors: int
    exit_code: int
    case_ids: tuple[tuple[str, str], ...] = ()

    @property
    def passed(self) -> bool:
        return self.exit_code == 0 and self.total > 0 and self.failed == self.skipped == self.errors == 0


def evaluate_junit(raw: bytes, *, revision: str, run_id: str, exit_code: int) -> TestEvidence:
    if not valid_sha(revision) or not isinstance(run_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", run_id):
        raise ValueError("Missing valid revision or run ID")
    if type(exit_code) is not int or not isinstance(raw, bytes) or len(raw) > 20_000_000:
        raise ValueError("Invalid runner report")
    try:
        decoded = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("JUnit must be UTF-8") from exc
    if "\x00" in decoded or re.search(r"<!\s*(?:doctype|entity)\b", decoded, flags=re.I):
        raise ValueError("XML declarations/entities forbidden")
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise ValueError("Malformed JUnit") from exc
    if root.tag not in ("testsuite", "testsuites"):
        raise ValueError("Unexpected JUnit root")
    cases = list(root.iter("testcase"))
    keys = [(case.attrib.get("classname", ""), case.attrib.get("name", "")) for case in cases]
    if any(not name for _, name in keys) or len(set(keys)) != len(keys):
        raise ValueError("Missing or duplicated test identity")
    failed = sum(case.find("failure") is not None for case in cases)
    skipped = sum(case.find("skipped") is not None for case in cases)
    errors = sum(case.find("error") is not None for case in cases)
    # A mismatched summary cannot override actual testcase records.
    for node in root.iter():
        if node.tag not in ("testsuites", "testsuite"):
            continue
        local = list(node.iter("testcase"))
        counts = {
            "tests": len(local),
            "failures": sum(c.find("failure") is not None for c in local),
            "skipped": sum(c.find("skipped") is not None for c in local),
            "errors": sum(c.find("error") is not None for c in local),
        }
        for field, observed in counts.items():
            if field in node.attrib and node.attrib[field] != str(observed):
                raise ValueError("JUnit summary contradicts case records")
    return TestEvidence(
        revision, run_id, hashlib.sha256(raw).hexdigest(), len(cases), failed, skipped, errors, exit_code, tuple(keys)
    )


@dataclass(frozen=True)
class FileChange:
    path: str
    content: str


@dataclass(frozen=True)
class PatchProposal:
    files: tuple[FileChange, ...]


def validate_proposal(proposal: PatchProposal, approved: Iterable[str], *, max_bytes: int) -> tuple[str, ...]:
    """Full-file replacement only; no deletes or mode changes, bounded by exact paths."""
    if not isinstance(proposal, PatchProposal) or not 1 <= max_bytes <= 128_000:
        raise ValueError("Invalid patch proposal or budget")
    if not proposal.files or len(proposal.files) > 8 or any(not isinstance(f, FileChange) for f in proposal.files):
        raise ValueError("Invalid number of file changes")
    paths = validate_changes((f.path for f in proposal.files), approved)
    size = 0
    for item in proposal.files:
        if not isinstance(item.content, str) or "\x00" in item.content:
            raise ValueError("Expected bounded UTF-8 text changes")
        size += len(item.content.encode("utf-8"))
    if size > max_bytes:
        raise ValueError("Patch size exceeds budget")
    return paths


@dataclass(frozen=True)
class SandboxTestResult:
    revision: str
    run_id: str
    junit: bytes
    exit_code: int


@dataclass(frozen=True)
class CandidateResult:
    revision: str
    changed_paths: tuple[str, ...]
    test_result: SandboxTestResult


def run_focused_pytest(
    worktree: Path, test_paths: Iterable[str], *, sandbox, expected_revision: str, timeout_seconds: int
) -> TestEvidence:
    """Build the fixed subprocess command for an independently provided sandbox.

    The adapter must enforce an isolated disposable workspace, no production
    credentials/network access, and a hard subprocess timeout. There is no
    unsandboxed fallback, arbitrary shell command, or inherited environment.
    It returns real JUnit bytes collected by the trusted execution boundary.
    """
    if not valid_sha(expected_revision) or type(timeout_seconds) is not int or not 1 <= timeout_seconds <= 300:
        raise ValueError("Invalid candidate revision or timeout")
    paths = normalize_paths(test_paths)
    if any(not path.startswith("tests/unit/test_") or not path.endswith(".py") for path in paths):
        raise ValueError("Initial focused runner accepts explicit unit test files only")
    argv = ("python", "-m", "pytest", "-q", "-p", "no:cacheprovider", "--junitxml=.delivery-test.xml", *paths)
    result = sandbox(
        argv,
        cwd=worktree,
        env={"PYTHONDONTWRITEBYTECODE": "1", "PYTHONNOUSERSITE": "1"},
        timeout_seconds=timeout_seconds,
    )
    if not isinstance(result, SandboxTestResult) or result.revision != expected_revision:
        raise ValueError("Sandbox did not return exact candidate evidence")
    return evaluate_junit(result.junit, revision=result.revision, run_id=result.run_id, exit_code=result.exit_code)
