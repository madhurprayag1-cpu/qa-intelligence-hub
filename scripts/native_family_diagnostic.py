"""Review-only family evidence diagnostic; never a release gate or attestation.

Run from independently reviewed checkout using authenticated read-only GitHub API.
Native artifact identity proves bytes came from the selected workflow, not that
candidate-controlled test processes honestly produced observations.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import sys
import subprocess
import zipfile
from pathlib import Path
import tempfile
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_semantic_release as release
from db_constraint_reference import CASES, PROPERTY, SOURCE, INSTRUMENTATION_BLOB, validate_case_properties
from gate_family_reference import CAPTURE_SOURCE_BLOB, SOURCE as GATE_SOURCE, evaluate_raw_family

SHA = re.compile(r"[a-f0-9]{40}")
AUTHZ_SOURCE_PATHS = (
    "tests/security/test_authz_matrix.py",
    "tests/security/authz_matrix_evidence.py",
    "tests/security/authz_matrix_policy.py",
)
AUTHZ_SOURCE_BLOB_IDS = (
    "a6543a58412f37af7180c6459bbf40e660456522",
    "ede6b75640a9e73548eae4ff50f434e2a431ffbc",
    "78e6309e5e61dc78e621e370d5c148b7398c2d16",
)
AUTHZ_SOURCE = dict(zip(AUTHZ_SOURCE_PATHS, AUTHZ_SOURCE_BLOB_IDS, strict=True))
GATE_SOURCE_FILES = {
    GATE_SOURCE: CAPTURE_SOURCE_BLOB,
    "tests/unit/gate_threshold_observation.py": "b5fea56bd05979074f0987257751bd2d7d58805c",
}
DB_SOURCE_FILES = {
    SOURCE: INSTRUMENTATION_BLOB,
    "tests/database/seat_boundary_evidence.py": "8025350ef5140dc81854958fff79110f1ea8a46d",
}


def source_blob(sha, path):
    release.require(type(sha) is str and SHA.fullmatch(sha), "Invalid exact revision")
    item = release.gh_json(f"repos/{release.REPO}/contents/{path}?ref={sha}")
    release.require(
        isinstance(item, dict)
        and item.get("type") == "file"
        and item.get("path") == path
        and item.get("encoding") == "base64"
        and type(item.get("content")) is str
        and type(item.get("size")) is int
        and 0 < item["size"] <= 1_000_000,
        "Missing exact native source blob",
    )
    raw = base64.b64decode("".join(item["content"].splitlines()), validate=True)
    blob = hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()
    release.require(len(raw) == item["size"] and blob == item.get("sha"), "Native source blob digest mismatch")
    return blob


def exact_ci_attempt(sha):
    repo = f"repos/{release.REPO}"
    runs = []
    for page in range(1, 21):
        body = release.gh_json(f"{repo}/commits/{sha}/check-runs?filter=all&per_page=100&page={page}")
        batch = body.get("check_runs")
        release.require(isinstance(batch, list), "Native check runs missing")
        runs.extend(batch)
        if len(batch) < 100:
            break
    else:
        raise release.Blocked("Check-run listing too large")
    checks = release.candidate_manifest(
        runs, sha, release.REPO, lambda run_id: release.gh_json(f"{repo}/actions/runs/{run_id}")
    )
    release.require(
        checks["verdict"] == "GO" and not checks["blockers"] and set(checks["checks"]) == set(release.REQUIRED_CHECKS),
        "Native mandatory check gate did not pass",
    )
    return release.native_attempt(checks, sha, ("checkpoint", "backend", "frontend", "e2e"), "ci.yml")


def require_source_set(sha, pinned):
    try:
        return all(source_blob(sha, path) == blob for path, blob in pinned.items())
    except (release.Blocked, ValueError, TypeError, KeyError, OSError):
        return False


def db_family(xml):
    """Only exact PG JUnit tuples with original successful native case identities."""
    if b"<!DOCTYPE" in xml.upper() or b"<!ENTITY" in xml.upper():
        return {"status": "blocked", "required": len(CASES), "conformant": 0}
    by_node = {}
    unexpected = False
    try:
        root = ET.fromstring(xml)
        for case in root.iter("testcase"):
            props = [(prop.get("name"), prop.get("value")) for prop in case.findall("./properties/property")]
            carries = any(key == PROPERTY for key, _ in props)
            candidate = SOURCE + "::" + (case.get("name") or "")
            expected = case.get("classname") == "tests.database.test_check_constraints" and candidate in CASES
            if not expected:
                unexpected |= carries
                continue
            if candidate in by_node:
                unexpected = True
                continue
            by_node[candidate] = no_failure = not any(
                case.find(tag) is not None for tag in ("failure", "error", "skipped")
            )
            by_node[candidate] = no_failure and validate_case_properties(candidate, props)
    except (ET.ParseError, ValueError, TypeError, KeyError, OverflowError):
        return {"status": "blocked", "required": len(CASES), "conformant": 0}
    conformant = sum(by_node.values())
    return {
        "status": "conformant_review_only" if conformant == len(CASES) and not unexpected else "blocked",
        "required": len(CASES),
        "conformant": conformant,
    }


def diagnostic(sha):
    release.require(type(sha) is str and SHA.fullmatch(sha), "Invalid exact revision")
    run_id, attempt = exact_ci_attempt(sha)
    raw = release.artifact(run_id, sha, "ci-evidence-backend")
    report = release.archive_file(raw, "pytest-report.xml")
    events = release.archive_file(raw, "pytest-case-evidence.jsonl")
    observed = release.document(release.archive_file(raw, "case-evidence-manifest.json"))
    expected = release.make_manifest(
        report,
        runner="pytest",
        revision=sha,
        run_id=str(run_id),
        run_attempt=str(attempt),
        job="backend",
        events=events,
    )
    release.require(
        json.dumps(observed, sort_keys=True, separators=(",", ":"), allow_nan=False)
        == json.dumps(expected, sort_keys=True, separators=(",", ":"), allow_nan=False),
        "Native manifest does not bind exact report/events/attempt",
    )
    families = {
        "authz": {"status": "unavailable", "reason": "No independently approved exact revision descriptor"},
        "threshold": {"status": "unavailable", "reason": "Unreviewed or unavailable capture source"},
        "db_seats": {"status": "unavailable", "reason": "Unreviewed or unavailable capture source"},
    }
    # Source matches do not prove producer honesty. Only a diagnostic.
    if require_source_set(sha, AUTHZ_SOURCE):
        families["authz"]["source_matches"] = True
    if require_source_set(sha, GATE_SOURCE_FILES):
        with tempfile.TemporaryDirectory(prefix="gate-family-review-") as directory:
            junit = Path(directory) / "report.xml"
            stream = Path(directory) / "events.jsonl"
            junit.write_bytes(report)
            stream.write_bytes(events)
            result = evaluate_raw_family(junit, stream)
        families["threshold"] = {
            "status": "conformant_review_only" if result["complete"] else "blocked",
            "conformant": len(result["conformant"]),
            "blocked": len(result["blocked"]),
        }
    if require_source_set(sha, DB_SOURCE_FILES):
        families["db_seats"] = db_family(report)
    return {
        "review_only": True,
        "release_authorized": False,
        "producer_attested": False,
        "revision": sha,
        "backend": {
            "run_id": run_id,
            "attempt": attempt,
            "archive_sha256": release.digest(raw),
            "report_sha256": release.digest(report),
            "events_sha256": release.digest(events),
        },
        "families": families,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sha", required=True)
    args = parser.parse_args()
    try:
        result = diagnostic(args.sha)
    except (
        release.Blocked,
        ValueError,
        TypeError,
        KeyError,
        OSError,
        AttributeError,
        OverflowError,
        zipfile.BadZipFile,
        ET.ParseError,
        subprocess.SubprocessError,
        RecursionError,
    ):
        print("Native family review diagnostic BLOCKED")
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
