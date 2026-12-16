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
import json
import re
import sys
import xml.etree.ElementTree as ET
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


def _labels(prev: Dict[str, Any], path: str, feature: str) -> Dict[str, Any]:
    return {
        "domain": prev.get("domain") or classify_domain(path),
        "feature": prev.get("feature") or feature,
        "layer": prev.get("layer"),
        "defect_id": prev.get("defect_id"),
    }


def parse_junit(
    xml_path: Path, *, revision: str, run_id: str, previous: Dict[str, Dict[str, Any]]
) -> List[Dict[str, Any]]:
    root = ET.parse(xml_path).getroot()
    suite_ts = next((s.get("timestamp") for s in root.iter("testsuite") if s.get("timestamp")), None)
    records = []
    for case in root.iter("testcase"):
        classname, name = case.get("classname", ""), case.get("name", "")
        test_id = f"pytest::{classname}::{name}"
        failure = case.find("failure")
        if failure is None:
            failure = case.find("error")
        skipped = case.find("skipped")
        if failure is not None:
            status, actual = "FAIL", "pytest reported failure"
            reason = (failure.get("message") or failure.text or "Assertion failed")[:500]
        elif skipped is not None:
            status, actual, reason = "SKIPPED", "Test skipped", skipped.get("message")
        else:
            status, actual, reason = "PASS", "Test passed", None
        duration = round(float(case.get("time") or 0.0), 3)
        feature = name.split("[")[0].removeprefix("test_").replace("_", " ").title()
        labels = _labels(previous.get(test_id, {}), classname, feature)
        records.append(
            {
                "test_id": test_id,
                "domain": labels["domain"],
                "feature": labels["feature"],
                "layer": labels["layer"] or classify_layer(classname),
                "status": status,
                "expected": "Test completes with all assertions passing",
                "actual": actual,
                "duration": duration,
                "environment": ENVIRONMENT,
                "timestamp": suite_ts,
                "agent": "GitHubActions-Pytest",
                "evidence": (
                    f"GitHub Actions CI run #{run_id}; JUnit XML testcase {classname}::{name}; "
                    f"duration {duration}s; source revision {revision}"
                ),
                "failure_reason": reason,
                "defect_id": labels["defect_id"],
                "commit_sha": revision,
            }
        )
    return records


_PW_STATUS = {"expected": "PASS", "flaky": "PASS", "skipped": "SKIPPED", "unexpected": "FAIL"}


def parse_playwright(
    json_path: Path, *, revision: str, run_id: str, run_url: str, previous: Dict[str, Dict[str, Any]]
) -> List[Dict[str, Any]]:
    report = json.loads(json_path.read_text(encoding="utf-8"))
    records: List[Dict[str, Any]] = []

    def visit(suite: Dict[str, Any], file_name: str) -> None:
        file_name = suite.get("file") or file_name
        for spec in suite.get("specs", []):
            spec_file = (spec.get("file") or file_name).split("/")[-1]
            title = spec.get("title", "")
            test_id = f"playwright::{spec_file}:{spec.get('line')}::{title}"
            for test in spec.get("tests", []):
                results = test.get("results") or [{}]
                final = results[-1]
                raw = test.get("status", "unexpected")
                status = _PW_STATUS.get(raw, "FAIL")
                if raw == "flaky":
                    actual = (
                        f"Playwright passed after {len(results) - 1} retr{'y' if len(results) == 2 else 'ies'} (flaky)"
                    )
                else:
                    actual = {"PASS": "Playwright reported passed", "SKIPPED": "Playwright reported skipped"}.get(
                        status, "Playwright reported failure"
                    )
                error = (final.get("error") or {}).get("message")
                labels = _labels(previous.get(test_id, {}), spec_file, title)
                records.append(
                    {
                        "test_id": test_id,
                        "domain": labels["domain"],
                        "feature": labels["feature"],
                        "layer": "UI_E2E",
                        "status": status,
                        "expected": "Browser scenario completes with expected assertions passing",
                        "actual": actual,
                        "duration": round((final.get("duration") or 0) / 1000.0, 3),
                        "environment": ENVIRONMENT,
                        "timestamp": final.get("startTime"),
                        "agent": "GitHubActions-Playwright",
                        "evidence": (
                            f"GitHub Actions CI run #{run_id}; Playwright {spec_file}:{spec.get('line')} — {title}; "
                            f"result={raw}; source revision {revision}; {run_url}"
                        ),
                        "failure_reason": None if status != "FAIL" else (error or "Playwright reported failure")[:500],
                        "defect_id": labels["defect_id"],
                        "commit_sha": revision,
                    }
                )
        for child in suite.get("suites", []):
            visit(child, file_name)

    for suite in report.get("suites", []):
        visit(suite, "")
    return records


def build_snapshot(
    pytest_records: List[Dict[str, Any]],
    playwright_records: List[Dict[str, Any]],
    *,
    revision: str,
    run_id: str,
    run_url: str,
) -> Dict[str, Any]:
    if not _SHA.fullmatch(revision):
        raise SnapshotError(f"revision must be a 40-character lowercase SHA, got {revision!r}")
    if not str(run_id).isdigit():
        raise SnapshotError(f"run id must be a numeric workflow run id, got {run_id!r}")
    if not pytest_records or not playwright_records:
        raise SnapshotError(
            f"both reports must contain tests (pytest={len(pytest_records)}, playwright={len(playwright_records)})"
        )
    records = pytest_records + playwright_records
    ids = [r["test_id"] for r in records]
    if len(ids) != len(set(ids)):
        raise SnapshotError("duplicate test_id values in the reports")
    total = len(records)
    passed = sum(r["status"] == "PASS" for r in records)
    failed = sum(r["status"] == "FAIL" for r in records)
    skipped = sum(r["status"] == "SKIPPED" for r in records)
    stamps = [r["timestamp"] for r in records if r.get("timestamp")]
    return {
        "run_id": f"RUN-CI-{run_id}-{revision[:8].upper()}",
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
            "provider": "GitHub Actions",
            "workflow_run_id": int(run_id),
            "workflow_run_url": run_url,
            "tested_revision": revision,
            "backend_junit_cases": len(pytest_records),
            "playwright_cases": len(playwright_records),
            "flaky_playwright_cases": sum("(flaky)" in r["actual"] for r in playwright_records),
            "evidence_method": "Generated in CI from this run's JUnit XML and Playwright JSON reports; no synthetic test records.",
        },
        "records": records,
    }


def write_snapshot(snapshot: Dict[str, Any], output_dir: Path) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    sidecar_name = f"{snapshot['run_id']}.json.gz.b64"
    payload = gzip.compress(json.dumps(snapshot, ensure_ascii=False).encode("utf-8"), mtime=0)
    (output_dir / sidecar_name).write_text(base64.b64encode(payload).decode("ascii"), encoding="utf-8")
    manifest = {k: v for k, v in snapshot.items() if k != "records"}
    manifest["records_file"] = f"{EVIDENCE_DIR}/{sidecar_name}"
    manifest["records_encoding"] = "gzip+base64"
    manifest_path = output_dir / "latest_evidence.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return manifest_path


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--junit-xml", type=Path, required=True)
    parser.add_argument("--playwright-json", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--run-url", required=True)
    parser.add_argument("--previous", type=Path, help="current latest_evidence.json, to keep labels stable")
    parser.add_argument("--repo-root", type=Path, default=Path.cwd())
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args(argv)

    try:
        for path in (args.junit_xml, args.playwright_json):
            if not path.is_file():
                raise SnapshotError(f"report not found: {path}")
        previous = load_previous_labels(args.previous, args.repo_root)
        common = {"revision": args.revision, "run_id": args.run_id, "previous": previous}
        snapshot = build_snapshot(
            parse_junit(args.junit_xml, **common),
            parse_playwright(args.playwright_json, run_url=args.run_url, **common),
            revision=args.revision,
            run_id=args.run_id,
            run_url=args.run_url,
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
