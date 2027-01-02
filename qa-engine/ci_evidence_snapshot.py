"""Build the Test Explorer evidence snapshot from one CI run's test reports.

Reads the pytest JUnit XML and Playwright JSON report produced by a single
GitHub Actions run and writes a Test Explorer snapshot in the format that
``backend/app/core/evidence_explorer.py`` loads:

* ``<RUN_ID>.json.gz.b64`` - gzip+base64 sidecar holding every test record
* ``latest_evidence.json`` - small manifest that points to the sidecar

Every record comes from a real test result in those reports; nothing is
synthesised. Domain, layer and feature labels are carried over from the
previous snapshot when a test already existed there, so labels stay stable
between refreshes. New tests are labelled from their file path.

Usage (see the ``checkpoint`` job in ``.github/workflows/ci.yml``)::

    python qa-engine/ci_evidence_snapshot.py \\
        --junit-xml pytest-report.xml --playwright-json playwright-report.json \\
        --revision <40-char SHA> --run-id <workflow run id> \\
        --run-url <run URL> --previous .qa/evidence/latest_evidence.json \\
        --output-dir <dir>
"""

from __future__ import annotations

import argparse
import base64
import gzip
import hashlib
import math
import json
import re
import sys
import xml.etree.ElementTree as ET

from export_test_history import safe_id
from flaky_tests import playwright_test_id
from per_case_evidence import read_json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

ENVIRONMENT = "github_actions_ci"
EVIDENCE_DIR = ".qa/evidence"
_SHA = re.compile(r"[0-9a-f]{40}")
_DOMAIN_KEYWORDS = (
    ("healthcare", ("healthcare",)),
    ("fintech", ("fintech",)),
    ("ecommerce", ("ecommerce",)),
    ("telecom", ("telecom",)),
    ("airline", ("airline", "airport", "booking", "flight", "payment", "cancellation", "ancillar")),
)
_LAYER_KEYWORDS = (
    ("api", "API"),
    ("database", "DATABASE"),
    ("contract", "CONTRACT"),
    ("security", "SECURITY"),
    ("performance", "PERFORMANCE"),
    ("rag", "AI_RAG"),
    (".ai.", "AI_RAG"),
    ("agent", "AGENTS"),
    ("domains", "DOMAIN_PACK"),
    ("regression", "REGRESSION"),
)


class SnapshotError(ValueError):
    """Raised when the reports cannot produce trustworthy evidence."""


def classify_domain(path: str) -> str:
    lowered = path.lower()
    for domain, keywords in _DOMAIN_KEYWORDS:
        if any(k in lowered for k in keywords):
            return domain
    return "platform"


def classify_layer(path: str) -> str:
    lowered = f".{path.lower()}."
    for keyword, layer in _LAYER_KEYWORDS:
        if keyword in lowered:
            return layer
    return "UNIT"


def load_previous_labels(manifest_path: Optional[Path], repo_root: Path) -> Dict[str, Dict[str, Any]]:
    """Return previous records keyed by test_id; empty if there is no usable snapshot."""
    if manifest_path is None or not manifest_path.is_file():
        return {}
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    records = manifest.get("records")
    sidecar = manifest.get("records_file")
    if records is None and sidecar:
        sidecar_path = repo_root / sidecar
        if not sidecar_path.is_file():
            return {}
        decoded = json.loads(gzip.decompress(base64.b64decode(sidecar_path.read_text(encoding="utf-8"))))
        records = decoded.get("records", []) if isinstance(decoded, dict) else decoded
    return {r["test_id"]: r for r in records or [] if isinstance(r, dict) and "test_id" in r}


def _kept_domain(prev_domain: Any, path: str, feature: str) -> Optional[str]:
    """The earlier domain label, unless it is a stray domain on a shared-code test.

    A label such as "healthcare" on a test whose path and name mention no such
    domain, while the path itself says "platform", was a mislabel carried forward
    from an older run. Other earlier labels stay as they were.
    """
    if not isinstance(prev_domain, str) or not prev_domain:
        return None
    domain_words = dict(_DOMAIN_KEYWORDS).get(prev_domain)
    if domain_words and classify_domain(path) == "platform":
        text = f"{path} {feature}".lower().replace(" ", "_")
        if not any(word in text for word in domain_words):
            return None
    return prev_domain


def _labels(prev: Dict[str, Any], path: str, feature: str) -> Dict[str, Any]:
    return {
        "domain": _kept_domain(prev.get("domain"), path, feature) or classify_domain(path),
        "feature": prev.get("feature") or feature,
        "layer": prev.get("layer"),
        "defect_id": prev.get("defect_id"),
    }


def _authz_observation(case: ET.Element, classname: str, name: str) -> Optional[Dict[str, Any]]:
    """Bound a safe JUnit observation to its exact synthetic authorization case."""
    if classname != "tests.security.test_authz_matrix" or not name.startswith("test_authz_matrix["):
        return None
    gap = _proof("coverage_notice", "Authorization observation missing, malformed or not bound to this testcase.")
    values = [p.get("value") for p in case.findall("properties/property") if p.get("name") == "qa_authz_observation_v1"]
    if len(values) != 1 or not isinstance(values[0], str) or len(values[0]) > 2048:
        return gap
    try:
        data = read_json(values[0].encode())
    except (ValueError, UnicodeError):
        return gap
    if not isinstance(data, dict) or set(data) != {
        "schema_version",
        "fixture",
        "mode",
        "route_template",
        "identity_label",
        "http_status",
        "edge_not_found_shape",
        "expected_allowed",
        "observed_not_denied",
        "source",
    }:
        return gap
    mode, route, identity = data["mode"], data["route_template"], data["identity_label"]
    status, shape = data["http_status"], data["edge_not_found_shape"]
    source = _safe_source(data["source"])
    if (
        type(data["schema_version"]) is not int
        or data["schema_version"] != 1
        or data["fixture"] != "synthetic_authz_matrix"
        or mode not in ("edge", "app")
        or identity not in ("anonymous", "passenger", "other_passenger", "qa_engineer", "admin", "release_manager")
        or not isinstance(route, str)
        or len(route) > 128
        or not re.fullmatch(r"(?:GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS) /[A-Za-z0-9_./{}-]*", route)
        or name != f"test_authz_matrix[{mode}|{route}|{identity}]"
        or type(status) is not int
        or not 100 <= status <= 599
        or type(data["expected_allowed"]) is not bool
        or type(data["observed_not_denied"]) is not bool
        or ((type(shape) is not bool) if mode == "edge" and status == 404 else shape is not None)
        or not source
        or source.get("path") != "tests/security/test_authz_matrix.py"
        or not source.get("line")
    ):
        return gap
    # This is a report-bound observation, not a trusted independent oracle.
    # Do not publish raw response bodies, request data or candidate route labels.
    return _proof(
        "execution",
        f"Runner-recorded authorization observation: HTTP {status}; expected authorization {'allowed' if data['expected_allowed'] else 'denied'}; observed {'not denied' if data['observed_not_denied'] else 'denied'}; not independently verified.",
        source,
    )


def parse_junit(
    xml_path: Path, *, revision: str, run_id: str, previous: Dict[str, Dict[str, Any]], runner: str = "pytest"
) -> List[Dict[str, Any]]:
    if runner not in {"pytest", "vitest"}:
        raise SnapshotError("unsupported JUnit runner")
    raw_report = xml_path.read_bytes()
    report_sha = hashlib.sha256(raw_report).hexdigest()
    if b"<!DOCTYPE" in raw_report.upper() or b"<!ENTITY" in raw_report.upper():
        raise SnapshotError("Unsupported XML declaration")
    root = ET.fromstring(raw_report)
    suite_ts = next((s.get("timestamp") for s in root.iter("testsuite") if s.get("timestamp")), None)
    records = []
    for case in root.iter("testcase"):
        classname, name = case.get("classname", ""), case.get("name", "")
        test_id = f"{runner}::{classname}::{name}"
        failure = case.find("failure")
        if failure is None:
            failure = case.find("error")
        skipped = case.find("skipped")
        if failure is not None:
            status, actual = "FAIL", f"{runner} reported failure"
            reason = "Runner reported a failure; raw diagnostic retained in CI artifact, not public snapshot."
        elif skipped is not None:
            status, actual, reason = "SKIPPED", "Test skipped", "Runner reported a skipped test."
        elif any(child.tag not in {"properties", "system-out", "system-err"} for child in case):
            status, actual, reason = (
                "FAIL",
                "Unrecognized JUnit result",
                "Required native outcome evidence unavailable.",
            )
        else:
            status, actual, reason = "PASS", "JUnit testcase reports no failure/error/skip", None
        try:
            duration = float(case.get("time", "nan"))
            if not math.isfinite(duration) or duration < 0:
                raise ValueError()
            duration = round(duration, 3)
        except (ValueError, OverflowError):
            duration = 0.0
            if status == "PASS":
                status, actual, reason = (
                    "FAIL",
                    "Invalid native duration",
                    "Required native outcome evidence unavailable.",
                )
        feature = name.split("[")[0].removeprefix("test_").replace("_", " ").title()
        labels = _labels(previous.get(test_id, {}), classname, feature)
        authz_proof = _authz_observation(case, classname, name) if runner == "pytest" else None
        records.append(
            {
                **({"_authz_proof": authz_proof} if authz_proof else {}),
                "test_id": test_id,
                "stable_test_id": test_id,
                "evidence_report_sha256": report_sha,
                "semantic_proof_status": "unverified",
                "evidence_level": "runner_report",
                "_event_key": [classname, name],
                "domain": labels["domain"],
                "feature": labels["feature"],
                "layer": labels["layer"] or classify_layer(classname),
                "status": status,
                "expected": "Test runner reports completion without failure, error or skip",
                "actual": actual,
                "duration": duration,
                "environment": ENVIRONMENT,
                "timestamp": suite_ts,
                "agent": "GitHubActions-Pytest" if runner == "pytest" else "GitHubActions-Vitest",
                "evidence": (
                    f"GitHub Actions CI run #{run_id}; {runner} JUnit XML testcase {classname}::{name}; "
                    f"report SHA-256 {report_sha}; "
                    f"duration {duration}s; source revision {revision}"
                ),
                "failure_reason": reason,
                "defect_id": labels["defect_id"],
                "commit_sha": revision,
            }
        )
    return records


def parse_playwright(
    json_path: Path, *, revision: str, run_id: str, run_url: str, previous: Dict[str, Dict[str, Any]]
) -> List[Dict[str, Any]]:
    raw_report = json_path.read_bytes()
    report_sha = hashlib.sha256(raw_report).hexdigest()
    report = json.loads(raw_report)
    records: List[Dict[str, Any]] = []

    def visit(suite: Dict[str, Any], file_name: str, titles: List[str]) -> None:
        file_name = suite.get("file") or file_name
        own = suite.get("title", "")
        name_path = titles + ([own] if own and own != file_name else [])
        for spec in suite.get("specs", []):
            spec_file = (spec.get("file") or file_name).split("/")[-1]
            title = spec.get("title", "")
            test_id = f"playwright::{spec_file}:{spec.get('line')}::{title}"
            for test in spec.get("tests", []):
                project = test.get("projectName")
                parts = ([f"[{project}]"] if project else []) + name_path + [title]
                stable_id = playwright_test_id(spec.get("file") or file_name, parts)
                results = test.get("results")
                attempts = results if isinstance(results, list) else []
                final = attempts[-1] if attempts and isinstance(attempts[-1], dict) else {}
                raw = test.get("status", "unexpected")
                duration_ms = final.get("duration")
                duration_valid = (
                    isinstance(duration_ms, (int, float))
                    and not isinstance(duration_ms, bool)
                    and math.isfinite(duration_ms)
                    and duration_ms >= 0
                )
                failure_reason = None
                if raw == "skipped":
                    status, actual = "SKIPPED", "Playwright reported skipped"
                elif raw == "flaky":
                    status, actual = "FAIL", "Playwright reported unstable result (flaky)"
                    failure_reason = "Flaky result cannot establish first-attempt success"
                elif (
                    raw == "expected"
                    and test.get("expectedStatus") == "passed"
                    and len(attempts) == 1
                    and final.get("status") == "passed"
                    and type(final.get("retry")) is int
                    and final["retry"] == 0
                    and not final.get("error")
                    and not final.get("errors")
                    and duration_valid
                ):
                    status, actual = "PASS", "Playwright reported first-attempt pass"
                else:
                    status, actual = "FAIL", "Playwright did not establish first-attempt success"
                    failure_reason = "Missing or inconsistent passing attempt, expected outcome, retry, or duration"
                labels = _labels(previous.get(test_id, {}), spec_file, title)
                records.append(
                    {
                        "test_id": test_id,
                        "stable_test_id": stable_id,
                        "evidence_report_sha256": report_sha,
                        "semantic_proof_status": "unverified",
                        "evidence_level": "runner_report",
                        "_event_key": [spec.get("id"), project],
                        "attempts": [
                            {
                                "retry": attempt.get("retry") if type(attempt.get("retry")) is int else index,
                                "status": attempt.get("status"),
                                "duration_ms": attempt.get("duration"),
                            }
                            for index, attempt in enumerate(attempts)
                            if isinstance(attempt, dict)
                        ],
                        "domain": labels["domain"],
                        "feature": labels["feature"],
                        "layer": "UI_E2E",
                        "status": status,
                        "expected": "Browser test reports a first-attempt pass with no errors",
                        "actual": actual,
                        "duration": round(duration_ms / 1000.0, 3) if duration_valid else 0,
                        "environment": ENVIRONMENT,
                        "timestamp": final.get("startTime"),
                        "agent": "GitHubActions-Playwright",
                        "evidence": (
                            f"GitHub Actions CI run #{run_id}; Playwright {spec_file}:{spec.get('line')} — {title}; "
                            f"result={raw}; expected={test.get('expectedStatus')}; final={final.get('status')}; "
                            f"attempts={len(attempts)}; report SHA-256 {report_sha}; source revision {revision}; {run_url}"
                        ),
                        "failure_reason": str(failure_reason)[:500] if failure_reason else None,
                        "defect_id": labels["defect_id"],
                        "commit_sha": revision,
                    }
                )
        for child in suite.get("suites", []):
            visit(child, file_name, name_path)

    for suite in report.get("suites", []):
        visit(suite, "", [])
    return records


def _safe_source(value: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(value, dict):
        return None
    path = value.get("path") or value.get("file")
    line = value.get("line")
    if (
        not isinstance(path, str)
        or not re.fullmatch(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*", path)
        or any(part in {".", "..", ".venv", "node_modules"} for part in path.split("/"))
    ):
        return None
    return {"path": path, "line": line if type(line) is int and line > 0 else None}


def _proof(kind: str, description: str, source: Any = None) -> Dict[str, Any]:
    return {"kind": kind, "description": description, **(_safe_source(source) or {})}


def _synthetic_proof(expected: Any, actual: Any, passed: Any, source: Any) -> Optional[Dict[str, Any]]:
    def safe_scalar(value):
        return type(value) is bool or (type(value) in (int, float) and abs(value) <= 1_000_000 and math.isfinite(value))

    location = _safe_source(source)
    if (
        safe_scalar(expected)
        and safe_scalar(actual)
        and type(passed) is bool
        and passed == (type(expected) is type(actual) and expected == actual)
        and location
        and location.get("line")
    ):
        item = _proof("assertion", "Synthetic typed equality: " + ("passed" if passed else "failed"), location)
        item.update(
            expected=json.dumps(expected), actual=json.dumps(actual), comparison="typed_equality", passed=passed
        )
        return item
    return None


def _http_status_proof(event: Any) -> Optional[Dict[str, Any]]:
    expected, actual, passed = event.get("expected"), event.get("actual"), event.get("passed")
    source = _safe_source(event.get("source"))
    if (
        event.get("comparison") != "native_http_status_equality"
        or not (type(expected) is int and 100 <= expected <= 599)
        or not (type(actual) is int and 100 <= actual <= 599)
        or not source
        or not source.get("line")
        or not source["path"].startswith(("tests/", "backend/tests/"))
    ):
        return None
    item = _synthetic_proof(expected, actual, passed, source)
    if item:
        item["description"] = "Native HTTP status equality: " + ("passed" if passed else "failed")
        item["comparison"] = "native_http_status_equality"
    return item


def _comparison_or_gap(proof: List[Dict[str, Any]], item: Optional[Dict[str, Any]]) -> None:
    # A runner that explicitly attempted a comparison must not silently omit
    # malformed or unavailable proof. Preserve only a sanitized blocker.
    proof.append(
        item
        if item is not None
        else _proof("coverage_notice", "Explicit runtime comparison evidence invalid or unavailable.")
    )


def attach_events(records: List[Dict[str, Any]], events_path: Optional[Path], runner: str) -> None:
    """Attach only allowlisted recorded event metadata. Never copy runtime values or log text."""
    by_key: Dict[tuple, list] = {}
    if events_path is None or not events_path.is_file():
        return
    raw = events_path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if runner == "pytest":
        rows = [json.loads(line) for line in raw.splitlines() if line]
        if not rows or rows[-1].get("event") != "session_finish":
            return
        nodes: Dict[str, tuple] = {}
        for row in rows:
            if row.get("event") in {"stage", "subtest"}:
                key = tuple(row.get("junit_identity", []))
                if len(key) == 2 and all(isinstance(v, str) for v in key):
                    nodes[row["nodeid"]] = key
        for row in rows:
            if row.get("nodeid") in nodes:
                by_key.setdefault(nodes[row["nodeid"]], []).append(row)
    else:
        doc = json.loads(raw)
        if not isinstance(doc.get("cases"), list):
            return
        for event in doc["cases"]:
            key = (
                (event.get("test_id"), event.get("project"))
                if runner == "playwright"
                else (event.get("classname"), event.get("name"))
            )
            by_key.setdefault(key, []).append(event)
    for record in records:
        events = by_key.get(tuple(record.get("_event_key", [])), [])
        if not events:
            continue
        proof: list[dict] = []
        source = None
        if runner == "pytest":
            stages = [e for e in events if e.get("event") in {"stage", "subtest"}]
            observed = [e.get("outcome") for e in stages]
            if record["status"] == "PASS" and (
                any(v != "passed" for v in observed)
                or any(e.get("expected_failure") for e in stages)
                or sorted(e.get("stage") for e in stages if e.get("event") == "stage") != ["call", "setup", "teardown"]
            ):
                continue
            if record.get("_authz_proof"):
                proof.append(record["_authz_proof"])
            for e in events:
                if e.get("event") == "assertion_pass":
                    proof.append(
                        _proof(
                            "assertion",
                            "Pytest recorded a successful assertion; operands not published.",
                            e.get("source"),
                        )
                    )
                elif e.get("event") == "http_status_comparison":
                    _comparison_or_gap(proof, _http_status_proof(e))
                elif e.get("event") == "synthetic_comparison":
                    item = None
                    if e.get("comparison") == "typed_equality":
                        item = _synthetic_proof(e.get("expected"), e.get("actual"), e.get("passed"), e.get("source"))
                    _comparison_or_gap(proof, item)
                elif e.get("event") in {"stage", "subtest"}:
                    stage, outcome = e.get("stage"), e.get("outcome")
                    if stage not in {"setup", "call", "teardown"} or outcome not in {"passed", "failed", "skipped"}:
                        continue
                    if stage == "call" and e.get("event") == "stage":
                        source = _safe_source(e.get("source"))
                    proof.append(_proof("execution", f"Pytest {stage}: {outcome}", e.get("source")))
                    captured = e.get("captured", {})
                    for stream in ("stdout", "stderr", "log"):
                        length = captured.get(stream, {}).get("bytes")
                        if type(length) is int and length > 0:
                            proof.append(
                                _proof("log_reference", f"{stream}: {length} captured bytes; contents withheld.")
                            )
                    if outcome == "failed":
                        proof.append(
                            _proof(
                                "failure",
                                "Runner captured failure location; detailed diagnostic withheld.",
                                e.get("failure", {}).get("source"),
                            )
                        )
        elif runner == "playwright":
            report_attempts = record.get("attempts", [])
            observed_attempts = [(e.get("retry"), e.get("status"), e.get("duration_ms")) for e in events]
            reported_attempts = [(e.get("retry"), e.get("status"), e.get("duration_ms")) for e in report_attempts]
            if sorted(observed_attempts, key=lambda v: str(v[0])) != sorted(reported_attempts, key=lambda v: str(v[0])):
                continue
            for e in events:
                source = _safe_source(e.get("source")) or source
                retry, status = e.get("retry"), e.get("status")
                if type(retry) is not int or status not in {"passed", "failed", "timedOut", "skipped", "interrupted"}:
                    continue
                proof.append(_proof("execution", f"Browser attempt {retry + 1}: {status}", source))
                for step in e.get("steps", []):
                    comparison = step.get("synthetic_equality")
                    comparison_gap = step.get("synthetic_equality_gap", False) is not False
                    item = None
                    if (
                        isinstance(comparison, dict)
                        and comparison.get("kind") == "synthetic_equality"
                        and comparison.get("matcher") == "toBe"
                    ):
                        observed = comparison.get("outcome")
                        if observed in {"passed", "failed"}:
                            item = _synthetic_proof(
                                comparison.get("expected"),
                                comparison.get("actual"),
                                observed == "passed",
                                comparison.get("source"),
                            )
                    if comparison is not None or comparison_gap:
                        _comparison_or_gap(proof, None if comparison_gap else item)
                    category, outcome = step.get("category"), step.get("outcome")
                    if category not in {"expect", "hook", "test.step", "pw:api", "fixture", "test.attach"}:
                        continue
                    if outcome not in {"completed", "failed", "error", "skipped", "unknown", "incomplete"}:
                        continue
                    proof.append(
                        _proof(
                            "assertion" if category == "expect" else "execution",
                            f"Browser {category} step: {outcome}",
                            step.get("source"),
                        )
                    )
                for stream in ("stdout_entries", "stderr_entries"):
                    length = e.get(stream)
                    if type(length) is int and length > 0:
                        proof.append(
                            _proof("log_reference", f"{stream}: {length} captured entries; contents withheld.")
                        )
        else:
            if len(events) != 1:
                continue
            event = events[0]
            event_status = event.get("status")
            if event_status == "flaky" or event.get("expectedFailure") is True:
                record["status"] = "FAIL"
                record["actual"] = "Vitest reported a flaky or expected-failure result"
                record["failure_reason"] = "Retries or an expected failure cannot establish first-attempt success."
            elif record["status"] == "PASS" and event_status != "passed":
                record["status"] = "FAIL"
                record["actual"] = "Vitest report and runner event disagree"
                record["failure_reason"] = "Native per-case evidence did not establish a pass."
            elif record["status"] == "FAIL" and event_status == "passed":
                continue
            source = _safe_source({"path": event.get("file"), "line": event.get("line")})
            attempts = []
            for attempt in event.get("attempts", []):
                status = attempt.get("state")
                retry = attempt.get("retryIndex")
                if type(retry) is int and status in {"passed", "failed", "skipped", "pending"}:
                    duration = attempt.get("durationMs")
                    attempts.append(
                        {
                            "retry": retry,
                            "status": status,
                            "duration_ms": duration
                            if type(duration) in (int, float) and math.isfinite(duration) and duration >= 0
                            else None,
                        }
                    )
                    proof.append(
                        _proof(
                            "execution",
                            f"Vitest attempt {retry + 1}: {status}; successful assertion operands unavailable.",
                            source,
                        )
                    )
            record["attempts"] = attempts
            gap_count = event.get("comparisonEvidenceGaps", 0)
            if type(gap_count) is not int or gap_count != 0:
                _comparison_or_gap(proof, None)
            comparisons = event.get("syntheticComparisons", [])
            if not isinstance(comparisons, list):
                _comparison_or_gap(proof, None)
                comparisons = []
            for comparison in comparisons:
                item = None
                if isinstance(comparison, dict):
                    attempt_index = comparison.get("attemptIndex")
                    if type(attempt_index) is int and 0 <= attempt_index < len(attempts):
                        item = _synthetic_proof(
                            comparison.get("expected"),
                            comparison.get("actual"),
                            comparison.get("passed"),
                            {"path": event.get("file"), "line": comparison.get("line")},
                        )
                _comparison_or_gap(proof, item)
        if not proof:
            continue
        record.update(
            recorded_source=source,
            evidence_events_sha256=digest,
            evidence_level={
                "pytest": "pytest_execution_events",
                "playwright": "playwright_step_events",
                "vitest": "vitest_runner_events",
            }[runner],
            proof_items=proof[:256],
        )
        if len(proof) > 256:
            record["proof_items"].append(
                _proof("coverage_notice", f"{len(proof) - 256} more event references retained in original CI artifact.")
            )
        # Runner proof is not semantic proof of every expected/actual assertion.
        record["semantic_proof_status"] = (
            "partial" if any("expected" in p and "actual" in p for p in record["proof_items"]) else "unverified"
        )


def require_runner_evidence(records: List[Dict[str, Any]]) -> None:
    """A raw green result without correlated executed evidence is not an established pass."""
    for record in records:
        if record.get("status") == "PASS" and not (
            record.get("evidence_events_sha256")
            and record.get("recorded_source")
            and type(record["recorded_source"].get("line")) is int
            and record["recorded_source"]["line"] > 0
            and record.get("proof_items")
            and record.get("evidence_level")
            in {"pytest_execution_events", "playwright_step_events", "vitest_runner_events"}
        ):
            record.update(
                status="FAIL",
                actual="Runner reported PASS but required evidence is unavailable",
                failure_reason="Evidence incomplete; no product-failure conclusion established.",
                evidence_gap=True,
            )


def sanitize_public_record(record: Dict[str, Any]) -> None:
    # Preserve ordinary source identifiers, never publish unsafe parameter values or titles.
    for field in ("test_id", "stable_test_id"):
        identifier = record.get(field)
        if not isinstance(identifier, str):
            continue
        if not safe_id(identifier):
            runner = identifier.split("::", 1)[0]
            runner = runner if runner in {"pytest", "vitest", "playwright"} else "pytest"
            record[field] = f"{runner}::redacted-id-{hashlib.sha256(identifier.encode()).hexdigest()[:32]}"
            record["feature"] = "Source test identifier withheld"
            record["evidence"] = (
                f"Native report SHA-256 {record.get('evidence_report_sha256')}; source revision {record.get('commit_sha')}. "
                "Identifier withheld from public snapshot."
            )


def build_snapshot(
    pytest_records: List[Dict[str, Any]],
    playwright_records: List[Dict[str, Any]],
    *,
    vitest_records: Optional[List[Dict[str, Any]]] = None,
    revision: str,
    run_id: str,
    run_url: str,
    run_attempt: int = 1,
) -> Dict[str, Any]:
    if not _SHA.fullmatch(revision):
        raise SnapshotError(f"revision must be a 40-character lowercase SHA, got {revision!r}")
    if type(run_attempt) is not int or run_attempt < 1:
        raise SnapshotError("run attempt must be a positive integer")
    if not str(run_id).isdigit():
        raise SnapshotError(f"run id must be a numeric workflow run id, got {run_id!r}")
    if not pytest_records or not playwright_records:
        raise SnapshotError(
            f"both reports must contain tests (pytest={len(pytest_records)}, playwright={len(playwright_records)})"
        )
    if vitest_records is not None and not vitest_records:
        raise SnapshotError("supplied Vitest report contains no tests")
    records = pytest_records + playwright_records + (vitest_records or [])
    for record in records:
        sanitize_public_record(record)
    ids = [r["test_id"] for r in records]
    if len(ids) != len(set(ids)):
        raise SnapshotError("duplicate test_id values in the reports")
    for record in records:
        record.pop("_event_key", None)
        record.pop("_authz_proof", None)
    total = len(records)
    passed = sum(r["status"] == "PASS" for r in records)
    failed = sum(r["status"] == "FAIL" for r in records)
    skipped = sum(r["status"] == "SKIPPED" for r in records)
    stamps = [r["timestamp"] for r in records if r.get("timestamp")]
    return {
        "run_id": f"RUN-CI-{run_id}-{revision[:8].upper()}" + (f"-A{run_attempt}" if run_attempt > 1 else ""),
        "total_tests": total,
        "passed_tests": passed,
        "failed_tests": failed,
        "skipped_tests": skipped,
        "pass_rate": round(passed / total * 100, 2),
        "total_duration_sec": round(sum(r["duration"] for r in records), 3),
        "timestamp": max(stamps) if stamps else datetime.now(timezone.utc).isoformat(),
        "environment": ENVIRONMENT,
        "commit_sha": revision,
        "source": {
            "runner_report_cases": total,
            "runner_event_cases": sum(bool(r.get("evidence_events_sha256")) for r in records),
            "semantic_proof_verified_cases": sum(r.get("semantic_proof_status") == "verified" for r in records),
            "semantic_proof_complete": all(r.get("semantic_proof_status") == "verified" for r in records),
            "provider": "GitHub Actions",
            "workflow_run_id": int(run_id),
            "run_attempt": run_attempt,
            "workflow_run_url": run_url,
            "tested_revision": revision,
            "backend_junit_cases": len(pytest_records),
            "playwright_cases": len(playwright_records),
            "vitest_junit_cases": len(vitest_records or []),
            "flaky_playwright_cases": sum("(flaky)" in r["actual"] for r in playwright_records),
            "evidence_method": "Generated in CI from this run's Pytest and optional Vitest JUnit XML and Playwright JSON reports; no synthetic test records.",
        },
        "records": records,
    }


def write_snapshot(snapshot: Dict[str, Any], output_dir: Path) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    sidecar_name = f"{snapshot['run_id']}.json.gz.b64"
    decoded = json.dumps(snapshot, ensure_ascii=False).encode("utf-8")
    payload = gzip.compress(decoded, mtime=0)
    encoded = base64.b64encode(payload)
    (output_dir / sidecar_name).write_bytes(encoded)
    manifest = {k: v for k, v in snapshot.items() if k != "records"}
    manifest["records_file"] = f"{EVIDENCE_DIR}/{sidecar_name}"
    manifest["records_encoding"] = "gzip+base64"
    manifest["records_sha256"] = hashlib.sha256(encoded).hexdigest()
    manifest["records_decoded_sha256"] = hashlib.sha256(decoded).hexdigest()
    manifest_path = output_dir / "latest_evidence.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return manifest_path


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--junit-xml", type=Path, required=True)
    parser.add_argument("--playwright-json", type=Path, required=True)
    parser.add_argument("--vitest-junit-xml", type=Path)
    parser.add_argument("--pytest-events", type=Path)
    parser.add_argument("--playwright-events", type=Path)
    parser.add_argument("--vitest-events", type=Path)
    parser.add_argument("--run-attempt", type=int, default=1)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--run-url", required=True)
    parser.add_argument("--previous", type=Path, help="current latest_evidence.json, to keep labels stable")
    parser.add_argument("--repo-root", type=Path, default=Path.cwd())
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args(argv)

    try:
        for path in (args.junit_xml, args.playwright_json, args.vitest_junit_xml):
            if path is None:
                continue
            if not path.is_file():
                raise SnapshotError(f"report not found: {path}")
        previous = load_previous_labels(args.previous, args.repo_root)
        common = {"revision": args.revision, "run_id": args.run_id, "previous": previous}
        pytest_records = parse_junit(args.junit_xml, **common)
        playwright_records = parse_playwright(args.playwright_json, run_url=args.run_url, **common)
        vitest_records = (
            parse_junit(args.vitest_junit_xml, runner="vitest", **common) if args.vitest_junit_xml is not None else None
        )
        attach_events(pytest_records, args.pytest_events, "pytest")
        attach_events(playwright_records, args.playwright_events, "playwright")
        if args.pytest_events is not None:
            require_runner_evidence(pytest_records)
        if args.playwright_events is not None:
            require_runner_evidence(playwright_records)
        if vitest_records is not None:
            attach_events(vitest_records, args.vitest_events, "vitest")
            if args.vitest_events is not None:
                require_runner_evidence(vitest_records)
        snapshot = build_snapshot(
            pytest_records,
            playwright_records,
            vitest_records=vitest_records,
            revision=args.revision,
            run_id=args.run_id,
            run_url=args.run_url,
            run_attempt=args.run_attempt,
        )
    except (SnapshotError, ET.ParseError, json.JSONDecodeError, KeyError) as exc:
        print(f"Test Explorer snapshot FAILED: {exc}", file=sys.stderr)
        return 1
    manifest_path = write_snapshot(snapshot, args.output_dir)
    print(
        f"Test Explorer snapshot {snapshot['run_id']}: {snapshot['passed_tests']}/{snapshot['total_tests']} passed, "
        f"{snapshot['failed_tests']} failed, {snapshot['skipped_tests']} skipped -> {manifest_path}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
