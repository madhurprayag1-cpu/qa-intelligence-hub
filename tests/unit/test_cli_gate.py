import sys
from pathlib import Path
import pytest

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_REPO_ROOT / "qa-engine") not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT / "qa-engine"))

from cli_gate import generate_pr_markdown_report, run_cli
from quality_gate import PRESET_POLICIES, QualityGateInput, evaluate_policy_gate


def test_generate_pr_markdown_report_passed():
    inp = QualityGateInput(
        total_tests=100,
        passed_tests=100,
        failed_tests=0,
        critical_defects=0,
        contract_failures=0,
        security_vulnerabilities=0,
        rag_groundedness_score=0.96,
    )
    result = evaluate_policy_gate(inp, PRESET_POLICIES["PRODUCTION_STRICT"])
    report = generate_pr_markdown_report(result)

    assert "APPROVED" in report
    assert "Pass Rate" in report
    assert "100.0%" in report
    assert "RAG Groundedness" in report
    assert "All quality gate invariants satisfied" in report


def test_generate_pr_markdown_report_blocked():
    inp = QualityGateInput(
        total_tests=100,
        passed_tests=92,
        failed_tests=8,
        critical_defects=1,
        contract_failures=1,
        security_vulnerabilities=0,
        rag_groundedness_score=0.60,
    )
    result = evaluate_policy_gate(inp, PRESET_POLICIES["PRODUCTION_STRICT"])
    report = generate_pr_markdown_report(result)

    assert "BLOCKED" in report
    assert "Policy Violations Detected" in report
    assert "Pass rate 92.0% is below required minimum" in report
    assert "Found 1 critical defects" in report


def test_run_cli_exit_code_zero(tmp_path):
    report_file = tmp_path / "pr_gate_report.md"
    args = [
        "--policy",
        "PRODUCTION_STRICT",
        "--total",
        "50",
        "--passed",
        "50",
        "--failed",
        "0",
        "--critical-defects",
        "0",
        "--contract-failures",
        "0",
        "--security-findings",
        "0",
        "--rag-score",
        "0.95",
        "--output-markdown",
        str(report_file),
    ]

    exit_code = run_cli(args)
    assert exit_code == 0  # qa-evidence: synthetic scalar
    assert report_file.exists()
    content = report_file.read_text(encoding="utf-8")
    assert "APPROVED" in content


def test_run_cli_exit_code_one_on_violation(tmp_path):
    report_file = tmp_path / "pr_gate_fail.md"
    args = [
        "--policy",
        "PRODUCTION_STRICT",
        "--total",
        "50",
        "--passed",
        "48",
        "--failed",
        "2",
        "--critical-defects",
        "1",
        "--output-markdown",
        str(report_file),
    ]

    exit_code = run_cli(args)
    assert exit_code == 1  # qa-evidence: synthetic scalar
    assert report_file.exists()
    content = report_file.read_text(encoding="utf-8")
    assert "BLOCKED" in content


def test_run_cli_with_junit_xml(tmp_path):
    xml_file = tmp_path / "junit_sample.xml"
    xml_file.write_text(
        """<?xml version="1.0" encoding="utf-8"?>
<testsuites>
  <testsuite name="pytest" tests="20" errors="0" failures="0" skipped="0">
  </testsuite>
</testsuites>
""",
        encoding="utf-8",
    )

    args = [
        "--policy",
        "PRODUCTION_STRICT",
        "--junit-xml",
        str(xml_file),
    ]

    exit_code = run_cli(args)
    assert exit_code == 0  # qa-evidence: synthetic scalar


def _trace_report(tmp_path, gaps, errors=()):
    import json

    path = tmp_path / "traceability.json"
    path.write_text(json.dumps({"gaps": gaps, "errors": list(errors)}), encoding="utf-8")
    return str(path)


@pytest.mark.parametrize("policy", sorted(PRESET_POLICIES))
def test_every_policy_blocks_untested_high_risk_requirements(tmp_path, policy):
    """No preset may release with a high-risk requirement that has no executed test."""
    report = _trace_report(tmp_path, [{"id": "REQ-PAY-001", "risk": "HIGH", "status": "NO TESTS"}])
    out = tmp_path / "gate.md"
    code = run_cli(
        [
            "--policy",
            policy,
            "--total",
            "10",
            "--passed",
            "10",
            "--failed",
            "0",
            "--traceability-json",
            report,
            "--output-markdown",
            str(out),
        ]
    )
    assert code == 1  # qa-evidence: synthetic scalar
    text = out.read_text(encoding="utf-8")
    assert "REQ-PAY-001 (HIGH): NO TESTS" in text
    assert "Untested High-Risk Requirements" in text and "❌ Gap" in text


def test_traceability_report_without_gaps_passes(tmp_path):
    out = tmp_path / "gate.md"
    assert (
        run_cli(
            [
                "--total",
                "10",
                "--passed",
                "10",
                "--failed",
                "0",
                "--traceability-json",
                _trace_report(tmp_path, []),
                "--output-markdown",
                str(out),
            ]
        )
        == 0
    )
    assert "✅ Traced" in out.read_text(encoding="utf-8")


def test_traceability_errors_block(tmp_path):
    report = _trace_report(tmp_path, [], ["tests/a.py::test_b references unknown requirement REQ-X-1"])
    assert run_cli(["--total", "10", "--passed", "10", "--failed", "0", "--traceability-json", report]) == 1


def test_missing_traceability_report_fails_closed(tmp_path):
    assert (
        run_cli(
            ["--total", "10", "--passed", "10", "--failed", "0", "--traceability-json", str(tmp_path / "missing.json")]
        )
        == 1
    )


def test_traceability_not_evaluated_without_report():
    result = evaluate_policy_gate(QualityGateInput(total_tests=1, passed_tests=1), PRESET_POLICIES["PRODUCTION_STRICT"])
    assert result.passed and result.signals["untested_high_risk_requirements"] is None
    assert "Not evaluated" in generate_pr_markdown_report(result)


def test_failed_traceability_report_is_never_approved(tmp_path):
    import json

    path = tmp_path / "t.json"
    path.write_text(
        json.dumps({"passed": False, "gaps": [], "errors": [], "blocking": ["COVERAGE_MATRIX.md is stale"]}),
        encoding="utf-8",
    )
    out = tmp_path / "gate.md"
    assert (
        run_cli(
            [
                "--total",
                "10",
                "--passed",
                "10",
                "--failed",
                "0",
                "--traceability-json",
                str(path),
                "--output-markdown",
                str(out),
            ]
        )
        == 1
    )
    assert "COVERAGE_MATRIX.md is stale" in out.read_text(encoding="utf-8")


def _mutation_report(tmp_path, score, regressions=(), errors=(), passed=None):
    import json

    path = tmp_path / "mutation.json"
    data = {
        "score": score,
        "regressions": list(regressions),
        "errors": list(errors),
        "modules": [{"path": "qa-engine/quality_gate.py"}],
    }
    if passed is not None:
        data["passed"] = passed
    path.write_text(json.dumps(data), encoding="utf-8")
    return str(path)


@pytest.mark.parametrize("policy", sorted(PRESET_POLICIES))
def test_mutation_score_below_policy_floor_blocks(tmp_path, policy):
    floor = PRESET_POLICIES[policy].min_mutation_score
    assert floor > 0, "every preset must set a mutation score floor"
    out = tmp_path / "gate.md"
    code = run_cli(
        [
            "--policy",
            policy,
            "--total",
            "10",
            "--passed",
            "10",
            "--failed",
            "0",
            "--mutation-json",
            _mutation_report(tmp_path, floor - 0.01),
            "--output-markdown",
            str(out),
        ]
    )
    assert code == 1  # qa-evidence: synthetic scalar
    text = out.read_text(encoding="utf-8")
    assert "Mutation Score" in text and "❌ Weak tests" in text


@pytest.mark.parametrize("policy", sorted(PRESET_POLICIES))
def test_mutation_score_at_policy_floor_passes(tmp_path, policy):
    floor = PRESET_POLICIES[policy].min_mutation_score
    out = tmp_path / "gate.md"
    assert (
        run_cli(
            [
                "--policy",
                policy,
                "--total",
                "10",
                "--passed",
                "10",
                "--failed",
                "0",
                "--mutation-json",
                _mutation_report(tmp_path, floor),
                "--output-markdown",
                str(out),
            ]
        )
        == 0
    )
    assert "✅ Tests catch bugs" in out.read_text(encoding="utf-8")


def test_mutation_module_regression_blocks_even_with_high_overall_score(tmp_path):
    report = _mutation_report(tmp_path, 0.99, regressions=["qa-engine/x.py: 40.0% is below its floor 60.0%"])
    out = tmp_path / "gate.md"
    assert (
        run_cli(
            [
                "--total",
                "10",
                "--passed",
                "10",
                "--failed",
                "0",
                "--mutation-json",
                report,
                "--output-markdown",
                str(out),
            ]
        )
        == 1
    )
    assert "Mutation testing: qa-engine/x.py: 40.0% is below its floor 60.0%" in out.read_text(encoding="utf-8")


def test_missing_mutation_report_fails_closed(tmp_path):
    assert (
        run_cli(["--total", "10", "--passed", "10", "--failed", "0", "--mutation-json", str(tmp_path / "missing.json")])
        == 1
    )


def test_failed_mutation_report_without_reason_is_never_approved(tmp_path):
    report = _mutation_report(tmp_path, 0.99, passed=False)
    assert run_cli(["--total", "10", "--passed", "10", "--failed", "0", "--mutation-json", report]) == 1


def test_mutation_report_with_modules_but_no_score_blocks(tmp_path):
    report = _mutation_report(tmp_path, None)
    assert run_cli(["--total", "10", "--passed", "10", "--failed", "0", "--mutation-json", report]) == 1


def test_empty_diff_scope_mutation_report_passes(tmp_path):
    import json

    path = tmp_path / "mutation.json"
    path.write_text(
        json.dumps({"passed": True, "score": None, "modules": [], "regressions": [], "errors": []}), encoding="utf-8"
    )
    out = tmp_path / "gate.md"
    assert (
        run_cli(
            [
                "--total",
                "10",
                "--passed",
                "10",
                "--failed",
                "0",
                "--mutation-json",
                str(path),
                "--output-markdown",
                str(out),
            ]
        )
        == 0
    )
    assert "Mutation Score** | `N/A`" in out.read_text(encoding="utf-8")


def test_mutation_not_evaluated_without_report():
    result = evaluate_policy_gate(QualityGateInput(total_tests=1, passed_tests=1), PRESET_POLICIES["PRODUCTION_STRICT"])
    assert result.passed and result.signals["mutation_score"] is None
    assert "| **Mutation Score** | `N/A` |" in generate_pr_markdown_report(result)
