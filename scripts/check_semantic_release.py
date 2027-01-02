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
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "qa-engine"))
from check_sha_green import REQUIRED_CHECKS, candidate_manifest, validate_inputs
from semantic_coverage import audit_required_coverage
from per_case_evidence import make_manifest
from flaky_tests import playwright_test_id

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
COMPARISONS = ("typed_equality", "native_http_status_equality")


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


def validate_snapshot(manifest, sidecar, sha, run_id, attempt, runner_proof, required_ids=None):
    """Independently verify archive payload, exact provenance and all records.

    `required_ids` is None for a schema 1 registry (every case needs proof). For
    a scoped schema 2 registry it is the set of stable IDs the registry requires;
    other cases still need exact native identity, revision, digests and a pass,
    but no captured comparison.
    """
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
    stable_ids = set()
    labels_verified = 0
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
        stable_id = record.get("stable_test_id")
        require(
            isinstance(stable_id, str) and stable_id not in stable_ids, "Missing or duplicate stable native test ID"
        )
        stable_ids.add(stable_id)
        native_case = proof.get("semantic_cases", {}).get(stable_id)
        require(
            native_case is not None and native_case["test_id"] == test_id,
            "Required comparison missing or mismatched in native events",
        )
        require(
            (required_ids is not None and stable_id not in required_ids) or comparison_verified(record, proof),
            "Required comparison missing or mismatched in native events",
        )
        counts[agent] += 1
        labels_verified += record.get("semantic_proof_status") == "verified"
    for agent, (source_field, *_rest) in RUNNERS.items():
        require(
            counts[agent] > 0
            and counts[agent] == source.get(source_field)
            and counts[agent] == runner_proof[agent]["passed"],
            f"Required runner case counts disagree: {agent}",
        )
    require(
        stable_ids == {stable for proof in runner_proof.values() for stable in proof["semantic_cases"]},
        "Snapshot does not cover exact native stable identities",
    )
    require(
        source.get("semantic_proof_complete") is (labels_verified == total)
        and source.get("semantic_proof_verified_cases") == labels_verified,
        "Snapshot semantic label summary disagrees with records",
    )
    # A producer may correctly call every proof partial pending independent
    # registry review; only the subsequent trusted audit decides completeness.
    return records


def comparison_token(comparison, expected, actual, source):
    """Exact operator, typed operands and native source; never conflate HTTP with scalar equality."""

    def scalar(value):
        # Bound before isfinite so an arbitrarily large integer cannot overflow.
        return type(value) is bool or (type(value) in (int, float) and abs(value) <= 1_000_000 and math.isfinite(value))

    if comparison not in COMPARISONS or not isinstance(source, dict):
        return None
    if comparison == "native_http_status_equality":
        if not all(type(value) is int and 100 <= value <= 599 for value in (expected, actual)):
            return None
    elif not scalar(expected) or not scalar(actual):
        return None
    if type(expected) is not type(actual) or expected != actual:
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
    return (comparison, json.dumps(expected), json.dumps(actual), path, line)


def captured_pytest_comparisons(events):
    rows = [document(line) for line in events.splitlines() if line]
    node_ids = {}
    for row in rows:
        require(
            isinstance(row, dict)
            and row.get("event")
            in (
                "stage",
                "subtest",
                "assertion_pass",
                "synthetic_comparison",
                "http_status_comparison",
                "gate_threshold_observation",
                "session_finish",
            ),
            "Malformed native Pytest event",
        )
        # The quality-gate threshold observation is recorded evidence of a gate
        # unit test. It is never a comparison and never counts as proof here.
        require(
            row.get("event") != "gate_threshold_observation"
            or (isinstance(row.get("nodeid"), str) and isinstance(row.get("observation"), dict)),
            "Malformed native Pytest event",
        )
        identity = row.get("junit_identity")
        if row.get("event") == "stage" and isinstance(identity, list) and len(identity) == 2:
            stable = f"pytest::{identity[0]}::{identity[1]}"
            node = row.get("nodeid")
            require(
                isinstance(node, str) and node_ids.get(node, stable) == stable, "Ambiguous native Pytest node identity"
            )
            node_ids[node] = stable
    result = {}
    for row in rows:
        event = row.get("event")
        if event not in {"synthetic_comparison", "http_status_comparison"}:
            continue
        expected_comparator = "typed_equality" if event == "synthetic_comparison" else "native_http_status_equality"
        require(
            row.get("comparison") == expected_comparator
            and row.get("passed") is True
            and row.get("nodeid") in node_ids,
            "Invalid captured Pytest comparison",
        )
        if event == "http_status_comparison":
            require(
                all(type(row.get(k)) is int and 100 <= row[k] <= 599 for k in ("expected", "actual")),
                "Invalid native HTTP status evidence",
            )
        token = comparison_token(expected_comparator, row.get("expected"), row.get("actual"), row.get("source"))
        require(token is not None, "Invalid typed Pytest operand/source")
        result.setdefault(node_ids[row["nodeid"]], Counter())[token] += 1
    return result


def captured_vitest_comparisons(events, tolerate_uncaptured=False):
    result = {}
    for row in document(events)["cases"]:
        stable = f"vitest::{row['classname']}::{row['name']}"
        require(stable not in result, "Duplicate native Vitest identity")
        captured = Counter()
        if tolerate_uncaptured and "comparisonEvidenceGaps" not in row and "syntheticComparisons" not in row:
            # Scoped gate only: a case with no capture fields at all proves nothing,
            # so it is unverified and cannot satisfy a registered contract.
            result[stable] = captured
            continue
        gap_count = row.get("comparisonEvidenceGaps")
        if tolerate_uncaptured and type(gap_count) is int and gap_count > 0:
            # Scoped gate only: capture lost comparisons for this case, so it proves
            # nothing (empty set). A registered contract can then never verify it.
            result[stable] = captured
            continue
        require(
            type(gap_count) is int and gap_count == 0, "Missing, malformed or nonzero Vitest comparison evidence gap"
        )
        items = row.get("syntheticComparisons")
        require(isinstance(items, list), "Invalid Vitest explicit comparison list")
        for item in items:
            require(
                isinstance(item, dict)
                and type(item.get("attemptIndex")) is int
                and item["attemptIndex"] == 0
                and item.get("passed") is True,
                "Invalid captured Vitest attempt or outcome",
            )
            token = comparison_token(
                "typed_equality",
                item.get("expected"),
                item.get("actual"),
                {"path": row.get("file"), "line": item.get("line")},
            )
            require(token is not None, "Invalid typed Vitest operand/source")
            captured[token] += 1
        result[stable] = captured
    return result


def playwright_case_identities(report):
    result = {}

    def visit(suite, file_name, titles):
        file_name = suite.get("file") or file_name
        own = suite.get("title", "")
        title_path = titles + ([own] if own and own != file_name else [])
        for spec in suite.get("specs", []):
            file_path = spec.get("file") or file_name
            spec_file = file_path.split("/")[-1]
            title = spec.get("title", "")
            for test in spec.get("tests", []):
                project = test.get("projectName")
                key = (spec.get("id"), project)
                require(
                    all(isinstance(v, str) and bool(v) for v in key) and key not in result,
                    "Missing or duplicate native Playwright case identity",
                )
                stable = playwright_test_id(file_path, [f"[{project}]", *title_path, title])
                result[key] = (stable, f"playwright::{spec_file}:{spec.get('line')}::{title}")
        for child in suite.get("suites", []):
            visit(child, file_name, title_path)

    for suite in document(report)["suites"]:
        visit(suite, "", [])
    require(
        len({stable for stable, _ in result.values()}) == len(result),
        "Duplicate independently reconstructed Playwright stable identity",
    )
    return result


def captured_playwright_comparisons(events, identities, tolerate_uncaptured=False):
    result = {}
    for row in document(events)["cases"]:
        key = (row.get("test_id"), row.get("project"))
        require(key in identities and identities[key][0] not in result, "Unmatched native Playwright case")
        stable, _ = identities[key]
        captured = Counter()
        require(
            type(row.get("retry")) is int and row["retry"] == 0 and row.get("status") == "passed",
            "Invalid captured Playwright attempt/outcome",
        )
        steps = row.get("steps")
        require(isinstance(steps, list), "Missing or malformed Playwright step evidence")
        gapped = False
        for step in steps:
            require(isinstance(step, dict), "Malformed Playwright step evidence")
            if tolerate_uncaptured and step.get("synthetic_equality_gap") is True:
                # Scoped gate only: a lost comparison leaves the case unverified (empty set).
                gapped = True
                continue
            require(
                step.get("synthetic_equality_gap", False) is False,
                "Malformed or nonzero Playwright comparison evidence gap",
            )
            item = step.get("synthetic_equality")
            if item is None:
                continue
            require(
                isinstance(item, dict)
                and item.get("kind") == "synthetic_equality"
                and item.get("matcher") == "toBe"
                and item.get("outcome") == "passed"
                and step.get("category") == "test.step"
                and step.get("outcome") == "completed"
                and step.get("skipped") is False,
                "Invalid captured Playwright synthetic equality",
            )
            token = comparison_token("typed_equality", item.get("expected"), item.get("actual"), item.get("source"))
            require(token is not None, "Invalid typed Playwright operand/source")
            captured[token] += 1
        result[stable] = Counter() if gapped else captured
    return result


# The public snapshot withholds unsafe test identifiers and replaces them with a
# digest (qa-engine/export_test_history.py safe_id and qa-engine/ci_evidence_snapshot.py
# sanitize_public_record). The gate recomputes the same public form from the raw
# native identity, so a withheld identifier still matches exactly and only exactly.
_PUBLIC_IDENTITY = re.compile(r"(?:pytest|vitest|playwright)::[A-Za-z0-9_./:\[\]{}() ,|+=?>#%&!~-]{1,768}")


def public_identity(raw):
    safe = (
        isinstance(raw, str)
        and _PUBLIC_IDENTITY.fullmatch(raw) is not None
        and not re.search(r"(?:[A-Za-z0-9]{48,}|eyJ[A-Za-z0-9_-]*\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)", raw)
        and not any(
            marker in raw.lower()
            for marker in ("https:", "http:", "bearer ", "password=", "token=", "secret=", "api_key=")
        )
    )
    if safe:
        return raw
    runner = raw.split("::", 1)[0]
    runner = runner if runner in {"pytest", "vitest", "playwright"} else "pytest"
    return f"{runner}::redacted-id-{hashlib.sha256(raw.encode()).hexdigest()[:32]}"


def native_semantic_cases(report, events, manifest, runner, tolerate_uncaptured=False):
    if runner == "playwright":
        identities = playwright_case_identities(report)
        expected = {(case["identity"][2], case["identity"][1]) for case in manifest["cases"]}
        require(set(identities) == expected, "Independent native Playwright IDs disagree")
        native_ids = dict(identities.values())
        captured = captured_playwright_comparisons(events, identities, tolerate_uncaptured)
    else:
        native_ids = {
            f"{runner}::{case['identity'][0]}::{case['identity'][1]}": f"{runner}::{case['identity'][0]}::{case['identity'][1]}"
            for case in manifest["cases"]
        }
        captured = (
            captured_pytest_comparisons(events)
            if runner == "pytest"
            else captured_vitest_comparisons(events, tolerate_uncaptured)
        )
    require(
        len(native_ids) == manifest["passed"] and set(captured) <= set(native_ids),
        "Native comparison IDs do not match native runner case inventory",
    )
    result = {
        public_identity(stable): {"test_id": public_identity(test_id), "comparisons": captured.get(stable, Counter())}
        for stable, test_id in native_ids.items()
    }
    require(len(result) == len(native_ids), "Public native identities collide")
    return result


def comparison_verified(record, proof):
    native_case = proof.get("semantic_cases", {}).get(record.get("stable_test_id"))
    if not native_case or native_case["test_id"] != record.get("test_id"):
        return False
    captured = native_case["comparisons"]
    items = record.get("proof_items")
    if not captured or not isinstance(items, list):
        return False
    stated = Counter()
    for item in items:
        if not isinstance(item, dict) or item.get("kind") == "coverage_notice":
            return False
        if not any(field in item for field in ("expected", "actual", "comparison", "passed")):
            continue
        if (
            item.get("kind") != "assertion"
            or item.get("comparison") not in COMPARISONS
            or item.get("passed") is not True
            or not isinstance(item.get("expected"), str)
            or not isinstance(item.get("actual"), str)
            or not isinstance(item.get("path"), str)
        ):
            return False
        try:
            token = comparison_token(item["comparison"], document(item["expected"]), document(item["actual"]), item)
        except (ValueError, TypeError):
            return False
        if token is None:
            return False
        stated[token] += 1
    return bool(stated) and stated == captured


def matrix_semantic_records(evidence, sha, project, required_ids=None):
    """Matrix records derive only from independently recomputed raw native events."""
    records = []
    for stable, native_case in evidence["semantic_cases"].items():
        require(
            (required_ids is not None and stable not in required_ids) or bool(native_case["comparisons"]),
            f"Required matrix semantic proof is unverified: {project}",
        )
        items = [
            {
                "kind": "assertion",
                "comparison": comparison,
                "passed": True,
                "expected": expected,
                "actual": actual,
                "path": path,
                "line": line,
            }
            for (comparison, expected, actual, path, line), count in native_case["comparisons"].items()
            for _ in range(count)
        ]
        records.append(
            {
                "stable_test_id": stable,
                "test_id": native_case["test_id"],
                "commit_sha": sha,
                "status": "PASS",
                "evidence_report_sha256": evidence["report_sha256"],
                "evidence_events_sha256": evidence["events_sha256"],
                "proof_items": items,
            }
        )
    require(len(records) == evidence["passed"] and bool(records), "Matrix native semantic case count mismatch")
    return records


def load_registry(expected_raw_digest, registry_revision, sha):
    require(
        isinstance(registry_revision, str)
        and re.fullmatch(r"[a-f0-9]{40}", registry_revision)
        and registry_revision != sha
        and digest_present(expected_raw_digest),
        "Missing pinned prior-main contract revision or digest",
    )
    path = Path(__file__).resolve().parents[1] / ".qa/semantic_contract_registry.json"
    require(
        path.is_file() and path.stat().st_size <= MAX_BYTES,
        "Missing independently reviewed prior-main contract registry",
    )
    raw = path.read_bytes()
    require(digest(raw) == expected_raw_digest, "Prior-main reviewed registry digest mismatch")
    registry = document(raw)
    require(isinstance(registry, dict), "Malformed prior-main contract registry")
    canonical = digest(json.dumps(registry, sort_keys=True, separators=(",", ":"), allow_nan=False).encode())
    return registry, canonical


def verify_registry(records, registry, registry_revision, canonical_digest, sha):
    result = audit_required_coverage(
        registry=registry,
        cases=records,
        verified_native_revision=sha,
        trusted_registry_revision=registry_revision,
        trusted_registry_sha256=canonical_digest,
    )
    require(
        result.complete,
        f"Independent contract coverage blocked: {result.fully_verified_cases}/{result.required_cases} cases verified"
        + (f"; first blocker: {result.blockers[0]}" if result.blockers else ""),
    )
    if result.unregistered_cases:
        print(
            f"Scoped semantic gate: {result.fully_verified_cases} required cases verified; "
            f"{result.unregistered_cases} other passed cases are unverified (reported, not blocking)."
        )


def runner_artifact(
    run_id, attempt, sha, artifact_name, report_name, events_name, runner, job, project=None, tolerate_uncaptured=False
):
    # Base-trusted reporter recomputes raw report and event validation. Missing
    # trusted schema on the prior main revision is intentionally a hard blocker.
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
    observed["semantic_cases"] = native_semantic_cases(report, events, observed, runner, tolerate_uncaptured)
    return observed


def scoped_required_ids(registry):
    """Stable IDs a schema 2 registry requires, else None (schema 1: every case)."""
    if type(registry.get("schema_version")) is not int or registry["schema_version"] != 2:
        return None
    cases = registry.get("cases")
    require(isinstance(cases, list), "Malformed prior-main contract registry")
    return {c["stable_test_id"] for c in cases if isinstance(c, dict) and isinstance(c.get("stable_test_id"), str)}


def gate(sha, registry_revision, expected_raw_digest):
    registry, canonical_digest = load_registry(expected_raw_digest, registry_revision, sha)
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
    required_ids = scoped_required_ids(registry)
    for agent, (_field, name, report, events, runner, job) in RUNNERS.items():
        primary[agent] = runner_artifact(
            run_id, attempt, sha, name, report, events, runner, job, tolerate_uncaptured=required_ids is not None
        )
    records = validate_snapshot(manifest, sidecar, sha, run_id, attempt, primary, required_ids)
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
            tolerate_uncaptured=required_ids is not None,
        )
        records.extend(matrix_semantic_records(evidence, sha, project, required_ids))
    verify_registry(records, registry, registry_revision, canonical_digest, sha)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--registry-revision", required=True)
    parser.add_argument("--registry-sha256", required=True)
    args = parser.parse_args()
    try:
        repo, sha, _ = validate_inputs(args.repo, args.sha, "https://api.github.com")
        require(repo == REPO, "Unauthorized release repository")
        gate(sha, args.registry_revision, args.registry_sha256)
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
