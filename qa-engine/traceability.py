"""Requirement-to-test traceability: registry -> tagged tests -> executed results.

Tests link to requirements with tags in the test source:

    pytest:      @pytest.mark.requirement("REQ-PAY-001", "REQ-AUTHZ-001")
    Playwright:  test("title", { tag: ["@REQ-PAY-001"] }, async ({ page }) => ...)

This module scans those tags (no test import or execution needed), joins them
with requirements/registry.json and, when given, this run's JUnit XML and
Playwright JSON. It then:

- renders the generated section of COVERAGE_MATRIX.md (source links only, so the
  committed file does not change from run to run; --check fails when stale);
- writes a per-run report with executed status (COVERED / FAILING /
  NOT EXECUTED / NO TESTS) for the CI summary;
- gates: exit 1 when a requirement whose risk is in --block-risk has no linked
  test, or a test references an unknown requirement ID.

    python qa-engine/traceability.py --registry requirements/registry.json \\
        --junit-xml pytest-report.xml --playwright-json playwright-report.json \\
        --matrix COVERAGE_MATRIX.md --check --block-risk HIGH,CRITICAL \\
        --output-markdown traceability.md --output-json traceability.json

Per REQUIREMENTS.md, a linked test file alone is not coverage: the per-run
report only says COVERED when every linked test that ran passed and at least
one ran.
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import sys
import xml.etree.ElementTree as ET  # nosec B405 - parses CI-generated JUnit only
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

ROOT = Path(__file__).resolve().parents[1]
PY_TEST_DIRS = ("tests", "backend/tests")
UI_TEST_DIR = "tests/ui"
REQ_ID = re.compile(r"REQ-[A-Z0-9]+(?:-[A-Z0-9]+)*")
RISKS = ("LOW", "MEDIUM", "HIGH", "CRITICAL")
BEGIN = "<!-- BEGIN GENERATED: qa-engine/traceability.py -->"
END = "<!-- END GENERATED: qa-engine/traceability.py -->"
PW_TEST = re.compile(r"""\btest(?:\.only)?\(\s*(["'`])(?P<title>(?:\\.|(?!\1).)*)\1\s*,\s*(?P<opts>\{[^{}]*\})?""", re.S)


class TraceabilityError(Exception):
    """Invalid registry or tag."""


@dataclass
class Requirement:
    id: str
    title: str
    risk: str
    area: str = ""
    source: str = ""
    tests: List[str] = field(default_factory=list)


def load_registry(path: Path) -> Dict[str, Requirement]:
    data = json.loads(path.read_text(encoding="utf-8"))
    reqs: Dict[str, Requirement] = {}
    for raw in data.get("requirements", []):
        rid, risk = raw.get("id", ""), str(raw.get("risk", "")).upper()
        if not REQ_ID.fullmatch(rid):
            raise TraceabilityError(f"invalid requirement id: {rid!r}")
        if rid in reqs:
            raise TraceabilityError(f"duplicate requirement id: {rid}")
        if risk not in RISKS:
            raise TraceabilityError(f"{rid}: risk must be one of {RISKS}, got {risk!r}")
        if not raw.get("title"):
            raise TraceabilityError(f"{rid}: title is required")
        reqs[rid] = Requirement(rid, raw["title"], risk, raw.get("area", ""), raw.get("source", ""))
    return reqs


# --------------------------------------------------------------------------- #
# Source scanning
# --------------------------------------------------------------------------- #
def _marker_ids(decorators: Iterable[ast.expr]) -> List[str]:
    ids: List[str] = []
    for dec in decorators:
        if (isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute)
                and dec.func.attr == "requirement"):
            ids += [a.value for a in dec.args if isinstance(a, ast.Constant) and isinstance(a.value, str)]
    return ids


def scan_python(path: Path, rel: str) -> Dict[str, List[str]]:
    """{'tests/x/test_y.py::[Class::]test_fn': [REQ ids]} from requirement markers."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
    links: Dict[str, List[str]] = {}

    def visit(body: Sequence[ast.stmt], prefix: str, inherited: List[str]) -> None:
        for node in body:
            if isinstance(node, ast.ClassDef):
                visit(node.body, f"{prefix}{node.name}::", inherited + _marker_ids(node.decorator_list))
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
                ids = inherited + _marker_ids(node.decorator_list)
                if ids:
                    links[f"{rel}::{prefix}{node.name}"] = ids
    visit(tree.body, "", [])
    return links


def scan_playwright(path: Path, rel: str) -> Dict[str, List[str]]:
    """{'tests/ui/x.spec.ts::title': [REQ ids]} from @REQ-* tags in the test options."""
    links: Dict[str, List[str]] = {}
    for m in PW_TEST.finditer(path.read_text(encoding="utf-8")):
        ids = REQ_ID.findall(m.group("opts") or "")
        if ids:
            links[f"{rel}::{m.group('title')}"] = ids
    return links


def scan_tests(root: Path = ROOT) -> Dict[str, List[str]]:
    links: Dict[str, List[str]] = {}
    for d in PY_TEST_DIRS:
        for path in sorted((root / d).rglob("test_*.py")):
            links.update(scan_python(path, path.relative_to(root).as_posix()))
    for path in sorted((root / UI_TEST_DIR).rglob("*.spec.ts")):
        links.update(scan_playwright(path, path.relative_to(root).as_posix()))
    return links


def link(reqs: Dict[str, Requirement], links: Dict[str, List[str]]) -> List[str]:
    """Attach tests to requirements; return 'unknown id' errors."""
    errors = []
    for test_id, ids in sorted(links.items()):
        for rid in ids:
            if rid in reqs:
                if test_id not in reqs[rid].tests:
                    reqs[rid].tests.append(test_id)
            else:
                errors.append(f"{test_id} references unknown requirement {rid}")
    return errors


# --------------------------------------------------------------------------- #
# Execution results
# --------------------------------------------------------------------------- #
def junit_status(xml_path: Path) -> Dict[str, str]:
    """{'tests/a/test_b.py::[Class::]test_fn': passed|failed|skipped}, parametrized cases merged."""
    root = ET.parse(xml_path).getroot()  # nosec B314 - trusted CI artifact
    out: Dict[str, str] = {}
    for case in root.iter("testcase"):
        parts = case.get("classname", "").split(".")
        idx = next((i for i in range(len(parts), 0, -1) if parts[i - 1].startswith("test_")), len(parts))
        file = "/".join(parts[:idx]) + ".py"
        classes = "".join(f"{c}::" for c in parts[idx:])
        name = case.get("name", "").split("[", 1)[0]
        if case.find("failure") is not None or case.find("error") is not None:
            status = "failed"
        elif case.find("skipped") is not None:
            status = "skipped"
        else:
            status = "passed"
        key = f"{file}::{classes}{name}"
        out[key] = _worst(out.get(key), status)
    return out


def playwright_status(report: Dict[str, Any]) -> Dict[str, str]:
    """{'tests/ui/x.spec.ts::title': status}. Flaky (passed on retry) counts as passed."""
    out: Dict[str, str] = {}
    mapping = {"expected": "passed", "flaky": "passed", "unexpected": "failed", "skipped": "skipped"}

    def visit(suite: Dict[str, Any]) -> None:
        for spec in suite.get("specs", []):
            key = f"{UI_TEST_DIR}/{spec.get('file', '')}::{spec.get('title', '')}"
            for test in spec.get("tests", []):
                out[key] = _worst(out.get(key), mapping.get(test.get("status", ""), "failed"))
        for child in suite.get("suites", []):
            visit(child)
    for suite in report.get("suites", []):
        visit(suite)
    return out


def _worst(a: Optional[str], b: str) -> str:
    order = {"failed": 3, "skipped": 1, "passed": 2}
    if a is None:
        return b
    if "failed" in (a, b):
        return "failed"
    return a if order[a] >= order[b] else b


# --------------------------------------------------------------------------- #
# Report and gate
# --------------------------------------------------------------------------- #
def requirement_status(req: Requirement, results: Optional[Dict[str, str]]) -> str:
    if not req.tests:
        return "NO TESTS"
    if results is None:
        return "LINKED"
    ran = [results[t] for t in req.tests if t in results and results[t] != "skipped"]
    if not ran:
        return "NOT EXECUTED"
    return "FAILING" if "failed" in ran else "COVERED"


def build_report(reqs: Dict[str, Requirement], results: Optional[Dict[str, str]],
                 block_risks: Sequence[str], errors: List[str]) -> Dict[str, Any]:
    rows = []
    for r in reqs.values():
        rows.append({
            "id": r.id, "title": r.title, "risk": r.risk, "area": r.area,
            "tests": sorted(r.tests),
            "executed": {t: results[t] for t in sorted(r.tests) if results and t in results},
            "status": requirement_status(r, results),
        })
    blocking = [f"{r['id']} ({r['risk']}) has no linked tests" for r in rows
                if r["status"] == "NO TESTS" and r["risk"] in block_risks]
    return {"requirements": rows, "block_risks": list(block_risks),
            "blocking": blocking + errors, "passed": not (blocking or errors)}


def matrix_markdown(report: Dict[str, Any]) -> str:
    lines = [
        BEGIN,
        "<!-- Do not edit by hand: run `python qa-engine/traceability.py --matrix COVERAGE_MATRIX.md --write`. -->",
        "",
        "| Requirement | Risk | Title | Linked tests |",
        "|---|---|---|---|",
    ]
    for r in report["requirements"]:
        tests = "<br>".join(f"`{t}`" for t in r["tests"]) or "**none**"
        lines.append(f"| {r['id']} | {r['risk']} | {r['title']} | {tests} |")
    lines += ["", END]
    return "\n".join(lines)


def run_markdown(report: Dict[str, Any]) -> str:
    lines = ["## Requirement traceability", ""]
    counts: Dict[str, int] = {}
    for r in report["requirements"]:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    lines.append("- " + ", ".join(f"{k}: {v}" for k, v in sorted(counts.items())))
    lines.append(f"- Gate (no tests for risk {'/'.join(report['block_risks'])}): "
                 + ("PASS" if report["passed"] else "FAIL"))
    lines += ["", "| Requirement | Risk | Status | Tests run / linked |", "|---|---|---|---|"]
    for r in report["requirements"]:
        lines.append(f"| {r['id']} | {r['risk']} | {r['status']} | {len(r['executed'])} / {len(r['tests'])} |")
    if report["blocking"]:
        lines += ["", "Blocking:"] + [f"- {b}" for b in report["blocking"]]
    return "\n".join(lines) + "\n"


def splice_matrix(doc: str, generated: str) -> str:
    if BEGIN in doc and END in doc:
        head, rest = doc.split(BEGIN, 1)
        return head + generated + rest.split(END, 1)[1]
    return doc.rstrip("\n") + "\n\n## Generated traceability matrix\n" + generated + "\n"


def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--registry", type=Path, default=ROOT / "requirements" / "registry.json")
    p.add_argument("--root", type=Path, default=ROOT, help="repository root to scan")
    p.add_argument("--junit-xml", type=Path)
    p.add_argument("--playwright-json", type=Path)
    p.add_argument("--block-risk", default="HIGH,CRITICAL",
                   help="comma-separated risks that must have at least one linked test")
    p.add_argument("--matrix", type=Path, help="COVERAGE_MATRIX.md to update or check")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true", help="rewrite the generated matrix section")
    mode.add_argument("--check", action="store_true", help="fail if the matrix section is stale")
    p.add_argument("--output-markdown", type=Path)
    p.add_argument("--output-json", type=Path)
    args = p.parse_args(argv)

    block = [r.strip().upper() for r in args.block_risk.split(",") if r.strip()]
    unknown = [r for r in block if r not in RISKS]
    if unknown:
        p.error(f"unknown risk(s) in --block-risk: {unknown}")
    try:
        reqs = load_registry(args.registry)
    except (OSError, json.JSONDecodeError, TraceabilityError) as exc:
        print(f"traceability: invalid registry: {exc}", file=sys.stderr)
        return 2
    errors = link(reqs, scan_tests(args.root))

    results: Optional[Dict[str, str]] = None
    if args.junit_xml or args.playwright_json:
        results = {}
        if args.junit_xml and args.junit_xml.is_file():
            results.update(junit_status(args.junit_xml))
        if args.playwright_json and args.playwright_json.is_file():
            results.update(playwright_status(json.loads(args.playwright_json.read_text(encoding="utf-8"))))
    report = build_report(reqs, results, block, errors)

    if args.matrix:
        doc = args.matrix.read_text(encoding="utf-8")
        updated = splice_matrix(doc, matrix_markdown(build_report(reqs, None, block, errors)))
        if args.write:
            args.matrix.write_text(updated, encoding="utf-8")
        elif args.check and updated != doc:
            report["blocking"].append(f"{args.matrix} is stale: run traceability.py --matrix {args.matrix} --write")
            report["passed"] = False

    md = run_markdown(report)
    if args.output_markdown:
        args.output_markdown.parent.mkdir(parents=True, exist_ok=True)
        args.output_markdown.write_text(md, encoding="utf-8")
    if args.output_json:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(md)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
