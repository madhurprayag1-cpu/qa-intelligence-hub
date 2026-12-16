"""Automatic CI failure triage: cluster failing tests and suggest a category.

Reads one CI run's pytest JUnit XML and Playwright JSON report, then:

1. collects every failed test with its error message, stack and attachments;
2. groups failures that share a *normalized error signature* (error type +
   message with volatile values removed + the product-code frame that raised
   it), so one broken endpoint that fails twelve tests shows up once;
3. suggests a category for each cluster using the classes in
   docs/GOVERNANCE.md, "Failure analysis and root cause": product,
   automation, data, environment, timing or inconclusive;
4. links the evidence: Playwright trace/screenshot paths inside the run's
   ``ci-evidence-e2e`` artifact, request IDs found in the error text, and the
   run URL.

The category is a deterministic, rule-based *hint* with the rule that fired
and a confidence. It is not a root cause: the failure-analysis policy requires
evidence and reproduction before a verdict. No AI provider is called.

The report is informational. ``main`` always exits 0 so triage can never fail
or block a build; problems reading a report are listed in the output instead.

Usage (see the ``checkpoint`` job in ``.github/workflows/ci.yml``)::

    python qa-engine/failure_triage.py \\
        --junit-xml pytest-report.xml --playwright-json playwright-report.json \\
        --run-url <run URL> --revision <SHA> \\
        --output-markdown triage.md --output-json triage.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

CATEGORIES = ("product", "automation", "data", "environment", "timing", "inconclusive")
MAX_TESTS_LISTED = 5
MAX_EVIDENCE_LINKS = 3
SIGNATURE_MAX_LEN = 160
# Paths (relative to the repo root) holding code under test. An exception
# raised from these is evidence about the product, not the test.
PRODUCT_PATHS = ("backend/app/", "api/", "ai-engine/", "qa-engine/", "domains/", "frontend/src/")
TEST_PATHS = ("tests/", "backend/tests/", "conftest.py")
E2E_ARTIFACT = "ci-evidence-e2e"


# --------------------------------------------------------------------------- #
# Failure records
# --------------------------------------------------------------------------- #
@dataclass
class Failure:
    test_id: str
    source: str  # "pytest" | "playwright"
    message: str
    details: str = ""
    attachments: List[Dict[str, str]] = field(default_factory=list)
    retries: int = 0


_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def _clean(text: Optional[str]) -> str:
    return _ANSI.sub("", text or "").strip()


def junit_failures(xml_path: Path) -> List[Failure]:
    """Failed or errored test cases from a pytest JUnit XML report."""
    root = ET.parse(xml_path).getroot()
    failures = []
    for case in root.iter("testcase"):
        node = case.find("failure")
        if node is None:
            node = case.find("error")
        if node is None:
            continue
        test_id = f"pytest::{case.get('classname', '')}::{case.get('name', '')}"
        failures.append(
            Failure(test_id, "pytest", _clean(node.get("message")) or _clean(node.text)[:500], _clean(node.text))
        )
    return failures


def playwright_failures(report: Dict[str, Any]) -> List[Failure]:
    """Tests Playwright reported as failed after all retries ("unexpected").

    Ids follow ``flaky_tests.playwright_test_id`` (spec path + title path, no
    line number) so triage and flaky-test history name tests the same way.
    """
    failures: List[Failure] = []

    def visit(suite: Dict[str, Any], file_name: str, titles: List[str]) -> None:
        file_name = suite.get("file") or file_name
        own = suite.get("title", "")
        path = titles + ([own] if own and own != file_name else [])
        for spec in suite.get("specs", []):
            spec_file = (spec.get("file") or file_name).replace("\\", "/").removeprefix("./")
            for test in spec.get("tests", []):
                if test.get("status") != "unexpected":
                    continue
                parts = path + [spec.get("title", "")]
                if test.get("projectName"):
                    parts = [f"[{test['projectName']}]"] + parts
                results = test.get("results") or [{}]
                error = _final_error(results)
                failures.append(
                    Failure(
                        test_id=f"playwright::{spec_file}::{' > '.join(p for p in parts if p)}",
                        source="playwright",
                        message=_clean(error.get("message")),
                        details=_clean(error.get("stack")),
                        attachments=[a for r in results for a in _attachments(r)],
                        retries=max(len(results) - 1, 0),
                    )
                )
        for child in suite.get("suites", []):
            visit(child, file_name, path)

    for suite in report.get("suites", []):
        visit(suite, "", [])
    return failures


def _final_error(results: List[Dict[str, Any]]) -> Dict[str, Any]:
    for result in reversed(results):
        if result.get("error"):
            return result["error"]
        if result.get("errors"):
            return result["errors"][0]
    return {}


def _attachments(result: Dict[str, Any]) -> Iterable[Dict[str, str]]:
    for item in result.get("attachments") or []:
        path = item.get("path")
        if item.get("name") in ("trace", "screenshot", "video") and path:
            yield {"name": item["name"], "path": _artifact_relative(path)}


def _artifact_relative(path: str) -> str:
    """Path inside the uploaded test-results artifact, without runner prefixes."""
    path = path.replace("\\", "/")
    marker = "test-results/"
    return path[path.index(marker) + len(marker) :] if marker in path else path.rsplit("/", 1)[-1]


# --------------------------------------------------------------------------- #
# Signatures
# --------------------------------------------------------------------------- #
_ERROR_TYPE = re.compile(r"^(?:E\s+)?([A-Za-z_][\w.]*(?:Error|Exception|Exit|Failure|Violation|Warning))\b:?")
_VOLATILE = (
    (re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I), "<UUID>"),
    (re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?"), "<TS>"),
    (re.compile(r"0x[0-9a-f]+", re.I), "<ADDR>"),
    (re.compile(r"\b[0-9a-f]{16,}\b", re.I), "<HEX>"),
    (re.compile(r"(?:/[\w.@-]+)+/([\w.-]+\.\w+)(?::\d+)+"), r"\1"),  # absolute path:line:col -> file name
    # Long numbers are ids, ports, timeouts or amounts that vary between
    # runs; up to 3 digits (status codes, counts) usually carry the meaning.
    (re.compile(r"\b\d+\.\d+\b"), "<N>"),
    (re.compile(r"\b\d{4,}\b"), "<N>"),
    (re.compile(r"\s+"), " "),
)


def normalize_message(message: str) -> str:
    """First meaningful line of an error with run-specific values removed."""
    lines = [ln.strip() for ln in _clean(message).splitlines() if ln.strip()]
    text = lines[0] if lines else ""
    for pattern, replacement in _VOLATILE:
        text = pattern.sub(replacement, text)
    return text.strip()[:SIGNATURE_MAX_LEN]


def error_type(failure: Failure) -> str:
    for text in (failure.message, failure.details):
        for line in _clean(text).splitlines():
            match = _ERROR_TYPE.match(line.strip())
            if match:
                return match.group(1).rsplit(".", 1)[-1]
    if "expect(" in failure.message:
        return "ExpectationFailed"
    return "AssertionError" if failure.message.lstrip().startswith("assert ") else "Error"


_PY_FRAME = re.compile(r"^([\w./\\-]+\.py):\d+:", re.M)
_TS_FRAME = re.compile(r"at (?:.*\()?([^\s()]+\.[jt]sx?):\d+:\d+\)?", re.M)


def _repo_path(path: str) -> str:
    """Strip the checkout prefix: the earliest known repository root wins, so
    ``tests/api/x.py`` stays a test path rather than matching ``api/``."""
    path = path.replace("\\", "/")
    starts = [
        i for root in PRODUCT_PATHS + TEST_PATHS for i in [path.find(root)] if i == 0 or (i > 0 and path[i - 1] == "/")
    ]
    return path[min(starts) :] if starts else path


def origin_frame(failure: Failure) -> Optional[str]:
    """Innermost repository frame in the stack: where the error was raised."""
    pattern = _PY_FRAME if failure.source == "pytest" else _TS_FRAME
    frames = [_repo_path(m.group(1)) for m in pattern.finditer(failure.details)]
    # Keep repository frames only: library and interpreter frames say where
    # an error surfaced, not which of our components raised it.
    frames = [
        f
        for f in frames
        if f.startswith(PRODUCT_PATHS + TEST_PATHS) and "site-packages" not in f and "node_modules" not in f
    ]
    if not frames:
        return None
    # Pytest prints outermost first; V8 stacks print innermost first.
    return frames[-1] if failure.source == "pytest" else frames[0]


def is_product_frame(frame: Optional[str]) -> bool:
    return bool(frame) and frame.startswith(PRODUCT_PATHS)


def is_test_frame(frame: Optional[str]) -> bool:
    return bool(frame) and (frame.startswith(TEST_PATHS) or "/tests/" in frame or ".spec." in frame)


def signature(failure: Failure) -> str:
    """Cluster key. Test-code frames are left out on purpose: the same product
    bug fails different tests at different assertion lines."""
    frame = origin_frame(failure)
    kind = error_type(failure)
    # "sqlalchemy.exc.IntegrityError: x" -> "x"; the type is already a part.
    message = re.sub(rf"^[\w.]*{re.escape(kind)}:\s*", "", normalize_message(failure.message or failure.details))
    parts = [kind, message]
    if is_product_frame(frame):
        parts.append(frame)
    return " | ".join(p for p in parts if p)


# --------------------------------------------------------------------------- #
# Classification
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Rule:
    name: str
    category: str
    confidence: str
    pattern: re.Pattern


def _rule(name: str, category: str, confidence: str, regex: str) -> Rule:
    return Rule(name, category, confidence, re.compile(regex, re.I))


# Ordered: the first match wins. Specific infrastructure and data errors come
# before generic assertions because they explain the assertion that follows.
RULES: Tuple[Rule, ...] = (
    _rule(
        "service-unreachable",
        "environment",
        "high",
        r"\bECONNREFUSED\b|connection refused|\bECONNRESET\b|connection reset|could not connect to server|"
        r"getaddrinfo|\bENOTFOUND\b|Name or service not known|net::ERR_[A-Z_]+|socket hang up",
    ),
    _rule(
        "dependency-unavailable",
        "environment",
        "high",
        r"Bad Gateway|Service Unavailable|"
        r"Executable doesn't exist|browserType\.launch|No space left on device|MemoryError|Too many open files",
    ),
    _rule(
        "database-operational",
        "environment",
        "medium",
        r"OperationalError|server closed the connection|relation \"?[\w.]+\"? does not exist|no such table",
    ),
    _rule(
        "data-constraint",
        "data",
        "high",
        r"IntegrityError|UniqueViolation|duplicate key value|ForeignKeyViolation|violates (?:foreign key|"
        r"not-null|unique|check) constraint|NotNullViolation",
    ),
    _rule(
        "data-missing",
        "data",
        "medium",
        r"NoResultFound|MultipleResultsFound|DoesNotExist|seed(?:ed)? data|fixture data|no rows? (?:returned|found)",
    ),
    _rule(
        "race-or-lock",
        "timing",
        "medium",
        r"deadlock detected|SerializationFailure|could not obtain lock|lock timeout|race condition|"
        r"Target (?:page, context or browser|closed)|has been closed",
    ),
    _rule("locator-ambiguous", "automation", "high", r"strict mode violation|resolved to \d+ elements"),
    _rule(
        "test-code-error",
        "automation",
        "high",
        r"fixture '[\w-]+' not found|ModuleNotFoundError|ImportError|SyntaxError|IndentationError|"
        r"NameError|missing \d+ required positional argument|ReferenceError|is not a function",
    ),
    _rule(
        "locator-timeout", "automation", "low", r"waiting for (?:locator|get_by|getBy|selector)|locator\.\w+: Timeout"
    ),
    _rule("test-timeout", "timing", "low", r"Test timeout of \S+ exceeded|Timeout \S+ exceeded|TimeoutError"),
    _rule("server-error", "product", "medium", r"\b500\b|Internal Server Error"),
    _rule(
        "assertion-mismatch",
        "product",
        "medium",
        r"AssertionError|^assert |Expected[:\s].*Received|expect\(.*\)\.to|ExpectationFailed",
    ),
)


@dataclass
class Classification:
    category: str
    rule: str
    confidence: str


def classify(failure: Failure) -> Classification:
    frame = origin_frame(failure)
    text = f"{error_type(failure)}: {failure.message}\n{failure.details}"
    for rule in RULES:
        if rule.pattern.search(text):
            return Classification(rule.category, rule.name, rule.confidence)
    if is_product_frame(frame):
        return Classification("product", "raised-in-product-code", "medium")
    if is_test_frame(frame):
        return Classification("automation", "raised-in-test-code", "low")
    return Classification("inconclusive", "no-rule-matched", "low")


# --------------------------------------------------------------------------- #
# Clustering and report
# --------------------------------------------------------------------------- #
_REQUEST_ID = re.compile(r"(?:x-request-id|x-correlation-id|request[_ -]id)[\"']?\s*[:=]\s*[\"']?([\w-]{8,64})", re.I)


def request_ids(failure: Failure) -> List[str]:
    return sorted(set(_REQUEST_ID.findall(f"{failure.message}\n{failure.details}")))


def cluster_failures(
    failures: List[Failure], flaky_ids: Iterable[str] = (), flaky_now_ids: Iterable[str] = ()
) -> List[Dict[str, Any]]:
    """``flaky_ids``: tests with any flaky history (marked only).
    ``flaky_now_ids``: tests that flaked on this run's revision; only these
    downgrade a cluster, so older history cannot mask a new regression."""
    flaky = set(flaky_ids) | set(flaky_now_ids)
    flaky_now = set(flaky_now_ids)
    groups: Dict[str, List[Failure]] = {}
    for failure in failures:
        groups.setdefault(signature(failure), []).append(failure)
    clusters = []
    for sig, members in groups.items():
        verdicts = [classify(f) for f in members]
        # Members share a signature, so they normally share a verdict; take
        # the most common one and keep it deterministic on ties.
        best = max(
            sorted({(v.category, v.rule, v.confidence) for v in verdicts}),
            key=lambda v: sum((c.category, c.rule, c.confidence) == v for c in verdicts),
        )
        category, rule, confidence = best
        known_flaky = sorted(f.test_id for f in members if f.test_id in flaky)
        flaky_this_revision = sorted(f.test_id for f in members if f.test_id in flaky_now)
        if flaky_this_revision and category != "environment":
            # The same test passed and failed on this revision: weak evidence of
            # a timing problem, not proof of a new product defect. History from
            # other revisions only marks the cluster; it never changes it.
            category, rule, confidence = "timing", f"{rule}+flaky-this-revision", "low"
        evidence = [a for f in members for a in f.attachments if a["name"] == "trace"]
        evidence += [a for f in members for a in f.attachments if a["name"] != "trace"]
        clusters.append(
            {
                "id": "FC-" + hashlib.sha1(sig.encode("utf-8")).hexdigest()[:8],
                "signature": sig,
                "category": category,
                "rule": rule,
                "confidence": confidence,
                "count": len(members),
                "sources": sorted({f.source for f in members}),
                "origin_frame": origin_frame(members[0]),
                "tests": sorted(f.test_id for f in members),
                "known_flaky_tests": known_flaky,
                "flaky_this_revision": flaky_this_revision,
                "retried": any(f.retries for f in members),
                "request_ids": sorted({r for f in members for r in request_ids(f)}),
                "evidence": evidence[:MAX_EVIDENCE_LINKS],
                "sample_message": (members[0].message or members[0].details)[:500],
            }
        )
    return sorted(clusters, key=lambda c: (-c["count"], CATEGORIES.index(c["category"]), c["id"]))


def _flaky_entries(path: Optional[Path]) -> List[Dict[str, Any]]:
    if path is None or not path.is_file():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    return [t for t in data.get("flaky_tests", []) if isinstance(t, dict) and "test_id" in t]


def load_flaky_ids(path: Optional[Path]) -> List[str]:
    """Flaky test ids from ``flaky_tests.py report --output-json`` if present."""
    return [t["test_id"] for t in _flaky_entries(path)]


def load_flaky_on_revision(path: Optional[Path], revision: str) -> List[str]:
    """Ids of tests that passed and failed on ``revision`` (``flipped_revisions``)."""
    if not revision:
        return []
    return [t["test_id"] for t in _flaky_entries(path) if revision in (t.get("flipped_revisions") or [])]


def build_report(
    failures: List[Failure],
    *,
    revision: str = "",
    run_url: str = "",
    flaky_ids: Iterable[str] = (),
    flaky_now_ids: Iterable[str] = (),
    warnings: Optional[List[str]] = None,
) -> Dict[str, Any]:
    clusters = cluster_failures(failures, flaky_ids, flaky_now_ids)
    by_category = {c: sum(x["count"] for x in clusters if x["category"] == c) for c in CATEGORIES}
    return {
        "revision": revision,
        "run_url": run_url,
        "failed_tests": len(failures),
        "clusters": clusters,
        "by_category": {k: v for k, v in by_category.items() if v},
        "warnings": warnings or [],
        "method": "Rule-based signature clustering; categories are hints, not root causes (docs/GOVERNANCE.md, failure analysis).",
    }


def _md(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ").replace("`", "'")


def report_markdown(report: Dict[str, Any]) -> str:
    lines = ["### CI failure triage", ""]
    for warning in report["warnings"]:
        lines.append(f"> Warning: {_md(warning)}")
    if report["warnings"]:
        lines.append("")
    if not report["failed_tests"]:
        lines.append("No failed tests in this run's reports.")
        return "\n".join(lines) + "\n"
    summary = ", ".join(f"{k} {v}" for k, v in report["by_category"].items())
    lines += [
        f"**{report['failed_tests']}** failed test(s) in **{len(report['clusters'])}** cluster(s). "
        f"Suggested categories: {summary}.",
        "",
        "Categories are rule-based hints, not root causes. Confirm with the evidence before filing a defect.",
        "",
        "| Cluster | Category (confidence) | Tests | Signature |",
        "|---|---|---|---|",
    ]
    for c in report["clusters"]:
        lines.append(
            f"| `{c['id']}` | {c['category']} ({c['confidence']}, `{c['rule']}`) | {c['count']} | "
            f"`{_md(c['signature'])}` |"
        )
    for c in report["clusters"]:
        lines += ["", f"<details><summary><code>{c['id']}</code>: {c['count']} test(s), {c['category']}</summary>", ""]
        lines += [f"- `{_md(t)}`" for t in c["tests"][:MAX_TESTS_LISTED]]
        if c["count"] > MAX_TESTS_LISTED:
            lines.append(f"- … and {c['count'] - MAX_TESTS_LISTED} more (see triage JSON)")
        if c["origin_frame"]:
            lines.append(f"- Raised in: `{c['origin_frame']}`")
        if c["flaky_this_revision"]:
            lines.append(
                f"- Flaky on this revision: {len(c['flaky_this_revision'])} test(s) passed and failed "
                "on this commit; category lowered to timing"
            )
        elif c["known_flaky_tests"]:
            lines.append(
                f"- Known flaky: {len(c['known_flaky_tests'])} test(s) in flaky-test history "
                "(other revisions; category unchanged)"
            )
        if c["request_ids"]:
            lines.append("- Request IDs: " + ", ".join(f"`{r}`" for r in c["request_ids"]))
        for item in c["evidence"]:
            lines.append(f"- {item['name'].title()}: `{item['path']}` in artifact `{E2E_ARTIFACT}`")
        if report["run_url"]:
            lines.append(f"- [Run artifacts]({report['run_url']})")
        lines += ["", "</details>"]
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def collect(junit_xml: Optional[Path], playwright_json: Optional[Path]) -> Tuple[List[Failure], List[str]]:
    """Failures from whichever reports exist; unreadable reports become warnings."""
    failures: List[Failure] = []
    warnings: List[str] = []
    for path, label in ((junit_xml, "JUnit XML"), (playwright_json, "Playwright JSON")):
        if path is None:
            continue
        if not path.is_file():
            warnings.append(f"{label} report not found: {path.name} (job may not have run)")
            continue
        try:
            if label == "JUnit XML":
                failures += junit_failures(path)
            else:
                failures += playwright_failures(json.loads(path.read_text(encoding="utf-8")))
        except (ET.ParseError, json.JSONDecodeError, UnicodeDecodeError, AttributeError, TypeError) as exc:
            warnings.append(f"{label} report unreadable: {type(exc).__name__}: {exc}")
    return failures, warnings


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--junit-xml", type=Path)
    parser.add_argument("--playwright-json", type=Path)
    parser.add_argument("--flaky-json", type=Path, help="flaky_tests.py report JSON, to mark known-flaky tests")
    parser.add_argument("--revision", default="")
    parser.add_argument("--run-url", default="")
    parser.add_argument("--output-markdown", type=Path)
    parser.add_argument("--output-json", type=Path)
    args = parser.parse_args(argv)

    failures, warnings = collect(args.junit_xml, args.playwright_json)
    try:
        flaky_ids = load_flaky_ids(args.flaky_json)
        flaky_now_ids = load_flaky_on_revision(args.flaky_json, args.revision)
    except (json.JSONDecodeError, OSError, AttributeError) as exc:
        flaky_ids, flaky_now_ids = [], []
        warnings.append(f"flaky report unreadable: {type(exc).__name__}: {exc}")
    report = build_report(
        failures,
        revision=args.revision,
        run_url=args.run_url,
        flaky_ids=flaky_ids,
        flaky_now_ids=flaky_now_ids,
        warnings=warnings,
    )
    markdown = report_markdown(report)
    for path, content in ((args.output_markdown, markdown), (args.output_json, json.dumps(report, indent=2) + "\n")):
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
    print(markdown)
    # Informational only: triage must never fail or block the build.
    return 0


if __name__ == "__main__":
    sys.exit(main())
