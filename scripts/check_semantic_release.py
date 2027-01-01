"""Fail-closed semantic proof gate. Execute only from reviewed main ancestry.

Read native GitHub metadata and immutable artifact ZIPs. Treat every artifact as
untrusted data; never extract or execute its contents. Runner PASS alone is not
semantic proof. Missing required source evidence blocks production migration and
promotion, even when all native checks have passed.
"""

from __future__ import annotations

import argparse
import base64
from collections import Counter
import gzip
import hashlib
import io
import json
import math
import re
import subprocess
import sys
from pathlib import Path
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_sha_green import REQUIRED_CHECKS, candidate_manifest, validate_inputs

REPO = "madhurprayag1-cpu/qa-intelligence-hub"
MAX_BYTES = 200_000_000
HEX = re.compile(r"[a-f0-9]{64}")
RUNNERS = {
    "GitHubActions-Pytest": (
        "backend_junit_cases",
        "ci-evidence-backend",
        "pytest-report.xml",
        "pytest-case-evidence.jsonl",
        "pytest",
        "backend",
    ),
    "GitHubActions-Vitest": (
        "vitest_junit_cases",
        "ci-evidence-vitest",
        "vitest-report.xml",
        "vitest-case-evidence.json",
        "vitest",
        "frontend",
    ),
    "GitHubActions-Playwright": (
        "playwright_cases",
        "ci-evidence-e2e",
        "playwright-report.json",
        "playwright-step-evidence.json",
        "playwright",
        "e2e",
    ),
}
MATRIX = ("firefox", "webkit", "mobile-chrome", "mobile-safari")


class Blocked(ValueError):
    """Evidence is unavailable, inconsistent or insufficient."""


def require(condition, reason):
    if not condition:
        raise Blocked(reason)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def unique_pairs(pairs):
    out = {}
    for key, value in pairs:
        require(key not in out, "Duplicate JSON field")
        out[key] = value
    return out


def document(raw):
    return json.loads(raw, object_pairs_hook=unique_pairs)


def number(value):
    return type(value) is int and value > 0


def digest_present(value):
    return isinstance(value, str) and HEX.fullmatch(value) is not None


def gh_raw(endpoint):
    result = subprocess.run(
        ["gh", "api", "--hostname", "github.com", "--method", "GET", endpoint],
        capture_output=True,
        check=False,
        timeout=90,
    )
    require(result.returncode == 0, "GitHub artifact or metadata unavailable")
    require(len(result.stdout) <= MAX_BYTES, "Oversized GitHub response")
    return result.stdout


def gh_json(endpoint):
    return document(gh_raw(endpoint))


def archive_file(raw, filename):
    """Read exactly one named member (root or test-results/); never extract."""
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        matches = [entry for entry in archive.infolist() if entry.filename in (filename, f"test-results/{filename}")]
        require(len(matches) == 1, f"Missing or ambiguous artifact member: {filename}")
        require(matches[0].file_size <= MAX_BYTES, "Oversized artifact member")
        return archive.read(matches[0])


def artifact(run_id, sha, name):
    require(number(run_id), "Invalid artifact run ID")
    listing = gh_json(f"repos/{REPO}/actions/runs/{run_id}/artifacts?per_page=100")
    entries = listing.get("artifacts")
    require(
        isinstance(entries, list)
        and type(listing.get("total_count")) is int
        and listing["total_count"] == len(entries),
        "Incomplete artifact listing",
    )
    matches = [item for item in entries if item.get("name") == name]
    require(len(matches) == 1, f"Missing or ambiguous native artifact: {name}")
    item = matches[0]
    identity = item.get("workflow_run") or {}
    require(
        item.get("expired") is False
        and number(item.get("id"))
        and identity.get("id") == run_id
        and identity.get("head_sha") == sha,
        f"Expired or wrong-revision artifact: {name}",
    )
    expected = item.get("digest")
    require(
        isinstance(expected, str) and expected.startswith("sha256:") and digest_present(expected[7:]),
        f"No authoritative archive digest: {name}",
    )
    require(number(item.get("size_in_bytes")) and item["size_in_bytes"] <= MAX_BYTES, f"Invalid artifact size: {name}")
    raw = gh_raw(f"repos/{REPO}/actions/artifacts/{item['id']}/zip")
    require(digest(raw) == expected[7:], f"Native archive digest mismatch: {name}")
    return raw


def native_attempt(manifest, sha, names, workflow):
    checks = [manifest["checks"][name] for name in names]
    ids = {check["workflow_run_id"] for check in checks}
    require(len(ids) == 1, "Required jobs did not run together")
    run_id = next(iter(ids))
    metadata = gh_json(f"repos/{REPO}/actions/runs/{run_id}")
    attempt = metadata.get("run_attempt")
    require(
        number(run_id)
        and number(attempt)
        and metadata.get("id") == run_id
        and metadata.get("path") == f".github/workflows/{workflow}"
        and metadata.get("head_sha") == sha
        and metadata.get("head_branch") == "main"
        and metadata.get("event") == "push"
        and (metadata.get("head_repository") or {}).get("full_name") == REPO
        and metadata.get("status") == "completed"
        and metadata.get("conclusion") == "success"
        and (metadata.get("repository") or {}).get("full_name") == REPO,
        "Exact successful current workflow attempt unavailable",
    )
    for name, check in zip(names, checks):
        job = gh_json(f"repos/{REPO}/actions/jobs/{check['check_run_id']}")
        require(
            job.get("id") == check["check_run_id"]
            and job.get("run_id") == run_id
            and job.get("run_attempt") == attempt
            and job.get("head_sha") == sha
            and job.get("name") == name
            and job.get("status") == "completed"
            and job.get("conclusion") == "success",
            f"Wrong native job attempt: {name}",
        )
    return run_id, attempt


def validate_snapshot(manifest, sidecar, sha, run_id, attempt, runner_proof):
    """Independently verify archive payload, exact provenance and all records."""
    expected_name = f"RUN-CI-{run_id}-{sha[:8].upper()}" + (f"-A{attempt}" if attempt > 1 else "")
    require(
        manifest.get("run_id") == expected_name
        and manifest.get("commit_sha") == sha
        and manifest.get("records_encoding") == "gzip+base64"
        and manifest.get("records_file") == f".qa/evidence/{expected_name}.json.gz.b64",
        "Snapshot identity or sidecar path mismatch",
    )
    require(manifest.get("records_sha256") == digest(sidecar), "Raw sidecar digest missing or mismatched")
    with gzip.GzipFile(fileobj=io.BytesIO(base64.b64decode(sidecar, validate=True))) as payload:
        raw = payload.read(MAX_BYTES + 1)
    require(
        len(raw) <= MAX_BYTES and manifest.get("records_decoded_sha256") == digest(raw),
        "Decoded sidecar digest missing or mismatched",
    )
    snapshot = document(raw)
    records = snapshot.pop("records", None)
    extras = {"records_encoding", "records_file", "records_sha256", "records_decoded_sha256"}
    require(
        snapshot == {k: v for k, v in manifest.items() if k not in extras},
        "Snapshot manifest disagrees with decoded payload",
    )
    source = snapshot.get("source") or {}
    require(
        source.get("provider") == "GitHub Actions"
        and source.get("workflow_run_id") == run_id
        and source.get("run_attempt") == attempt
        and source.get("tested_revision") == sha
        and source.get("workflow_run_url") == f"https://github.com/{REPO}/actions/runs/{run_id}",
        "Snapshot native run provenance mismatch",
    )
    require(isinstance(records, list) and bool(records), "No required test records")
    total = len(records)
    require(
        snapshot.get("total_tests") == total
        and snapshot.get("passed_tests") == total
        and snapshot.get("failed_tests") == 0
        and snapshot.get("skipped_tests") == 0
        and source.get("runner_report_cases") == total
        and source.get("runner_event_cases") == total
        and source.get("flaky_playwright_cases") == 0,
        "Snapshot count or runner evidence mismatch",
    )
    ids = set()
    counts = Counter()
    unverified = 0
    for record in records:
        require(isinstance(record, dict), "Invalid test record")
        test_id = record.get("test_id")
        require(
            isinstance(test_id, str) and bool(test_id) and test_id not in ids, "Missing or duplicate per-test identity"
        )
        ids.add(test_id)
        agent = record.get("agent")
        require(
            agent in RUNNERS
            and agent in runner_proof
            and record.get("commit_sha") == sha
            and record.get("status") == "PASS",
            "Wrong runner, revision or nonpassing record",
        )
        proof = runner_proof[agent]
        require(
            record.get("evidence_report_sha256") == proof["report_sha256"]
            and record.get("evidence_events_sha256") == proof["events_sha256"],
            "Record does not resolve to exact native report and events",
        )
        counts[agent] += 1
        if record.get("semantic_proof_status") != "verified" or not comparison_verified(record, proof):
            unverified += 1
    for agent, (source_field, *_rest) in RUNNERS.items():
        require(
            counts[agent] > 0
            and counts[agent] == source.get(source_field)
            and counts[agent] == runner_proof[agent]["passed"],
            f"Required runner case counts disagree: {agent}",
        )
    require(
        unverified == 0
        and source.get("semantic_proof_complete") is True
        and source.get("semantic_proof_verified_cases") == total,
        f"Required semantic proof is missing or unverified for {unverified}/{total} primary cases",
    )


def comparison_token(expected, actual, source):
    """Supported first contract: exact typed scalar equality and source line."""

    def scalar(value):
        return type(value) is bool or (type(value) in (int, float) and math.isfinite(value) and abs(value) <= 1_000_000)

    if not scalar(expected) or not scalar(actual) or type(expected) is not type(actual) or expected != actual:
        return None
    path = source.get("path") or source.get("file")
    line = source.get("line")
    if (
        not isinstance(path, str)
        or not re.fullmatch(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*", path)
        or any(part in {".", "..", ".venv", "node_modules"} for part in path.split("/"))
        or not number(line)
    ):
        return None
    return (json.dumps(expected), json.dumps(actual), path, line)


def captured_pytest_comparisons(events):
    rows = [document(line) for line in events.splitlines() if line]
    node_ids = {}
    for row in rows:
        identity = row.get("junit_identity")
        if row.get("event") == "stage" and isinstance(identity, list) and len(identity) == 2:
            node_ids[row["nodeid"]] = f"pytest::{identity[0]}::{identity[1]}"
    result = {}
    for row in rows:
        if (
            row.get("event") != "synthetic_comparison"
            or row.get("comparison") != "typed_equality"
            or row.get("passed") is not True
            or row.get("nodeid") not in node_ids
        ):
            continue
        token = comparison_token(row.get("expected"), row.get("actual"), row.get("source") or {})
        if token:
            result.setdefault(node_ids[row["nodeid"]], set()).add(token)
    return result


def comparison_verified(record, proof):
    # A verified label is not evidence. Compare against independently read raw
    # captured events for the exact runner case and its source/operands.
    captured = proof.get("semantic_comparisons", {}).get(record.get("test_id"), set())
    items = record.get("proof_items")
    if not captured or not isinstance(items, list):
        return False
    stated = set()
    for item in items:
        if not isinstance(item, dict) or item.get("kind") != "assertion":
            continue
        if not isinstance(item.get("expected"), str) or not isinstance(item.get("actual"), str):
            continue
        token = comparison_token(document(item["expected"]), document(item["actual"]), item)
        if token is None:
            return False
        stated.add(token)
    # This verifies captured comparison evidence, not completeness of an oracle.
    # The producer's reviewed required-assertion coverage contract must
    # separately establish the verified label. No such contract exists yet.
    return bool(stated) and stated == captured


def runner_artifact(run_id, attempt, sha, artifact_name, report_name, events_name, runner, job, project=None):
    # Base-trusted reporter recomputes raw report and event validation. Missing
    # trusted schema on the prior main revision is intentionally a hard blocker.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "qa-engine"))
    from per_case_evidence import make_manifest

    raw = artifact(run_id, sha, artifact_name)
    report, events = archive_file(raw, report_name), archive_file(raw, events_name)
    observed = document(archive_file(raw, "case-evidence-manifest.json"))
    expected = make_manifest(
        report,
        runner=runner,
        revision=sha,
        run_id=str(run_id),
        run_attempt=str(attempt),
        job=job,
        project=project,
        events=events,
    )
    require(observed == expected, f"Native {artifact_name} proof does not match raw report/events/attempt")
    observed["semantic_comparisons"] = captured_pytest_comparisons(events) if runner == "pytest" else {}
    return observed


def gate(sha):
    # Independently reacquire canonical checks rather than trusting a candidate
    # supplied manifest. The main workflow retains its existing staging gate.
    repo_prefix = f"repos/{REPO}"
    check_runs = []
    for page in range(1, 21):
        body = gh_json(f"{repo_prefix}/commits/{sha}/check-runs?filter=all&per_page=100&page={page}")
        batch = body.get("check_runs")
        require(isinstance(batch, list), "Native check runs missing")
        check_runs.extend(batch)
        if len(batch) < 100:
            break
    else:
        raise Blocked("Check-run listing too large")
    checks = candidate_manifest(check_runs, sha, REPO, lambda run_id: gh_json(f"{repo_prefix}/actions/runs/{run_id}"))
    require(
        checks["verdict"] == "GO" and not checks["blockers"] and set(checks["checks"]) == set(REQUIRED_CHECKS),
        "Native mandatory check gate did not pass",
    )
    run_id, attempt = native_attempt(checks, sha, ("checkpoint", "backend", "frontend", "e2e"), "ci.yml")
    raw_snapshot = artifact(run_id, sha, "test-explorer-snapshot")
    manifest = document(archive_file(raw_snapshot, "latest_evidence.json"))
    sidecar_name = f"RUN-CI-{run_id}-{sha[:8].upper()}" + (f"-A{attempt}" if attempt > 1 else "")
    sidecar = archive_file(raw_snapshot, f"{sidecar_name}.json.gz.b64")
    primary = {}
    for agent, (_field, name, report, events, runner, job) in RUNNERS.items():
        primary[agent] = runner_artifact(run_id, attempt, sha, name, report, events, runner, job)
    validate_snapshot(manifest, sidecar, sha, run_id, attempt, primary)
    matrix_id, matrix_attempt = native_attempt(
        checks, sha, tuple(f"E2E ({name})" for name in MATRIX), "nightly-cross-browser.yml"
    )
    for project in MATRIX:
        evidence = runner_artifact(
            matrix_id,
            matrix_attempt,
            sha,
            f"nightly-e2e-{project}",
            "playwright-report.json",
            "playwright-step-evidence.json",
            "playwright",
            "e2e",
            project,
        )
        # The current native runner evidence format records execution only, so
        # this deliberately blocks until a reviewed matrix semantic schema exists.
        cases = evidence.get("cases")
        require(
            isinstance(cases, list)
            and bool(cases)
            and all(
                case.get("semantic_proof_status") == "verified" and comparison_verified(case, evidence)
                for case in cases
            ),
            f"Required matrix semantic proof is unverified: {project}",
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--sha", required=True)
    args = parser.parse_args()
    try:
        repo, sha, _ = validate_inputs(args.repo, args.sha, "https://api.github.com")
        require(repo == REPO, "Unauthorized release repository")
        gate(sha)
    except (
        Blocked,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        OSError,
        EOFError,
        ImportError,
        zipfile.BadZipFile,
        subprocess.SubprocessError,
    ) as exc:
        # Only controlled refusal messages may be emitted; arbitrary artifact
        # strings or exception values can contain untrusted/sensitive payloads.
        print("Semantic release BLOCKED: " + (str(exc) if isinstance(exc, Blocked) else type(exc).__name__))
        return 1
    print("Exact native semantic proof gate passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
