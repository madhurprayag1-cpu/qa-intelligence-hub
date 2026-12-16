"""Unit tests for qa-engine/traceability.py (requirement-to-test traceability gate)."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "qa-engine"))
import traceability as tr  # noqa: E402

REPO = Path(__file__).resolve().parents[2]


def _repo(tmp_path, requirements, py="", spec=""):
    (tmp_path / "requirements").mkdir()
    reg = tmp_path / "requirements" / "registry.json"
    reg.write_text(json.dumps({"requirements": requirements}), encoding="utf-8")
    (tmp_path / "tests" / "api").mkdir(parents=True)
    (tmp_path / "tests" / "ui").mkdir(parents=True)
    (tmp_path / "tests" / "api" / "test_pay.py").write_text(py, encoding="utf-8")
    (tmp_path / "tests" / "ui" / "pay.spec.ts").write_text(spec, encoding="utf-8")
    return reg


PY = """import pytest

@pytest.mark.requirement("REQ-PAY-001")
@pytest.mark.parametrize("m", ["a", "b"])
def test_pay(m):
    pass

@pytest.mark.requirement("REQ-PAY-001", "REQ-REF-001")
class TestRefund:
    def test_refund(self):
        pass

def test_untagged():
    pass
"""
SPEC = """test("pays with 3DS", { tag: ["@REQ-PAY-001"] }, async ({ page }) => {});
test("untagged", async ({ page }) => {});
"""
REQS = [
    {"id": "REQ-PAY-001", "title": "Pay", "risk": "HIGH"},
    {"id": "REQ-REF-001", "title": "Refund", "risk": "MEDIUM"},
]


def test_scan_finds_function_class_and_playwright_tags(tmp_path):
    _repo(tmp_path, REQS, PY, SPEC)
    links = tr.scan_tests(tmp_path)
    assert links == {
        "tests/api/test_pay.py::test_pay": ["REQ-PAY-001"],
        "tests/api/test_pay.py::TestRefund::test_refund": ["REQ-PAY-001", "REQ-REF-001"],
        "tests/ui/pay.spec.ts::pays with 3DS": ["REQ-PAY-001"],
    }


def test_high_risk_requirement_without_tests_blocks(tmp_path):
    reg = _repo(
        tmp_path,
        REQS
        + [{"id": "REQ-NEW-001", "title": "New", "risk": "HIGH"}, {"id": "REQ-LOW-001", "title": "Low", "risk": "LOW"}],
        PY,
        SPEC,
    )
    js = tmp_path / "out.json"
    assert tr.main(["--registry", str(reg), "--root", str(tmp_path), "--output-json", str(js)]) == 1
    report = json.loads(js.read_text())
    assert report["blocking"] == ["REQ-NEW-001 (HIGH) has no linked tests"]
    # The block list is configurable: LOW only blocks when asked.
    assert tr.main(["--registry", str(reg), "--root", str(tmp_path), "--block-risk", "LOW"]) == 1
    assert tr.main(["--registry", str(reg), "--root", str(tmp_path), "--block-risk", "CRITICAL"]) == 0


def test_unknown_requirement_tag_blocks(tmp_path):
    reg = _repo(tmp_path, REQS[:1], PY, SPEC)
    js = tmp_path / "out.json"
    assert tr.main(["--registry", str(reg), "--root", str(tmp_path), "--output-json", str(js)]) == 1
    assert "unknown requirement REQ-REF-001" in json.loads(js.read_text())["blocking"][0]


@pytest.mark.parametrize(
    "bad",
    [
        [{"id": "PAY-1", "title": "x", "risk": "HIGH"}],
        [{"id": "REQ-A-1", "title": "x", "risk": "SEVERE"}],
        [{"id": "REQ-A-1", "title": "x", "risk": "HIGH"}, {"id": "REQ-A-1", "title": "y", "risk": "LOW"}],
    ],
)
def test_invalid_registry_is_rejected(tmp_path, bad):
    reg = _repo(tmp_path, bad)
    assert tr.main(["--registry", str(reg), "--root", str(tmp_path)]) == 2


def test_executed_status_from_junit_and_playwright(tmp_path):
    reg = _repo(tmp_path, REQS, PY, SPEC)
    junit = tmp_path / "j.xml"
    junit.write_text(
        "<testsuites><testsuite>"
        '<testcase classname="tests.api.test_pay" name="test_pay[a]"/>'
        '<testcase classname="tests.api.test_pay" name="test_pay[b]"/>'
        '<testcase classname="tests.api.test_pay.TestRefund" name="test_refund"><failure message="x"/></testcase>'
        "</testsuite></testsuites>",
        encoding="utf-8",
    )
    pw = tmp_path / "pw.json"
    pw.write_text(
        json.dumps(
            {
                "suites": [
                    {
                        "file": "pay.spec.ts",
                        "specs": [{"file": "pay.spec.ts", "title": "pays with 3DS", "tests": [{"status": "flaky"}]}],
                    }
                ]
            }
        )
    )
    js = tmp_path / "out.json"
    tr.main(
        [
            "--registry",
            str(reg),
            "--root",
            str(tmp_path),
            "--junit-xml",
            str(junit),
            "--playwright-json",
            str(pw),
            "--output-json",
            str(js),
        ]
    )
    rows = {r["id"]: r for r in json.loads(js.read_text())["requirements"]}
    assert rows["REQ-PAY-001"]["status"] == "FAILING"  # TestRefund failed
    assert rows["REQ-PAY-001"]["executed"]["tests/ui/pay.spec.ts::pays with 3DS"] == "passed"
    assert rows["REQ-REF-001"]["status"] == "FAILING"


def test_linked_but_not_executed_is_not_covered():
    req = tr.Requirement("REQ-X-1", "x", "HIGH", tests=["tests/a/test_b.py::test_c"])
    assert tr.requirement_status(req, {}) == "NOT EXECUTED"
    assert tr.requirement_status(req, {"tests/a/test_b.py::test_c": "skipped"}) == "NOT EXECUTED"
    assert tr.requirement_status(req, {"tests/a/test_b.py::test_c": "passed"}) == "COVERED"


def test_matrix_write_then_check_detects_staleness(tmp_path):
    reg = _repo(tmp_path, REQS, PY, SPEC)
    matrix = tmp_path / "COVERAGE_MATRIX.md"
    matrix.write_text("# Coverage Matrix\n\nPolicy text.\n", encoding="utf-8")
    base = ["--registry", str(reg), "--root", str(tmp_path), "--matrix", str(matrix)]
    assert tr.main(base + ["--write"]) == 0
    assert "Policy text." in matrix.read_text() and tr.BEGIN in matrix.read_text()
    assert tr.main(base + ["--check"]) == 0
    (tmp_path / "tests" / "api" / "test_pay.py").write_text(
        PY.replace('REQ-PAY-001")\n@pytest.mark.param', 'REQ-REF-001")\n@pytest.mark.param')
    )
    assert tr.main(base + ["--check"]) == 1


def test_repository_matrix_is_current_and_high_risk_requirements_are_linked():
    """The committed COVERAGE_MATRIX.md matches the tags in the repository."""
    assert tr.main(["--matrix", str(REPO / "COVERAGE_MATRIX.md"), "--check"]) == 0


def _junit(tmp_path, cases):
    junit = tmp_path / "j.xml"
    junit.write_text("<testsuites><testsuite>" + "".join(cases) + "</testsuite></testsuites>", encoding="utf-8")
    return junit


def test_require_executed_blocks_high_risk_requirement_whose_tests_did_not_run(tmp_path):
    reg = _repo(tmp_path, REQS, PY, SPEC)
    junit = _junit(
        tmp_path,
        [
            '<testcase classname="tests.api.test_pay" name="test_pay[a]"><skipped/></testcase>',
            '<testcase classname="tests.api.test_pay.TestRefund" name="test_refund"><skipped/></testcase>',
        ],
    )
    js = tmp_path / "out.json"
    base = ["--registry", str(reg), "--root", str(tmp_path), "--junit-xml", str(junit), "--output-json", str(js)]
    # Without --require-executed, linked-but-skipped is reported, not blocked.
    assert tr.main(base) == 0
    assert tr.main(base + ["--require-executed"]) == 1
    report = json.loads(js.read_text())
    assert report["gaps"] == [{"id": "REQ-PAY-001", "risk": "HIGH", "status": "NOT EXECUTED"}]
    assert report["blocking"] == ["REQ-PAY-001 (HIGH) has linked tests but none ran in this run"]


def test_require_executed_blocks_failing_high_risk_requirement(tmp_path):
    reg = _repo(tmp_path, REQS, PY, SPEC)
    junit = _junit(tmp_path, ['<testcase classname="tests.api.test_pay" name="test_pay[a]"><failure/></testcase>'])
    assert (
        tr.main(["--registry", str(reg), "--root", str(tmp_path), "--junit-xml", str(junit), "--require-executed"]) == 1
    )


def test_only_layers_with_results_are_judged(tmp_path):
    reqs = REQS + [{"id": "REQ-UI-001", "title": "UI only", "risk": "HIGH"}]
    spec = SPEC + 'test("ui only", { tag: "@REQ-UI-001" }, async () => {});\n'
    reg = _repo(tmp_path, reqs, PY, spec)
    junit = _junit(
        tmp_path,
        [
            '<testcase classname="tests.api.test_pay" name="test_pay[a]"/>',
            '<testcase classname="tests.api.test_pay.TestRefund" name="test_refund"/>',
        ],
    )
    js = tmp_path / "out.json"
    assert (
        tr.main(
            [
                "--registry",
                str(reg),
                "--root",
                str(tmp_path),
                "--junit-xml",
                str(junit),
                "--require-executed",
                "--output-json",
                str(js),
            ]
        )
        == 0
    )
    rows = {r["id"]: r["status"] for r in json.loads(js.read_text())["requirements"]}
    assert rows == {"REQ-PAY-001": "COVERED", "REQ-REF-001": "COVERED", "REQ-UI-001": "LINKED"}


def test_missing_requested_report_fails_closed(tmp_path):
    reg = _repo(tmp_path, REQS, PY, SPEC)
    js = tmp_path / "out.json"
    assert (
        tr.main(
            [
                "--registry",
                str(reg),
                "--root",
                str(tmp_path),
                "--junit-xml",
                str(tmp_path / "nope.xml"),
                "--require-executed",
                "--output-json",
                str(js),
            ]
        )
        == 1
    )
    assert any("JUnit report not found" in e for e in json.loads(js.read_text())["errors"])


def test_require_executed_needs_results(tmp_path):
    reg = _repo(tmp_path, REQS, PY, SPEC)
    with pytest.raises(SystemExit):
        tr.main(["--registry", str(reg), "--root", str(tmp_path), "--require-executed"])


def test_playwright_scanner_is_linear_on_unterminated_escapes(tmp_path):
    """CodeQL py/redos regression: no regex backtracking over long backslash runs."""
    spec = tmp_path / "x.spec.ts"
    spec.write_text('test("' + "\\a" * 20000, encoding="utf-8")
    assert tr.scan_playwright(spec, "tests/ui/x.spec.ts") == {}


@pytest.mark.parametrize("spec_file", ["pay.spec.ts", "tests/ui/pay.spec.ts", "./pay.spec.ts"])
def test_playwright_spec_path_relative_to_testdir_or_repo_root(spec_file):
    report = {"suites": [{"specs": [{"file": spec_file, "title": "t", "tests": [{"status": "expected"}]}]}]}
    assert tr.playwright_status(report) == {"tests/ui/pay.spec.ts::t": "passed"}


def test_stale_matrix_is_reported_as_error_for_the_quality_gate(tmp_path):
    reg = _repo(tmp_path, REQS, PY, SPEC)
    matrix = tmp_path / "COVERAGE_MATRIX.md"
    matrix.write_text("# Coverage Matrix\n", encoding="utf-8")
    js = tmp_path / "out.json"
    assert (
        tr.main(
            [
                "--registry",
                str(reg),
                "--root",
                str(tmp_path),
                "--matrix",
                str(matrix),
                "--check",
                "--output-json",
                str(js),
            ]
        )
        == 1
    )
    assert "is stale" in json.loads(js.read_text())["errors"][0]


GROUPED_SPEC = """import { test } from "@playwright/test";
// test("commented out", { tag: "@REQ-BAD-001" }, async () => {});
test.describe("Checkout", { tag: ["@REQ-PAY-001"] }, () => {
  test("pays", async ({ page }) => { const s = "test('fake', { tag: '@REQ-BAD-002' })"; });
  test.describe("Refunds", () => {
    test("pays", { tag: "@REQ-REF-001" }, async () => {});
  });
});
test.describe("Other", () => {
  test("pays", async () => {});
  test("say \\"hi\\"", { tag: ["@REQ-REF-001"] }, async () => {});
});
"""


def test_playwright_group_tags_duplicates_escapes_and_literals(tmp_path):
    _repo(tmp_path, REQS, "", GROUPED_SPEC)
    assert tr.scan_tests(tmp_path) == {
        "tests/ui/pay.spec.ts::Checkout > pays": ["REQ-PAY-001"],
        "tests/ui/pay.spec.ts::Checkout > Refunds > pays": ["REQ-PAY-001", "REQ-REF-001"],
        'tests/ui/pay.spec.ts::Other > say "hi"': ["REQ-REF-001"],
    }


def test_playwright_report_keys_match_source_keys(tmp_path):
    reg = _repo(tmp_path, REQS, "", GROUPED_SPEC)
    report = {
        "suites": [
            {
                "title": "pay.spec.ts",
                "file": "pay.spec.ts",
                "specs": [],
                "suites": [
                    {
                        "title": "Checkout",
                        "file": "pay.spec.ts",
                        "specs": [{"title": "pays", "file": "pay.spec.ts", "tests": [{"status": "expected"}]}],
                        "suites": [
                            {
                                "title": "Refunds",
                                "file": "pay.spec.ts",
                                "specs": [
                                    {"title": "pays", "file": "pay.spec.ts", "tests": [{"status": "unexpected"}]}
                                ],
                            }
                        ],
                    },
                    {
                        "title": "Other",
                        "file": "pay.spec.ts",
                        "specs": [
                            {"title": "pays", "file": "pay.spec.ts", "tests": [{"status": "expected"}]},
                            {"title": 'say "hi"', "file": "pay.spec.ts", "tests": [{"status": "expected"}]},
                        ],
                    },
                ],
            }
        ]
    }
    pw = tmp_path / "pw.json"
    pw.write_text(json.dumps(report), encoding="utf-8")
    js = tmp_path / "out.json"
    assert (
        tr.main(
            [
                "--registry",
                str(reg),
                "--root",
                str(tmp_path),
                "--playwright-json",
                str(pw),
                "--require-executed",
                "--output-json",
                str(js),
            ]
        )
        == 1
    )
    rows = {r["id"]: r for r in json.loads(js.read_text())["requirements"]}
    # The failing nested duplicate-title test is not hidden by the passing one.
    assert rows["REQ-PAY-001"]["status"] == "FAILING"
    assert rows["REQ-REF-001"]["executed"]['tests/ui/pay.spec.ts::Other > say "hi"'] == "passed"
