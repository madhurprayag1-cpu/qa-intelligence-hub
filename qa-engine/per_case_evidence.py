"""Verify native per-case report evidence, not the semantic correctness of an oracle."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path


class EvidenceError(ValueError):
    """A report or its provenance does not establish a complete pass."""


def require(condition: bool, message: str) -> None:
    if not condition:
        raise EvidenceError(message)


def count(value: object) -> int:
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]+", value):
        return int(value)
    raise EvidenceError("Missing or invalid nonnegative report count")


def duration(value: object) -> float:
    require(type(value) in (int, float, str), "Missing duration")
    try:
        seconds = float(value)  # type: ignore[arg-type]
    except (ValueError, TypeError, OverflowError) as exc:
        raise EvidenceError("Invalid duration") from exc
    require(math.isfinite(seconds) and seconds >= 0, "Invalid duration")
    return seconds


def label(value: object) -> str:
    require(isinstance(value, str) and bool(value.strip()), "Missing case identity")
    return str(value)


def unique_json_pairs(pairs):
    output = {}
    for key, value in pairs:
        require(key not in output, "Duplicate JSON field")
        output[key] = value
    return output


def read_json(raw: bytes):
    return json.loads(raw, object_pairs_hook=unique_json_pairs)


def parse_junit(raw: bytes, *, passed_subtests: int = 0) -> list[dict]:
    require(b"<!DOCTYPE" not in raw.upper() and b"<!ENTITY" not in raw.upper(), "XML declarations not supported")
    root = ET.fromstring(raw)
    require(root.tag in ("testsuite", "testsuites"), "Invalid JUnit root")
    cases = []
    if passed_subtests:
        require(len(list(root.iter("testsuite"))) == 1, "Ambiguous subtest count across suites")

    def visit(suite) -> int:
        require(suite.tag in ("testsuite", "testsuites"), "Invalid suite")
        children = 0
        for child in suite:
            if child.tag == "testsuite":
                children += visit(child)
            elif child.tag == "testcase":
                require(suite.tag == "testsuite", "Case outside suite")
                identity = [label(child.get("classname")), label(child.get("name"))]
                require(
                    all(node.tag in ("properties", "system-out", "system-err") for node in child),
                    "JUnit nonpassing or unknown case status",
                )
                cases.append({"identity": identity, "status": "PASS", "duration_seconds": duration(child.get("time"))})
                children += 1
            elif child.tag not in ("properties", "system-out", "system-err"):
                raise EvidenceError("Unknown suite element")
        if suite.tag == "testsuite" or "tests" in suite.attrib:
            require(
                count(suite.get("tests")) == children + passed_subtests,
                "JUnit suite count disagrees with actual cases and recorded subtests",
            )
        for key in ("errors", "failures", "skipped", "disabled"):
            if key in suite.attrib:
                require(count(suite.get(key)) == 0, "JUnit reports nonpassing cases")
        return children

    visit(root)
    return cases


def parse_playwright(raw: bytes, project: str | None) -> list[dict]:
    report = read_json(raw)
    require(isinstance(report, dict), "Invalid Playwright report")
    require(report.get("errors") == [], "Playwright global error or missing errors field")
    cases = []

    def visit(suite, parents: list[str]) -> None:
        require(isinstance(suite, dict), "Invalid Playwright suite")
        names = [*parents, label(suite.get("title"))]
        for spec in suite.get("specs", []):
            require(isinstance(spec, dict), "Invalid Playwright spec")
            file = label(spec.get("file") or suite.get("file"))
            spec_id = label(spec.get("id"))
            spec_title = label(spec.get("title"))
            require(spec.get("ok") is True, "Playwright spec is not OK")
            tests = spec.get("tests")
            require(isinstance(tests, list) and bool(tests), "Playwright spec has no tests")
            for test in tests:
                require(isinstance(test, dict), "Invalid Playwright test")
                actual_project = label(test.get("projectName"))
                require(project is None or project == actual_project, "Unexpected browser project")
                require(
                    test.get("status") == "expected" and test.get("expectedStatus") == "passed",
                    "Playwright expected failure, skipped, flaky, or unexpected",
                )
                results = test.get("results")
                require(isinstance(results, list) and len(results) == 1, "Missing execution result or retries")
                result = results[0]
                require(
                    isinstance(result, dict)
                    and result.get("status") == "passed"
                    and type(result.get("retry")) is int
                    and result["retry"] == 0
                    and not result.get("error")
                    and not result.get("errors"),
                    "Playwright attempt did not pass",
                )
                cases.append(
                    {
                        "identity": [file, actual_project, spec_id, *names, spec_title],
                        "status": "PASS",
                        "duration_seconds": duration(result.get("duration")) / 1000,
                    }
                )
        for child in suite.get("suites", []):
            visit(child, names)

    require(isinstance(report.get("suites"), list), "Missing Playwright suites")
    for suite in report["suites"]:
        visit(suite, [])
    stats = report.get("stats")
    require(isinstance(stats, dict), "Missing Playwright statistics")
    require(count(stats.get("expected")) == len(cases), "Playwright summary disagrees with actual cases")
    for key in ("unexpected", "flaky", "skipped"):
        require(count(stats.get(key)) == 0, "Playwright reports nonpassing cases")
    return cases


def attach_execution_events(cases: list[dict], raw: bytes, runner: str) -> None:
    """Correlate actual runner events to each report case; not semantic operand verification."""
    event_cases = {}
    if runner == "pytest":
        events = [read_json(line) for line in raw.splitlines() if line]
        require(
            bool(events) and events[-1].get("event") == "session_finish" and events[-1].get("exitstatus") == 0,
            "Missing successful pytest session evidence",
        )
        require([e.get("sequence") for e in events] == list(range(1, len(events) + 1)), "Invalid event sequence")
        stage_count = 0
        for event in events:
            if event.get("event") not in {"stage", "subtest"}:
                continue
            stage_count += 1
            key = tuple(event.get("junit_identity", []))
            require(len(key) == 2 and all(isinstance(x, str) and x for x in key), "Missing pytest event identity")
            require(event.get("outcome") == "passed" and not event.get("expected_failure"), "Nonpassing pytest event")
            group = event_cases.setdefault(key, [])
            group.append(event)
        require(events[-1].get("stage_reports") == stage_count, "Pytest event count mismatch")
        for case in cases:
            group = event_cases.get(tuple(case["identity"]), [])
            require(
                sorted(e.get("stage") for e in group if e.get("event") == "stage") == ["call", "setup", "teardown"],
                "Missing, duplicate or incomplete pytest stage",
            )
            call = next(e for e in group if e.get("event") == "stage" and e.get("stage") == "call")
            require(
                isinstance(call.get("source"), dict)
                and bool(call["source"].get("path"))
                and type(call["source"].get("line")) is int
                and call["source"]["line"] > 0,
                "Missing pytest source path or line",
            )
            case["execution_evidence"] = {
                "source": call["source"],
                "stage_reports": 3,
                "subtest_reports": sum(e.get("event") == "subtest" for e in group),
                "assertion_pass_events": sum(count(e.get("assertion_pass_events_since_previous_stage")) for e in group),
                "level": "pytest_execution_events",
            }
        expected = {tuple(case["identity"]) for case in cases}
    else:
        document = read_json(raw)
        require(isinstance(document, dict) and isinstance(document.get("cases"), list), "Missing runner event cases")
        if runner == "playwright":
            require(
                document.get("schema_version") == 1 and document.get("evidence_level") == "playwright_step_events",
                "Unexpected Playwright event schema",
            )
            for event in document["cases"]:
                key = (label(event.get("test_id")), label(event.get("project")))
                require(key not in event_cases, "Duplicate Playwright attempt event")
                require(
                    event.get("status") == "passed" and event.get("retry") == 0 and event.get("error_count") == 0,
                    "Nonpassing browser event",
                )
                require(isinstance(event.get("steps"), list) and bool(event["steps"]), "Missing executed browser steps")
                require(
                    isinstance(event.get("source"), dict)
                    and bool(event["source"].get("file"))
                    and type(event["source"].get("line")) is int
                    and event["source"]["line"] > 0,
                    "Missing browser source",
                )
                event_cases[key] = event
            for case in cases:
                key = (case["identity"][2], case["identity"][1])
                event = event_cases.get(key)
                require(isinstance(event, dict), "Unmatched browser execution event")
                require(
                    duration(event.get("duration_ms")) / 1000 == case["duration_seconds"], "Browser duration mismatch"
                )
                case["execution_evidence"] = {
                    "source": event["source"],
                    "steps": len(event["steps"]),
                    "assertion_steps": sum(step.get("category") == "expect" for step in event["steps"]),
                    "level": "playwright_step_events",
                }
            expected = {(case["identity"][2], case["identity"][1]) for case in cases}
        else:
            require(
                document.get("schemaVersion") == 1
                and document.get("runner") == "vitest"
                and document.get("unhandledErrorCount") == 0,
                "Invalid Vitest event schema",
            )
            for event in document["cases"]:
                key = (label(event.get("classname")), label(event.get("name")))
                require(key not in event_cases, "Duplicate Vitest event")
                require(
                    event.get("status") == "passed"
                    and event.get("runnerStatus") == "passed"
                    and event.get("expectedFailure") is False,
                    "Nonpassing Vitest event",
                )
                attempts = event.get("attempts")
                require(
                    isinstance(attempts, list)
                    and len(attempts) == 1
                    and attempts[0].get("state") == "passed"
                    and attempts[0].get("retryIndex") == 0
                    and attempts[0].get("repeatIndex") == 0,
                    "Missing or nonpassing Vitest attempt",
                )
                require(
                    bool(event.get("file"))
                    and event.get("proofKind") == "vitest_runner_result"
                    and type(event.get("line")) is int
                    and event["line"] > 0,
                    "Missing Vitest source",
                )
                event_cases[key] = event
            for case in cases:
                event = event_cases.get(tuple(case["identity"]))
                require(isinstance(event, dict), "Unmatched Vitest event")
                case["execution_evidence"] = {
                    "source": {"path": event["file"], "line": event.get("line")},
                    "attempts": 1,
                    "assertion_operands": "not_recorded",
                    "level": "vitest_runner_events",
                }
            expected = {tuple(case["identity"]) for case in cases}
    require(set(event_cases) == expected, "Unexpected or missing runner event identities")


def make_manifest(
    raw: bytes,
    *,
    runner: str,
    revision: str,
    run_id: str,
    run_attempt: str,
    job: str,
    project: str | None = None,
    events: bytes | None = None,
) -> dict:
    require(re.fullmatch(r"[a-f0-9]{40}", revision) is not None, "Invalid revision")
    require(
        re.fullmatch(r"[1-9][0-9]*", run_id) is not None and re.fullmatch(r"[1-9][0-9]*", run_attempt) is not None,
        "Invalid native run identity",
    )
    require(re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", job) is not None, "Invalid native job identity")
    require(runner in ("pytest", "vitest", "playwright"), "Unknown runner")
    require(runner == "playwright" or project is None, "Project allowed only for Playwright")
    subtests = 0
    if runner == "pytest" and events is not None:
        subtests = sum(
            event.get("event") == "subtest" and event.get("outcome") == "passed"
            for event in (read_json(line) for line in events.splitlines() if line)
        )
    cases = parse_playwright(raw, project) if runner == "playwright" else parse_junit(raw, passed_subtests=subtests)
    require(bool(cases), "Report contains no cases")
    ids = [tuple(case["identity"]) for case in cases]
    require(len(set(ids)) == len(ids), "Duplicate case identity")
    if events is not None:
        attach_execution_events(cases, events, runner)
    return {
        "schema_version": 1,
        "evidence_level": "correlated_runner_events" if events is not None else "runner_report",
        "events_sha256": hashlib.sha256(events).hexdigest() if events is not None else None,
        "runner": runner,
        "revision": revision,
        "run_id": run_id,
        "run_attempt": run_attempt,
        "job": job,
        "project": project,
        "report_sha256": hashlib.sha256(raw).hexdigest(),
        "passed": len(cases),
        "recorded_subtests": subtests,
        "cases": sorted(cases, key=lambda case: case["identity"]),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("build", "verify"))
    parser.add_argument("--runner", choices=("pytest", "vitest", "playwright"), required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--events", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--run-attempt", required=True)
    parser.add_argument("--job", required=True)
    parser.add_argument("--project")
    args = parser.parse_args(argv)
    try:
        observed = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
        require(observed == args.revision, "Checkout revision differs from expected revision")
        require(
            args.report.stat().st_size <= 100_000_000 and args.events.stat().st_size <= 200_000_000,
            "Oversized evidence",
        )
        require(args.manifest.resolve() != args.report.resolve(), "Manifest and report must be separate")
        expected = make_manifest(
            args.report.read_bytes(),
            runner=args.runner,
            revision=args.revision,
            run_id=args.run_id,
            run_attempt=args.run_attempt,
            job=args.job,
            project=args.project,
            events=args.events.read_bytes(),
        )
        if args.mode == "build":
            args.manifest.write_text(
                json.dumps(expected, sort_keys=True, separators=(",", ":")) + "\n", encoding="utf-8"
            )
        else:
            require(args.manifest.stat().st_size <= 100_000_000, "Oversized manifest")
            observed_manifest = read_json(args.manifest.read_bytes())
            require(
                json.dumps(observed_manifest, sort_keys=True, separators=(",", ":"))
                == json.dumps(expected, sort_keys=True, separators=(",", ":")),
                "Manifest/report/provenance mismatch",
            )
        print(f"Verified {expected['passed']} {args.runner} case reports at {args.revision}, job {args.job}.")
        return 0
    except EvidenceError as exc:
        # Fixed verifier messages, never raw runner values.
        print(f"Per-case evidence blocked: {exc}")
        return 1
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        ET.ParseError,
        subprocess.CalledProcessError,
    ) as exc:
        print(f"Per-case evidence blocked: {type(exc).__name__}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
