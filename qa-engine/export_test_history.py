"""Export a bounded, redacted diagnostic history from an exact native main CI snapshot."""

from __future__ import annotations

import argparse
import base64
import gzip
import hashlib
import io
import json
import math
import re
from datetime import datetime
from pathlib import Path
from typing import Any

SHA = re.compile(r"[a-f0-9]{40}")
SHA256 = re.compile(r"[a-f0-9]{64}")
NATIVE = re.compile(r"[1-9][0-9]{0,19}")
FILENAME = re.compile(r"RUN-CI-[1-9][0-9]{0,19}-[A-F0-9]{8}(?:-A[1-9][0-9]{0,5})?\.json\.gz\.b64")
# Public source test identities only; never retain arbitrary reporter prose,
# embedded URLs, credentials, markup, terminal controls, or runtime values.
IDENTITY = re.compile(r"(?:pytest|vitest|playwright)::[A-Za-z0-9_./:\[\]{}() ,|+=?>#%&!~-]{1,768}")
TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,9})?(?:Z|[+-][0-9]{2}:[0-9]{2})?"
)
MAX_ENCODED = 50_000_000
MAX_RAW = 150_000_000
MAX_CASES = 30_000
MAX_ARCHIVE = 50


def require(condition: Any, message: str) -> None:
    if not condition:
        raise ValueError(message)


def safe_id(value: Any) -> bool:
    return (
        isinstance(value, str)
        and IDENTITY.fullmatch(value) is not None
        and not re.search(r"(?:[A-Za-z0-9]{48,}|eyJ[A-Za-z0-9_-]*\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)", value)
        and not any(
            marker in value.lower()
            for marker in ("https:", "http:", "bearer ", "password=", "token=", "secret=", "api_key=")
        )
    )


def stamp(value: Any) -> str | None:
    if not isinstance(value, str) or TIMESTAMP.fullmatch(value) is None:
        return None
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return value


def number(value: Any) -> float | int | None:
    return value if type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 86_400_000 else None


def read_sidecar(path: Path, manifest: dict | None = None) -> dict:
    require(path.is_file() and not path.is_symlink(), "Invalid snapshot file")
    require(path.stat().st_size <= MAX_ENCODED, "Oversized encoded snapshot")
    encoded = path.read_bytes()
    if manifest is not None:
        require(manifest.get("records_sha256") == hashlib.sha256(encoded).hexdigest(), "Encoded digest mismatch")
    compressed = base64.b64decode(encoded, validate=True)
    with gzip.GzipFile(fileobj=io.BytesIO(compressed)) as stream:
        raw = stream.read(MAX_RAW + 1)
    require(len(raw) <= MAX_RAW, "Oversized decompressed snapshot")
    if manifest is not None:
        require(manifest.get("records_decoded_sha256") == hashlib.sha256(raw).hexdigest(), "Decoded digest mismatch")
    payload = json.loads(raw)
    require(isinstance(payload, dict), "Invalid snapshot")
    return payload


def export(
    snapshot_dir: Path, output_dir: Path, *, revision: str, run_id: str, attempt: str, repository: str
) -> tuple[Path, int]:
    require(
        SHA.fullmatch(revision) and NATIVE.fullmatch(run_id) and NATIVE.fullmatch(attempt), "Invalid native identity"
    )
    require(re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository), "Invalid repository")
    expected_id = f"RUN-CI-{run_id}-{revision[:8].upper()}" + (f"-A{attempt}" if attempt != "1" else "")
    expected_name = expected_id + ".json.gz.b64"
    require(FILENAME.fullmatch(expected_name), "Invalid snapshot name")
    manifest_path = snapshot_dir / "latest_evidence.json"
    require(manifest_path.is_file() and not manifest_path.is_symlink(), "Invalid manifest file")
    require(manifest_path.stat().st_size <= 50_000, "Oversized snapshot manifest")
    manifest = json.loads(manifest_path.read_bytes())
    require(isinstance(manifest, dict), "Invalid manifest")
    require(manifest.get("records_file") == f".qa/evidence/{expected_name}", "Unexpected snapshot path")
    snapshot = read_sidecar(snapshot_dir / expected_name, manifest)
    source = manifest.get("source")
    require(isinstance(source, dict) and source == snapshot.get("source"), "Source mismatch")
    require(manifest.get("run_id") == snapshot.get("run_id") == expected_id, "Run mismatch")
    require(
        manifest.get("commit_sha") == snapshot.get("commit_sha") == source.get("tested_revision") == revision,
        "Revision mismatch",
    )
    require(
        type(source.get("workflow_run_id")) is int and source.get("workflow_run_id") == int(run_id),
        "Native run mismatch",
    )
    require(
        type(source.get("run_attempt", 1)) is int and source.get("run_attempt", 1) == int(attempt),
        "Native attempt mismatch",
    )
    base_url = f"https://github.com/{repository}/actions/runs/{run_id}"
    require(source.get("workflow_run_url") in {base_url, f"{base_url}/attempts/{attempt}"}, "Native URL mismatch")
    require(source.get("provider") == "GitHub Actions", "Unexpected source provider")
    require(
        str(source.get("evidence_method", "")).startswith(
            "Generated in CI from this run's Pytest and optional Vitest JUnit XML"
        ),
        "Legacy snapshot has no strict outcome policy",
    )
    records = snapshot.get("records")
    require(isinstance(records, list) and 0 < len(records) <= MAX_CASES, "Missing/oversized records")
    require(manifest.get("total_tests") == len(records) == snapshot.get("total_tests"), "Record count mismatch")
    require(
        stamp(snapshot.get("timestamp")) is not None and snapshot.get("timestamp") == manifest.get("timestamp"),
        "Timestamp mismatch",
    )

    for status, field in (("PASS", "passed_tests"), ("FAIL", "failed_tests"), ("SKIPPED", "skipped_tests")):
        count = sum(isinstance(row, dict) and row.get("status") == status for row in records)
        require(
            type(manifest.get(field)) is int and manifest[field] == snapshot.get(field) == count,
            "Outcome count mismatch",
        )
    cleaned = []
    seen = set()
    for row in records:
        require(isinstance(row, dict), "Malformed case")
        ident, stable = row.get("test_id"), row.get("stable_test_id")
        status = row.get("status")
        if not safe_id(ident) or (stable is not None and not safe_id(stable)):
            continue
        require(ident not in seen, "Duplicate case identity")
        seen.add(ident)
        require(status in {"PASS", "FAIL", "SKIPPED"}, "Unknown outcome")
        require(row.get("commit_sha") == revision, "Case revision mismatch")
        attempts = []
        raw_attempts = row.get("attempts")
        for a in raw_attempts if isinstance(raw_attempts, list) else []:
            if not isinstance(a, dict):
                continue
            retry, observed = a.get("retry"), a.get("status")
            if (
                type(retry) is int
                and 0 <= retry <= 100
                and observed in {"passed", "failed", "skipped", "timedOut", "interrupted", "pending"}
            ):
                attempts.append({"retry": retry, "status": observed, "duration_ms": number(a.get("duration_ms"))})
        runner = ident.split("::", 1)[0]
        expected_level = {
            "pytest": "pytest_execution_events",
            "playwright": "playwright_step_events",
            "vitest": "vitest_runner_events",
        }[runner]
        digest = row.get("evidence_events_sha256")
        evidence_gap = row.get("evidence_gap") is True or (
            status == "PASS"
            and (
                not isinstance(digest, str)
                or SHA256.fullmatch(digest) is None
                or row.get("evidence_level") != expected_level
                or any(a["status"] != "passed" for a in attempts)
            )
        )
        if status == "PASS" and evidence_gap:
            status = "FAIL"
        flaky = (
            status == "FAIL"
            and not evidence_gap
            and (
                "(flaky)" in str(row.get("actual", ""))
                or any(a["status"] == "failed" for a in attempts[:-1])
                and bool(attempts)
                and attempts[-1]["status"] == "passed"
            )
        )
        cleaned.append(
            {
                "test_id": ident,
                "stable_test_id": stable or ident,
                "status": status,
                "duration": number(row.get("duration")),
                "timestamp": stamp(row.get("timestamp")),
                "commit_sha": revision,
                "attempts": attempts,
                "flaky": flaky,
                "evidence_gap": evidence_gap,
                "failure_reason": (
                    "Required runner evidence unavailable; product failure not established"
                    if evidence_gap
                    else "Runner reported unstable result"
                    if flaky
                    else "Runner reported failure"
                )
                if status == "FAIL"
                else None,
            }
        )
    require(bool(cleaned), "No safe recorded cases")
    data = {
        "run_id": expected_id,
        "commit_sha": revision,
        "timestamp": snapshot["timestamp"],
        "source": {
            "provider": "GitHub Actions",
            "workflow_run_id": int(run_id),
            "run_attempt": int(attempt),
            "workflow_run_url": f"{base_url}/attempts/{attempt}",
            "tested_revision": revision,
        },
        "total_tests": len(cleaned),
        "passed_tests": sum(r["status"] == "PASS" for r in cleaned),
        "failed_tests": sum(r["status"] == "FAIL" for r in cleaned),
        "skipped_tests": sum(r["status"] == "SKIPPED" for r in cleaned),
        "evidence_gap_cases": sum(r["evidence_gap"] for r in cleaned),
        "records": cleaned,
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    target = output_dir / expected_name
    target.write_bytes(
        base64.b64encode(gzip.compress(json.dumps(data, sort_keys=True, separators=(",", ":")).encode(), mtime=0))
    )
    return target, len(records) - len(cleaned)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--attempt", required=True)
    parser.add_argument("--repository", required=True)
    args = parser.parse_args()
    try:
        path, omitted = export(
            args.snapshot_dir,
            args.output_dir,
            revision=args.revision,
            run_id=args.run_id,
            attempt=args.attempt,
            repository=args.repository,
        )
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(f"History unavailable: {type(exc).__name__}")
        return 1
    print(f"Exported {path.name}; unsafe/unavailable identities omitted: {omitted}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
