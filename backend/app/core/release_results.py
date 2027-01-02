"""Published test results for one exact release commit.

After CI passes on a main commit, the ``publish-release-results`` workflow
saves that run's test results as ``results/<sha>.json.gz.b64`` on the
data-only branch ``test-results-data``. The running API loads the file named
after its own serving commit and checks the commit inside it, so the Test
Explorer can say the results belong to the live version.

The file is untrusted input for the API: the host is fixed, redirects are
refused, size and time are bounded, and nothing is used unless the decoded
document passes :func:`validate_encoded` for the exact commit. Any failure
returns None and the caller falls back to the stored results.

This module uses only the standard library so the workflow can run it
(``python3 backend/app/core/release_results.py verify ...``) without
installing packages.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import json
import logging
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request
import zlib
from typing import Any, Dict, Optional, Tuple

logger = logging.getLogger("qahub.release_results")

RAW_HOST = "raw.githubusercontent.com"
DATA_BRANCH = "test-results-data"
DEFAULT_REPOSITORY = "madhurprayag1-cpu/qa-intelligence-hub"
MAX_ENCODED = 8_000_000
MAX_RAW = 120_000_000
MAX_CASES = 30_000
FETCH_TIMEOUT_SECONDS = 4
MISSING_RETRY_SECONDS = 60

SHA = re.compile(r"[a-f0-9]{40}")
REPOSITORY = re.compile(r"[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}")
# Obvious credential shapes. Published results must never carry one.
SECRET_PATTERNS = (
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
    re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}"),
)


class InvalidResults(ValueError):
    """The published file is not a valid result set for the requested commit."""


def file_name(sha: str) -> str:
    return f"{sha}.json.gz.b64"


def validate_encoded(encoded: bytes, sha: str, run_id: Optional[str] = None) -> Dict[str, Any]:
    """Decode and check one published file. Raises InvalidResults; never returns a partial document."""
    if not isinstance(sha, str) or not SHA.fullmatch(sha):
        raise InvalidResults("commit is not a 40-character lowercase SHA")
    if len(encoded) > MAX_ENCODED:
        raise InvalidResults("file is too large")
    try:
        compressed = base64.b64decode(b"".join(encoded.split()), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise InvalidResults("file is not base64") from exc
    inflater = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        raw = inflater.decompress(compressed, MAX_RAW + 1)
    except zlib.error as exc:
        raise InvalidResults("file is not gzip") from exc
    if len(raw) > MAX_RAW or inflater.unconsumed_tail:
        raise InvalidResults("decoded file is too large")
    text = raw.decode("utf-8", errors="strict") if raw else ""
    for pattern in SECRET_PATTERNS:
        if pattern.search(text):
            raise InvalidResults("file contains a credential-like value")
    try:
        doc = json.loads(text)
    except ValueError as exc:
        raise InvalidResults("file is not JSON") from exc
    if not isinstance(doc, dict):
        raise InvalidResults("document is not an object")
    if doc.get("commit_sha") != sha:
        raise InvalidResults("commit inside the file does not match the requested commit")
    source = doc.get("source")
    if not isinstance(source, dict) or source.get("tested_revision") != sha:
        raise InvalidResults("tested revision inside the file does not match the requested commit")
    if run_id is not None and str(source.get("workflow_run_id")) != str(run_id):
        raise InvalidResults("CI run inside the file does not match the expected run")
    if not isinstance(doc.get("run_id"), str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", doc["run_id"]):
        raise InvalidResults("run id is missing or malformed")
    records = doc.get("records")
    if not isinstance(records, list) or not records or len(records) > MAX_CASES:
        raise InvalidResults("records are missing or out of bounds")
    for record in records:
        if not isinstance(record, dict) or record.get("commit_sha", sha) != sha:
            raise InvalidResults("a record belongs to another commit")
    if doc.get("total_tests") != len(records):
        raise InvalidResults("total_tests does not match the records")
    for key in ("passed_tests", "failed_tests", "skipped_tests"):
        if not isinstance(doc.get(key), int) or isinstance(doc.get(key), bool) or doc[key] < 0:
            raise InvalidResults(f"{key} is not a count")
    if doc["passed_tests"] + doc["failed_tests"] + doc["skipped_tests"] > doc["total_tests"]:
        raise InvalidResults("counts exceed total_tests")
    return doc


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:  # noqa: D401
        return None


def _repository() -> str:
    configured = (os.getenv("RESULTS_REPOSITORY") or DEFAULT_REPOSITORY).strip()
    return configured if REPOSITORY.fullmatch(configured) else DEFAULT_REPOSITORY


def results_url(sha: str) -> str:
    return f"https://{RAW_HOST}/{_repository()}/{DATA_BRANCH}/results/{file_name(sha)}"


def _download(url: str) -> bytes:
    if not url.startswith(f"https://{RAW_HOST}/"):
        raise InvalidResults("unexpected host")
    opener = urllib.request.build_opener(_NoRedirect)
    request = urllib.request.Request(url, headers={"User-Agent": "qa-hub-results-loader"})
    with opener.open(request, timeout=FETCH_TIMEOUT_SECONDS) as response:
        if response.status != 200:
            raise InvalidResults(f"unexpected status {response.status}")
        data = response.read(MAX_ENCODED + 1)
    if len(data) > MAX_ENCODED:
        raise InvalidResults("file is too large")
    return data


_CACHE: Dict[str, Tuple[float, Optional[Dict[str, Any]]]] = {}
_CACHE_LOCK = threading.Lock()
_CACHE_LIMIT = 2


def clear_cache() -> None:
    with _CACHE_LOCK:
        _CACHE.clear()


def fetch_published_run(sha: Optional[str]) -> Optional[Dict[str, Any]]:
    """The validated results published for ``sha``, or None (missing, invalid, offline or disabled).

    A valid file never changes for a commit, so it is kept for the life of the
    process; a missing or invalid one is retried after a minute.
    """
    if os.getenv("PUBLISHED_RESULTS_DISABLED") == "1":
        return None
    if not isinstance(sha, str) or not SHA.fullmatch(sha):
        return None
    now = time.monotonic()
    with _CACHE_LOCK:
        hit = _CACHE.get(sha)
        if hit and (hit[1] is not None or hit[0] > now):
            return hit[1]
    doc: Optional[Dict[str, Any]] = None
    try:
        doc = validate_encoded(_download(results_url(sha)), sha)
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            logger.warning("Published results for %s unavailable: HTTP %s", sha[:7], exc.code)
    except (InvalidResults, urllib.error.URLError, OSError, ValueError) as exc:
        logger.warning("Published results for %s not used: %s", sha[:7], type(exc).__name__)
    with _CACHE_LOCK:
        if len(_CACHE) >= _CACHE_LIMIT and sha not in _CACHE:
            _CACHE.pop(next(iter(_CACHE)))
        _CACHE[sha] = (now + MISSING_RETRY_SECONDS, doc)
    return doc


def _main(argv: list) -> int:
    parser = argparse.ArgumentParser(description="Check a published results file for one commit.")
    sub = parser.add_subparsers(dest="command", required=True)
    verify = sub.add_parser("verify")
    verify.add_argument("--file", required=True)
    verify.add_argument("--sha", required=True)
    verify.add_argument("--run-id")
    verify.add_argument(
        "--require-no-failures", action="store_true", help="also reject a file that records a failed test"
    )
    args = parser.parse_args(argv)
    try:
        with open(args.file, "rb") as handle:
            doc = validate_encoded(handle.read(MAX_ENCODED + 1), args.sha, args.run_id)
    except (InvalidResults, OSError) as exc:
        print(f"REJECTED: {exc}", file=sys.stderr)
        return 1
    if args.require_no_failures and doc["failed_tests"] != 0:
        print(f"REJECTED: the file records {doc['failed_tests']} failed test(s)", file=sys.stderr)
        return 1
    print(
        json.dumps(
            {
                "sha": args.sha,
                "run_id": doc["run_id"],
                "total": doc["total_tests"],
                "passed": doc["passed_tests"],
                "failed": doc["failed_tests"],
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))
