"""Regression fast lane: run only the tests affected by a diff, then measure what it missed.

CI runs the fast lane in parallel with the full suite. The full suite stays the
merge gate; the fast lane gives earlier feedback and is measured against the
full suite on every run, so its accuracy is evidence, not an assumption.

    # 1. Plan: changed files -> pytest targets (uses regression_selector.py)
    python qa-engine/regression_lane.py select --base <SHA> --head <SHA> \\
        --output-json plan.json --output-args pytest-args.txt

    # 2. After the full suite: which full-suite failures did the fast lane not select?
    python qa-engine/regression_lane.py miss-rate --plan plan.json \\
        --full-junit-xml pytest-report.xml --output-markdown miss.md --output-json miss.json

Miss rate = full-suite failed tests outside the fast-lane selection / all
full-suite failed tests. It is only measurable on runs with failures; a run with
none reports "n/a" rather than 0%.

Selection rules on top of regression_selector.select_regression_tests:
- a changed test file is always selected;
- a change to shared test or build configuration (FULL_SUITE_TRIGGERS) selects
  the whole suite, because its impact cannot be mapped to files;
- selected paths that do not exist are dropped and reported.
"""
from __future__ import annotations

import argparse
import json
import subprocess  # nosec B404 - fixed git argv, no shell
import sys
import xml.etree.ElementTree as ET  # nosec B405 - parses CI-generated JUnit only
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    # regression_selector imports the domain packs (domains/...) from the repo root.
    sys.path.insert(0, str(REPO_ROOT))

from regression_selector import select_regression_tests  # noqa: E402

# Both pytest testpaths from pytest.ini.
FULL_SUITE = ["backend/tests/", "tests/"]
# Changes whose test impact cannot be mapped file-by-file.
FULL_SUITE_TRIGGERS = (
    "conftest.py",
    "pytest.ini",
    "setup.cfg",
    "requirements.txt",
    "backend/requirements.txt",
    "qa-engine/regression_selector.py",
    "qa-engine/regression_lane.py",
    "domains/airline/regression_map.py",
)
NULL_SHA = "0" * 40


class LaneError(Exception):
    """Invalid input for the fast lane."""


def changed_files(base: str, head: str, repo: Path = Path(".")) -> List[str]:
    """Files changed between two revisions (merge-base diff, like a PR)."""
    if not base or base == NULL_SHA:
        raise LaneError("no base revision (first push or dispatch): cannot compute a diff")
    out = subprocess.run(  # nosec B603 B607 - fixed argv
        ["git", "diff", "--name-only", f"{base}...{head}"],
        cwd=repo, check=True, capture_output=True, text=True,
    ).stdout
    return [line.strip() for line in out.splitlines() if line.strip()]


def _is_full_suite_trigger(path: str) -> bool:
    return path in FULL_SUITE_TRIGGERS or path.endswith("/conftest.py")


def _is_test_file(path: str) -> bool:
    name = Path(path).name
    return path.endswith(".py") and name.startswith("test_") and (
        path.startswith("tests/") or path.startswith("backend/tests/"))


def build_plan(files: Sequence[str], repo: Path = Path(".")) -> Dict[str, Any]:
    reasons: List[str] = []
    if not files:
        return {"changed_files": [], "full_suite": False, "targets": [], "dropped": [],
                "reasons": ["no changed files: nothing to run in the fast lane"]}

    triggers = [f for f in files if _is_full_suite_trigger(f)]
    if triggers:
        return {"changed_files": list(files), "full_suite": True, "targets": list(FULL_SUITE), "dropped": [],
                "reasons": [f"shared test/build config changed ({', '.join(triggers)}): full suite"]}

    plan = select_regression_tests(list(files))
    targets = set(plan.selected_test_files)
    reasons.extend(plan.reasoning)
    for f in files:
        if _is_test_file(f):
            targets.add(f)
            reasons.append(f"changed test file '{f}' selected directly")

    existing = sorted(t for t in targets if (repo / t).exists())
    dropped = sorted(targets - set(existing))
    return {"changed_files": list(files), "full_suite": False, "targets": existing,
            "dropped": dropped, "reasons": reasons}


def _test_file_from_classname(classname: str) -> str:
    """'tests.api.test_bookings.TestX' -> 'tests/api/test_bookings.py' (best effort)."""
    parts = classname.split(".")
    for i in range(len(parts), 0, -1):
        if parts[i - 1].startswith("test_"):
            return "/".join(parts[:i]) + ".py"
    return "/".join(parts) + ".py"


def junit_failures(xml_path: Path) -> List[Dict[str, str]]:
    root = ET.parse(xml_path).getroot()  # nosec B314 - trusted CI artifact
    failed = []
    for case in root.iter("testcase"):
        if case.find("failure") is not None or case.find("error") is not None:
            classname = case.get("classname", "")
            failed.append({"test_id": f"{classname}::{case.get('name', '')}",
                           "file": _test_file_from_classname(classname)})
    return failed


def _selected(test_file: str, targets: Sequence[str]) -> bool:
    return any(test_file == t or (t.endswith("/") and test_file.startswith(t)) for t in targets)


def miss_report(plan: Dict[str, Any], failures: List[Dict[str, str]]) -> Dict[str, Any]:
    targets = plan.get("targets", [])
    missed = [f for f in failures if not _selected(f["file"], targets)]
    rate: Optional[float] = round(len(missed) / len(failures), 4) if failures else None
    return {
        "full_suite_selected": bool(plan.get("full_suite")),
        "targets": targets,
        "full_suite_failures": len(failures),
        "missed_failures": len(missed),
        "miss_rate": rate,
        "missed_tests": [f["test_id"] for f in missed],
    }


def miss_markdown(report: Dict[str, Any]) -> str:
    rate = report["miss_rate"]
    rate_text = "n/a (full suite had no failures)" if rate is None else f"{rate:.1%}"
    lines = [
        "## Regression fast lane",
        "",
        f"- Fast-lane targets: {len(report['targets'])}"
        + (" (full suite)" if report["full_suite_selected"] else ""),
        f"- Full-suite failures: {report['full_suite_failures']}",
        f"- Missed by fast lane: {report['missed_failures']}",
        f"- Miss rate: {rate_text}",
    ]
    if report["missed_tests"]:
        lines += ["", "Missed tests (add a mapping in regression_selector.py or the domain regression map):"]
        lines += [f"- `{t}`" for t in report["missed_tests"][:50]]
    return "\n".join(lines) + "\n"


def _write(path: Optional[Path], text: str) -> None:
    if path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def _cmd_select(args: argparse.Namespace) -> int:
    try:
        files = changed_files(args.base, args.head)
        plan = build_plan(files)
    except (LaneError, subprocess.CalledProcessError) as exc:
        # No usable diff: the safe choice is the whole suite, never an empty lane.
        plan = {"changed_files": [], "full_suite": True, "targets": list(FULL_SUITE), "dropped": [],
                "reasons": [f"diff unavailable ({exc}): full suite"]}
    _write(args.output_json, json.dumps(plan, indent=2) + "\n")
    _write(args.output_args, "\n".join(plan["targets"]) + ("\n" if plan["targets"] else ""))
    print(f"fast lane: {len(plan['changed_files'])} changed file(s) -> {plan['targets'] or 'no tests'}")
    return 0


def _cmd_miss_rate(args: argparse.Namespace) -> int:
    plan = json.loads(args.plan.read_text(encoding="utf-8"))
    report = miss_report(plan, junit_failures(args.full_junit_xml))
    _write(args.output_json, json.dumps(report, indent=2) + "\n")
    md = miss_markdown(report)
    _write(args.output_markdown, md)
    print(md)
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    sel = sub.add_parser("select", help="plan fast-lane pytest targets from a git diff")
    sel.add_argument("--base", required=True)
    sel.add_argument("--head", default="HEAD")
    sel.add_argument("--output-json", type=Path)
    sel.add_argument("--output-args", type=Path, help="one pytest target per line")
    sel.set_defaults(func=_cmd_select)
    miss = sub.add_parser("miss-rate", help="compare the fast-lane plan with full-suite failures")
    miss.add_argument("--plan", type=Path, required=True)
    miss.add_argument("--full-junit-xml", type=Path, required=True)
    miss.add_argument("--output-json", type=Path)
    miss.add_argument("--output-markdown", type=Path)
    miss.set_defaults(func=_cmd_miss_rate)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
