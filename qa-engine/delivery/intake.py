"""Trusted issue-form intake. Issue text is data, not executable instructions."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any, Iterable

_SHA = re.compile(r"[a-f0-9]{40}")
_REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
_HEADINGS = ("Problem statement", "Proposed behavior", "Testable acceptance criteria", "Risks and dependencies")
# The first pilot is deliberately UI/test only. The caller may narrow these paths, never widen them.
_ALLOWED_ROOTS = (("frontend", "src"), ("tests", "ui"), ("tests", "unit"))
_PROTECTED_TERMS = (
    "auth",
    "payment",
    "secret",
    "credential",
    "security",
    "release",
    "gate",
    "migration",
    "deploy",
    "governance",
    "policy",
    "delivery",
    "config",
)
_SUFFIXES = {".py", ".ts", ".tsx", ".css", ".js", ".jsx"}


def valid_sha(value: str) -> bool:
    return isinstance(value, str) and bool(_SHA.fullmatch(value))


def valid_repo(value: str) -> bool:
    return (
        isinstance(value, str)
        and bool(_REPO.fullmatch(value))
        and all(part not in (".", "..") for part in value.split("/"))
    )


def approved_path(value: str) -> str:
    if not isinstance(value, str) or len(value) > 240 or not re.fullmatch(r"[A-Za-z0-9_./-]+", value):
        raise ValueError("Invalid repository path")
    path = PurePosixPath(value)
    if (
        path.is_absolute()
        or value != path.as_posix()
        or any(p in (".", "..") or p.startswith(".") for p in value.split("/"))
    ):
        raise ValueError("Noncanonical repository path")
    if not any(path.parts[: len(root)] == root and len(path.parts) > len(root) for root in _ALLOWED_ROOTS):
        raise ValueError("Path outside initial pilot scope")
    lowered = value.lower()
    if path.suffix.lower() not in _SUFFIXES or any(term in lowered for term in _PROTECTED_TERMS):
        raise ValueError("Protected or unsupported path")
    return value


def normalize_paths(values: Iterable[str]) -> tuple[str, ...]:
    paths = tuple(approved_path(p) for p in values)
    if not paths or len(paths) > 32 or len(set(paths)) != len(paths):
        raise ValueError("Expected 1–32 unique explicitly approved paths")
    return paths


def _sections(body: str) -> dict[str, str]:
    if not isinstance(body, str) or len(body) > 16_000:
        raise ValueError("Invalid issue body")
    parts = re.split(r"(?m)^### ([^\n]+)\s*$", body)
    if parts[0].strip() or len(parts) % 2 != 1:
        raise ValueError("Expected the repository's feature request form")
    fields = {}
    for key, value in zip(parts[1::2], parts[2::2]):
        key, value = key.strip(), value.strip()
        if key not in _HEADINGS or key in fields:
            raise ValueError("Unknown or duplicate issue form field")
        fields[key] = value
    for key in _HEADINGS[:3]:
        if not fields.get(key) or fields[key] == "_No response_":
            raise ValueError("Missing required issue form field")
    return fields


@dataclass(frozen=True)
class Requirement:
    repository: str
    issue_number: int
    base_sha: str
    approved_paths: tuple[str, ...]
    problem: str
    proposed_behavior: str
    acceptance_criteria: tuple[str, ...]
    risks: str
    digest: str


def parse_issue(
    payload: dict[str, Any], *, repository: str, trusted_owner: str, base_sha: str, approved_paths: Iterable[str]
) -> Requirement:
    """Validate an authenticated event envelope supplied by a trusted workflow.

    This function does NOT authenticate a JSON file or authorize a write on its
    own. The workflow must authenticate the initiating actor and load issue data
    through GitHub, not allow the requester to supply arbitrary event JSON.
    """
    if not valid_sha(base_sha) or not valid_repo(repository) or not trusted_owner:
        raise ValueError("Invalid trusted configuration")
    try:
        issue = payload["issue"]
        number = issue["number"]
        authenticated = (
            payload["repository"]["full_name"] == repository
            and payload["sender"]["login"].casefold() == trusted_owner.casefold()
            and issue["user"]["login"].casefold() == trusted_owner.casefold()
            and issue["state"] == "open"
        )
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError("Missing trusted issue metadata") from exc
    if not authenticated or type(number) is not int or number < 1:
        raise ValueError("Issue or actor outside authorized source")
    paths = normalize_paths(approved_paths)
    fields = _sections(issue.get("body"))
    criteria = tuple(
        line[2:].strip() for line in fields[_HEADINGS[2]].splitlines() if line.startswith("- ") and line[2:].strip()
    )
    if not criteria or len(criteria) > 20 or len(set(criteria)) != len(criteria):
        raise ValueError("Expected 1–20 unique bullet acceptance criteria")
    canonical = json.dumps(
        {
            "repository": repository,
            "issue_number": number,
            "base_sha": base_sha,
            "approved_paths": list(paths),
            "fields": fields,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    digest = hashlib.sha256(canonical.encode()).hexdigest()
    return Requirement(
        repository,
        number,
        base_sha,
        paths,
        fields[_HEADINGS[0]],
        fields[_HEADINGS[1]],
        criteria,
        fields.get(_HEADINGS[3], ""),
        digest,
    )
