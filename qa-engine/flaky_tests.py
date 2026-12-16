"""Flaky test detection, run history and quarantine registry.

Implements the quarantine rules in docs/GOVERNANCE.md ("Test execution policy",
"Quarantine"): flaky tests stay
visible, every quarantine entry has an owner, issue, reason and expiry date,
and quarantine never hides P0/P1 behaviour.

A test is treated as flaky when the evidence shows it gave different results
for the same code:

* **retry flake** - Playwright passed it only after a retry in one run
  (``status == "flaky"`` in the JSON report);
* **same-revision flip** - across runs of one revision (for example a re-run
  of a failed workflow) it both passed and failed.

A failure on a new revision is not a flip: the code changed, so it may be a
real regression. Pytest does not retry tests here, so pytest flakes are only
found by same-revision flips.

Usage (see the ``checkpoint`` job in ``.github/workflows/ci.yml``)::

    python qa-engine/flaky_tests.py record --history H.json \\
        --junit-xml pytest-report.xml --playwright-json playwright-report.json \\
        --revision <SHA> --run-id <id> --attempt <n>
    python qa-engine/flaky_tests.py report --history H.json \\
        --quarantine .qa/quarantine.json --output-markdown flaky.md
    python qa-engine/flaky_tests.py check --history H.json --revision <SHA>
    python qa-engine/flaky_tests.py validate --quarantine .qa/quarantine.json
"""

from __future__ import annotations

import argparse
import json
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set

SCHEMA_VERSION = 1
DEFAULT_WINDOW = 50
MAX_QUARANTINE_DAYS = 90
ALLOWED_PRIORITIES = ("P2", "P3")
REQUIRED_FIELDS = ("test_id", "owner", "issue", "reason", "priority", "added", "expires")

PASS, FAIL, FLAKY, SKIPPED = "PASS", "FAIL", "FLAKY", "SKIPPED"
_PW_STATUS = {"expected": PASS, "flaky": FLAKY, "skipped": SKIPPED, "unexpected": FAIL}


class FlakyDataError(ValueError):
    """Raised when a report, history or quarantine file cannot be trusted."""


# --------------------------------------------------------------------------- #
# Per-test results from one run
# --------------------------------------------------------------------------- #
def pytest_test_id(classname: str, name: str) -> str:
    return f"pytest::{classname}::{name}"


def playwright_test_id(file_name: str, title_path: Iterable[str]) -> str:
    """Stable id: spec path (relative to Playwright's testDir, so specs with
    the same file name in different folders stay distinct) plus the
    describe/test titles. No line number, so editing other code in the file
    does not break a quarantine entry."""
    path = file_name.replace("\\", "/").removeprefix("./")
    return f"playwright::{path}::{' > '.join(t for t in title_path if t)}"


def junit_results(xml_path: Path) -> Dict[str, str]:
    root = ET.parse(xml_path).getroot()
    results: Dict[str, str] = {}
    for case in root.iter("testcase"):
        test_id = pytest_test_id(case.get("classname", ""), case.get("name", ""))
        if case.find("failure") is not None or case.find("error") is not None:
            results[test_id] = FAIL
        elif case.find("skipped") is not None:
            results[test_id] = SKIPPED
        else:
            results[test_id] = PASS
    return results


def playwright_results(report: Dict[str, Any]) -> Dict[str, str]:
    results: Dict[str, str] = {}

    def visit(suite: Dict[str, Any], file_name: str, titles: List[str]) -> None:
        file_name = suite.get("file") or file_name
        # Top-level suites are titled with the file path; don't repeat it.
        own = suite.get("title", "")
        path = titles + ([own] if own and own != file_name else [])
        for spec in suite.get("specs", []):
            spec_file = spec.get("file") or file_name
            for test in spec.get("tests", []):
                parts = path + [spec.get("title", "")]
                project = test.get("projectName")
                if project:
                    parts = [f"[{project}]"] + parts
                test_id = playwright_test_id(spec_file, parts)
                results[test_id] = _worst(results.get(test_id), _PW_STATUS.get(test.get("status", ""), FAIL))
        for child in suite.get("suites", []):
            visit(child, file_name, path)

    for suite in report.get("suites", []):
        visit(suite, "", [])
    return results


def playwright_flaky_ids(json_path: Path) -> List[str]:
    """Ids of tests that passed only after a retry in one Playwright report."""
    report = json.loads(Path(json_path).read_text(encoding="utf-8"))
    return sorted(t for t, s in playwright_results(report).items() if s == FLAKY)


_SEVERITY = {SKIPPED: 0, PASS: 1, FLAKY: 2, FAIL: 3}


def _worst(a: Optional[str], b: str) -> str:
    return b if a is None or _SEVERITY[b] > _SEVERITY[a] else a


# --------------------------------------------------------------------------- #
# History
# --------------------------------------------------------------------------- #
def empty_history(window: int = DEFAULT_WINDOW) -> Dict[str, Any]:
    return {"schema_version": SCHEMA_VERSION, "window": window, "runs": []}


def load_history(path: Optional[Path], window: int = DEFAULT_WINDOW) -> Dict[str, Any]:
    if path is None or not path.is_file():
        return empty_history(window)
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema_version") != SCHEMA_VERSION or not isinstance(data.get("runs"), list):
        raise FlakyDataError(f"unsupported flaky history format in {path}")
    data["window"] = window
    return data


def build_run(
    results: Dict[str, str], *, revision: str, run_id: str, attempt: int, recorded_at: Optional[str] = None
) -> Dict[str, Any]:
    if not revision or not str(run_id):
        raise FlakyDataError("revision and run id are required")
    if attempt < 1:
        raise FlakyDataError(f"attempt must be >= 1, got {attempt}")
    return {
        "run_id": str(run_id),
        "attempt": attempt,
        "revision": revision,
        "recorded_at": recorded_at or datetime.now(timezone.utc).isoformat(),
        "results": dict(sorted(results.items())),
    }


def merge_run(history: Dict[str, Any], run: Dict[str, Any]) -> Dict[str, Any]:
    """Add a run (replacing the same run+attempt) and keep the newest ``window`` runs."""
    key = (run["run_id"], run["attempt"])
    runs = [r for r in history["runs"] if (r["run_id"], r["attempt"]) != key] + [run]
    window = int(history.get("window", DEFAULT_WINDOW))
    return {**history, "runs": runs[-window:]}


# --------------------------------------------------------------------------- #
# Analysis
# --------------------------------------------------------------------------- #
@dataclass
class TestFlakeStats:
    test_id: str
    runs: int = 0
    failures: int = 0
    retry_flakes: int = 0
    flipped_revisions: List[str] = field(default_factory=list)
    flip_failures: int = 0  # failed runs on revisions where the test also passed

    @property
    def is_flaky(self) -> bool:
        return self.retry_flakes > 0 or bool(self.flipped_revisions)

    @property
    def flake_rate(self) -> float:
        """Share of observed runs that were flaky: retry passes plus the failed
        runs on revisions where the same test also passed."""
        return round(min(self.runs, self.retry_flakes + self.flip_failures) / self.runs, 3) if self.runs else 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "test_id": self.test_id,
            "runs": self.runs,
            "failures": self.failures,
            "retry_flakes": self.retry_flakes,
            "flipped_revisions": self.flipped_revisions,
            "flip_failures": self.flip_failures,
            "flake_rate": self.flake_rate,
        }


def analyze(history: Dict[str, Any]) -> Dict[str, TestFlakeStats]:
    stats: Dict[str, TestFlakeStats] = {}
    outcomes: Dict[str, Dict[str, Set[str]]] = {}
    fails_by_rev: Dict[str, Dict[str, int]] = {}
    for run in history["runs"]:
        for test_id, status in run["results"].items():
            if status == SKIPPED:
                continue
            s = stats.setdefault(test_id, TestFlakeStats(test_id))
            s.runs += 1
            s.failures += status == FAIL
            s.retry_flakes += status == FLAKY
            outcomes.setdefault(test_id, {}).setdefault(run["revision"], set()).add(FAIL if status == FAIL else PASS)
            if status == FAIL:
                rev_fails = fails_by_rev.setdefault(test_id, {})
                rev_fails[run["revision"]] = rev_fails.get(run["revision"], 0) + 1
    for test_id, by_rev in outcomes.items():
        flipped = sorted(r for r, seen in by_rev.items() if seen == {PASS, FAIL})
        stats[test_id].flipped_revisions = flipped
        stats[test_id].flip_failures = sum(fails_by_rev.get(test_id, {}).get(r, 0) for r in flipped)
    return stats


def flaky_tests(history: Dict[str, Any]) -> List[TestFlakeStats]:
    found = [s for s in analyze(history).values() if s.is_flaky]
    return sorted(found, key=lambda s: (-s.flake_rate, s.test_id))


def flaky_on_revision(history: Dict[str, Any], revision: str) -> List[TestFlakeStats]:
    """Flaky tests seen on one revision: a retry pass in any of its runs, or
    a pass and a fail across its runs (for example "Re-run failed jobs")."""
    runs = [r for r in history["runs"] if r["revision"] == revision]
    return flaky_tests({**history, "runs": runs})


# --------------------------------------------------------------------------- #
# Quarantine registry
# --------------------------------------------------------------------------- #
@dataclass
class QuarantineCheck:
    active: Dict[str, Dict[str, Any]]
    errors: List[str]


def _parse_date(value: Any, label: str, errors: List[str]) -> Optional[date]:
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        errors.append(f"{label}: not an ISO date (YYYY-MM-DD): {value!r}")
        return None


def validate_quarantine(data: Dict[str, Any], today: Optional[date] = None) -> QuarantineCheck:
    """Return the valid, unexpired entries and every rule each entry breaks."""
    today = today or datetime.now(timezone.utc).date()
    errors: List[str] = []
    active: Dict[str, Dict[str, Any]] = {}
    if data.get("schema_version") != SCHEMA_VERSION or not isinstance(data.get("entries"), list):
        return QuarantineCheck({}, [f"quarantine file must have schema_version {SCHEMA_VERSION} and an entries list"])
    seen: Set[str] = set()
    for idx, entry in enumerate(data["entries"]):
        label = f"quarantine entry {idx + 1} ({entry.get('test_id', '?')})"
        entry_errors: List[str] = []
        missing = [f for f in REQUIRED_FIELDS if not isinstance(entry.get(f), str) or not entry[f].strip()]
        if missing:
            entry_errors.append(f"{label}: missing {', '.join(missing)}")
        if entry.get("priority") and entry["priority"] not in ALLOWED_PRIORITIES:
            entry_errors.append(
                f"{label}: priority {entry['priority']} cannot be quarantined (only {'/'.join(ALLOWED_PRIORITIES)})"
            )
        test_id = entry.get("test_id")
        if test_id in seen:
            entry_errors.append(f"{label}: duplicate test_id")
        if test_id:
            seen.add(test_id)
        added = _parse_date(entry["added"], label, entry_errors) if entry.get("added") else None
        expires = _parse_date(entry["expires"], label, entry_errors) if entry.get("expires") else None
        if added and expires:
            if expires < added:
                entry_errors.append(f"{label}: expires before it was added")
            elif (expires - added).days > MAX_QUARANTINE_DAYS:
                entry_errors.append(f"{label}: quarantine longer than {MAX_QUARANTINE_DAYS} days")
        if added and added > today:
            entry_errors.append(f"{label}: added date {added.isoformat()} is in the future")
        if expires and expires < today:
            entry_errors.append(f"{label}: expired on {expires.isoformat()}; fix the test or renew with a reason")
        errors.extend(entry_errors)
        if not entry_errors:
            active[test_id] = entry
    return QuarantineCheck(active, errors)


def load_quarantine(path: Path, today: Optional[date] = None) -> QuarantineCheck:
    """Fail closed: a missing or unreadable file is an error, not an empty list."""
    if not path.is_file():
        return QuarantineCheck({}, [f"quarantine file not found: {path}"])
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return QuarantineCheck({}, [f"quarantine file is not valid JSON: {exc}"])
    return validate_quarantine(data, today)


# --------------------------------------------------------------------------- #
# Reporting
# --------------------------------------------------------------------------- #
def build_report(history: Dict[str, Any], quarantine: QuarantineCheck) -> Dict[str, Any]:
    flaky = flaky_tests(history)
    flaky_ids = {s.test_id for s in flaky}
    return {
        "runs_analyzed": len(history["runs"]),
        "revisions_analyzed": len({r["revision"] for r in history["runs"]}),
        "flaky_tests": [{**s.to_dict(), "quarantined": s.test_id in quarantine.active} for s in flaky],
        "unquarantined_flaky_tests": sorted(flaky_ids - set(quarantine.active)),
        "quarantined_not_flaky": sorted(set(quarantine.active) - flaky_ids),
        "quarantine_errors": quarantine.errors,
    }


def report_markdown(report: Dict[str, Any]) -> str:
    lines = [
        "### Flaky test report",
        "",
        f"Analyzed **{report['runs_analyzed']}** run(s) across **{report['revisions_analyzed']}** revision(s).",
        "",
    ]
    if report["flaky_tests"]:
        lines += [
            "| Test | Flake rate | Runs | Retry passes | Flipped on same revision | Quarantined |",
            "| :--- | ---: | ---: | ---: | ---: | :--- |",
        ]
        for t in report["flaky_tests"]:
            lines.append(
                f"| `{t['test_id']}` | {t['flake_rate']:.0%} | {t['runs']} | {t['retry_flakes']} | "
                f"{len(t['flipped_revisions'])} | {'yes' if t['quarantined'] else '**no**'} |"
            )
    else:
        lines.append("No flaky tests found in the analyzed runs.")
    if report["unquarantined_flaky_tests"]:
        lines += [
            "",
            f"**{len(report['unquarantined_flaky_tests'])} flaky test(s) have no owner.** "
            "Fix them, or add a quarantine entry with owner, issue and expiry.",
        ]
    if report["quarantined_not_flaky"]:
        lines += ["", "Quarantined but not flaky in this window (candidates to release from quarantine):"]
        lines += [f"- `{t}`" for t in report["quarantined_not_flaky"]]
    if report["quarantine_errors"]:
        lines += ["", "**Quarantine registry errors:**"] + [f"- {e}" for e in report["quarantine_errors"]]
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def _cmd_record(args: argparse.Namespace) -> int:
    results: Dict[str, str] = {}
    found = []
    if args.junit_xml and args.junit_xml.is_file():
        results.update(junit_results(args.junit_xml))
        found.append("junit")
    if args.playwright_json and args.playwright_json.is_file():
        results.update(playwright_results(json.loads(args.playwright_json.read_text(encoding="utf-8"))))
        found.append("playwright")
    if not results:
        print("flaky history: no test reports found; history left unchanged", file=sys.stderr)
        return 1
    history = merge_run(
        load_history(args.history, args.window),
        build_run(results, revision=args.revision, run_id=args.run_id, attempt=args.attempt),
    )
    args.history.parent.mkdir(parents=True, exist_ok=True)
    args.history.write_text(json.dumps(history, indent=1) + "\n", encoding="utf-8")
    print(
        f"flaky history: recorded {len(results)} results from {'+'.join(found)}; "
        f"{len(history['runs'])} run(s) kept in {args.history}"
    )
    return 0


def _cmd_report(args: argparse.Namespace) -> int:
    report = build_report(load_history(args.history, args.window), load_quarantine(args.quarantine))
    markdown = report_markdown(report)
    if args.output_markdown:
        args.output_markdown.parent.mkdir(parents=True, exist_ok=True)
        args.output_markdown.write_text(markdown, encoding="utf-8")
    if args.output_json:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(markdown)
    return 1 if report["quarantine_errors"] else 0


def _cmd_check(args: argparse.Namespace) -> int:
    """Blocking check for the release path: fail when this revision has more
    flaky tests than allowed. Quarantine is not applied here, matching the
    PRODUCTION_STRICT policy. A missing history fails closed."""
    if not args.history.is_file():
        print(f"flaky check FAILED: no history at {args.history}", file=sys.stderr)
        return 1
    history = load_history(args.history)
    runs = sum(r["revision"] == args.revision for r in history["runs"])
    if runs == 0:
        print(f"flaky check FAILED: history has no run for revision {args.revision}", file=sys.stderr)
        return 1
    found = flaky_on_revision(history, args.revision)
    for s in found:
        print(f"- {s.test_id}: retry passes {s.retry_flakes}, pass/fail flip {'yes' if s.flipped_revisions else 'no'}")
    verdict = "FAILED" if len(found) > args.max_flaky else "PASSED"
    print(
        f"flaky check {verdict}: {len(found)} flaky test(s) across {runs} run(s) of {args.revision[:12]}, "
        f"maximum {args.max_flaky}."
    )
    return 1 if verdict == "FAILED" else 0


def _cmd_validate(args: argparse.Namespace) -> int:
    check = load_quarantine(args.quarantine)
    for error in check.errors:
        print(f"- {error}")
    print(
        f"Quarantine registry {'FAILED' if check.errors else 'PASSED'}: "
        f"{len(check.active)} active entr{'y' if len(check.active) == 1 else 'ies'}."
    )
    return 1 if check.errors else 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)

    rec = sub.add_parser("record", help="add one run's results to the history file")
    rec.add_argument("--history", type=Path, required=True)
    rec.add_argument("--junit-xml", type=Path)
    rec.add_argument("--playwright-json", type=Path)
    rec.add_argument("--revision", required=True)
    rec.add_argument("--run-id", required=True)
    rec.add_argument("--attempt", type=int, default=1)
    rec.add_argument("--window", type=int, default=DEFAULT_WINDOW)
    rec.set_defaults(func=_cmd_record)

    rep = sub.add_parser("report", help="list flaky tests and their quarantine status")
    rep.add_argument("--history", type=Path, required=True)
    rep.add_argument("--quarantine", type=Path, required=True)
    rep.add_argument("--window", type=int, default=DEFAULT_WINDOW)
    rep.add_argument("--output-markdown", type=Path)
    rep.add_argument("--output-json", type=Path)
    rep.set_defaults(func=_cmd_report)

    chk = sub.add_parser("check", help="fail if one revision has too many flaky tests")
    chk.add_argument("--history", type=Path, required=True)
    chk.add_argument("--revision", required=True)
    chk.add_argument("--max-flaky", type=int, default=0)
    chk.set_defaults(func=_cmd_check)

    val = sub.add_parser("validate", help="check the quarantine registry")
    val.add_argument("--quarantine", type=Path, required=True)
    val.set_defaults(func=_cmd_validate)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (FlakyDataError, ET.ParseError, json.JSONDecodeError) as exc:
        print(f"flaky tests: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
