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
  test, or a test references an unknown requirement ID. With
  --require-executed and results, such a requirement also blocks when none of
  its linked tests ran (all skipped or absent) or one of them failed.

Only layers whose results were given are judged: a requirement linked only to
Playwright tests is not marked NOT EXECUTED by a pytest-only run.

The JSON report's ``gaps`` and ``errors`` feed the release quality gate
(``qa-engine/cli_gate.py --traceability-json``).

    python qa-engine/traceability.py --registry requirements/registry.json \\
        --junit-xml pytest-report.xml --playwright-json playwright-report.json \\
        --matrix COVERAGE_MATRIX.md --check --block-risk HIGH,CRITICAL \\
        --output-markdown traceability.md --output-json traceability.json

Per docs/GOVERNANCE.md ("Requirements and traceability"), a linked test file
alone is not coverage: the per-run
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
PW_CALL = re.compile(r"\btest(?P<describe>\.describe)?(?:\.(?:only|skip|fixme|serial|parallel))*\s*\(")
JS_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f", "v": "\v", "0": "\0"}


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
        if isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute) and dec.func.attr == "requirement":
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


def _mask_js(src: str) -> str:
    """Same-length copy of ``src`` with comment text and string contents blanked,
    so brackets and calls can be matched without being fooled by literals.
    Quote characters are kept. Template ``${}`` expressions are treated as text."""
    out = list(src)
    i, n = 0, len(src)
    while i < n:
        c = src[i]
        if src.startswith("//", i):
            j = src.find("\n", i)
            j = n if j < 0 else j
            out[i:j] = " " * (j - i)
            i = j
        elif src.startswith("/*", i):
            j = src.find("*/", i + 2)
            j = n if j < 0 else j + 2
            out[i:j] = " " * (j - i)
            i = j
        elif c in "'\"`":
            j = i + 1
            while j < n and src[j] != c:
                j += 2 if src[j] == "\\" else 1
            j = min(j, n - 1)
            out[i + 1 : j] = " " * (j - i - 1)
            i = j + 1
        else:
            i += 1
    return "".join(out)


def _match_close(masked: str, open_at: int) -> int:
    """Index of the bracket closing the one at ``open_at`` (-1 if unbalanced)."""
    pairs = {"(": ")", "{": "}", "[": "]"}
    stack = []
    for i in range(open_at, len(masked)):
        ch = masked[i]
        if ch in pairs:
            stack.append(pairs[ch])
        elif ch in ")}]":
            if not stack or stack.pop() != ch:
                return -1
            if not stack:
                return i
    return -1


def _js_unescape(raw: str) -> str:
    """Decode the escapes Playwright titles use, so source titles match the report."""
    out, i = [], 0
    while i < len(raw):
        if raw[i] == "\\" and i + 1 < len(raw):
            out.append(JS_ESCAPES.get(raw[i + 1], raw[i + 1]))
            i += 2
        else:
            out.append(raw[i])
            i += 1
    return "".join(out)


def scan_playwright(path: Path, rel: str) -> Dict[str, List[str]]:
    """{'tests/ui/x.spec.ts::Describe > title': [REQ ids]} from @REQ-* tags.

    Tags on a ``test.describe`` group are inherited by its tests (as Playwright
    does), and the id includes the describe titles, as in the JSON report, so
    tests with the same title in different groups stay distinct.
    """
    src = path.read_text(encoding="utf-8")
    masked = _mask_js(src)
    groups = []  # (start, end, title, tags)
    tests = []  # (pos, title, tags)
    for m in PW_CALL.finditer(masked):
        paren = m.end() - 1
        close = _match_close(masked, paren)
        q = paren + 1
        while q < len(masked) and masked[q].isspace():
            q += 1
        if close < 0 or q >= len(masked) or masked[q] not in "'\"`":
            continue  # e.g. test.describe.configure({...}) or test(fn)
        q_end = masked.index(masked[q], q + 1)
        title = _js_unescape(src[q + 1 : q_end])
        k = q_end + 1
        while k < close and masked[k].isspace():
            k += 1
        tags: List[str] = []
        if k < close and masked[k] == ",":
            k += 1
            while k < close and masked[k].isspace():
                k += 1
            if masked[k] == "{":
                opts_end = _match_close(masked, k)
                tags = REQ_ID.findall(src[k : opts_end + 1]) if opts_end > 0 else []
        if m.group("describe"):
            groups.append((paren, close, title, tags))
        else:
            tests.append((paren, title, tags))
    links: Dict[str, List[str]] = {}
    for pos, title, tags in tests:
        parents = [g for g in groups if g[0] < pos < g[1]]
        ids = [t for g in parents for t in g[3]] + tags
        if ids:
            path_titles = [g[2] for g in parents if g[2]] + [title]
            links[f"{rel}::{' > '.join(path_titles)}"] = list(dict.fromkeys(ids))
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
    """{'tests/ui/x.spec.ts::Describe > title': status}. Flaky (passed on retry) counts as passed."""
    out: Dict[str, str] = {}
    mapping = {"expected": "passed", "flaky": "passed", "unexpected": "failed", "skipped": "skipped"}

    def visit(suite: Dict[str, Any], file_name: str, titles: List[str]) -> None:
        file_name = suite.get("file") or file_name
        own = suite.get("title", "")
        # File-level suites are titled with the file path; describe suites are not.
        path = titles + ([own] if own and own != file_name else [])
        for spec in suite.get("specs", []):
            key = f"{_ui_path(spec.get('file') or file_name)}::{' > '.join(path + [spec.get('title', '')])}"
            for test in spec.get("tests", []):
                out[key] = _worst(out.get(key), mapping.get(test.get("status", ""), "failed"))
        for child in suite.get("suites", []):
            visit(child, file_name, path)

    for suite in report.get("suites", []):
        visit(suite, "", [])
    return out


def _ui_path(file_name: str) -> str:
    """Repo-relative spec path. Playwright reports ``spec.file`` relative to its
    rootDir (testDir here: ``booking.spec.ts``); a config whose rootDir is the
    repository root reports ``tests/ui/booking.spec.ts``. Accept both."""
    path = file_name.replace("\\", "/").removeprefix("./")
    return path if path.startswith(f"{UI_TEST_DIR}/") else f"{UI_TEST_DIR}/{path}"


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
def _layer(test_id: str) -> str:
    return "playwright" if test_id.startswith(f"{UI_TEST_DIR}/") and ".spec." in test_id else "pytest"


def requirement_status(
    req: Requirement, results: Optional[Dict[str, str]], layers: Optional[Sequence[str]] = None
) -> str:
    """NO TESTS | LINKED (no results for its layers) | NOT EXECUTED | FAILING | COVERED.

    ``layers`` names the layers whose results were supplied; tests of other
    layers are left out of the verdict. None means every layer.
    """
    if not req.tests:
        return "NO TESTS"
    if results is None:
        return "LINKED"
    judged = [t for t in req.tests if layers is None or _layer(t) in layers]
    if not judged:
        return "LINKED"
    ran = [results[t] for t in judged if t in results and results[t] != "skipped"]
    if not ran:
        return "NOT EXECUTED"
    return "FAILING" if "failed" in ran else "COVERED"


GAP_TEXT = {
    "NO TESTS": "has no linked tests",
    "NOT EXECUTED": "has linked tests but none ran in this run",
    "FAILING": "has a failing linked test",
}


def build_report(
    reqs: Dict[str, Requirement],
    results: Optional[Dict[str, str]],
    block_risks: Sequence[str],
    errors: List[str],
    require_executed: bool = False,
    layers: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    rows = []
    for r in reqs.values():
        rows.append(
            {
                "id": r.id,
                "title": r.title,
                "risk": r.risk,
                "area": r.area,
                "tests": sorted(r.tests),
                "executed": {t: results[t] for t in sorted(r.tests) if results and t in results},
                "status": requirement_status(r, results, layers),
            }
        )
    gap_states = {"NO TESTS"} | ({"NOT EXECUTED", "FAILING"} if require_executed else set())
    gaps = [
        {"id": r["id"], "risk": r["risk"], "status": r["status"]}
        for r in rows
        if r["status"] in gap_states and r["risk"] in block_risks
    ]
    blocking = [f"{g['id']} ({g['risk']}) {GAP_TEXT[g['status']]}" for g in gaps]
    return {
        "requirements": rows,
        "block_risks": list(block_risks),
        "require_executed": require_executed,
        "layers": list(layers or []),
        "gaps": gaps,
        "errors": list(errors),
        "blocking": blocking + errors,
        "passed": not (blocking or errors),
    }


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
    rule = "no linked test, or none ran / one failed" if report.get("require_executed") else "no linked test"
    lines.append(
        f"- Gate ({rule}, for risk {'/'.join(report['block_risks'])}): " + ("PASS" if report["passed"] else "FAIL")
    )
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
    p.add_argument(
        "--block-risk", default="HIGH,CRITICAL", help="comma-separated risks that must have at least one linked test"
    )
    p.add_argument(
        "--require-executed",
        action="store_true",
        help="with results, also block a --block-risk requirement whose linked tests did not run or failed",
    )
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
    layers: List[str] = []
    if args.junit_xml or args.playwright_json:
        results = {}
        # A requested report that is missing fails closed: its layer is still
        # judged, so linked tests count as not executed rather than skipped over.
        if args.junit_xml:
            layers.append("pytest")
            if args.junit_xml.is_file():
                results.update(junit_status(args.junit_xml))
            else:
                errors.append(f"JUnit report not found: {args.junit_xml}")
        if args.playwright_json:
            layers.append("playwright")
            if args.playwright_json.is_file():
                results.update(playwright_status(json.loads(args.playwright_json.read_text(encoding="utf-8"))))
            else:
                errors.append(f"Playwright report not found: {args.playwright_json}")
    elif args.require_executed:
        p.error("--require-executed needs --junit-xml and/or --playwright-json")
    report = build_report(reqs, results, block, errors, args.require_executed, layers or None)

    if args.matrix:
        doc = args.matrix.read_text(encoding="utf-8")
        updated = splice_matrix(doc, matrix_markdown(build_report(reqs, None, block, errors)))
        if args.write:
            args.matrix.write_text(updated, encoding="utf-8")
        elif args.check and updated != doc:
            stale = f"{args.matrix} is stale: run traceability.py --matrix {args.matrix} --write"
            report["errors"].append(stale)
            report["blocking"].append(stale)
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
