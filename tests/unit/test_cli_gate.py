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
        "--policy", "PRODUCTION_STRICT",
        "--total", "50",
        "--passed", "50",
        "--failed", "0",
        "--critical-defects", "0",
        "--contract-failures", "0",
        "--security-findings", "0",
        "--rag-score", "0.95",
        "--output-markdown", str(report_file),
    ]

    exit_code = run_cli(args)
    assert exit_code == 0
    assert report_file.exists()
    content = report_file.read_text(encoding="utf-8")
    assert "APPROVED" in content


def test_run_cli_exit_code_one_on_violation(tmp_path):
    report_file = tmp_path / "pr_gate_fail.md"
    args = [
        "--policy", "PRODUCTION_STRICT",
        "--total", "50",
        "--passed", "48",
        "--failed", "2",
        "--critical-defects", "1",
        "--output-markdown", str(report_file),
    ]

    exit_code = run_cli(args)
    assert exit_code == 1
    assert report_file.exists()
    content = report_file.read_text(encoding="utf-8")
    assert "BLOCKED" in content


def test_run_cli_with_junit_xml(tmp_path):
    xml_file = tmp_path / "junit_sample.xml"
    xml_file.write_text("""<?xml version="1.0" encoding="utf-8"?>
<testsuites>
  <testsuite name="pytest" tests="20" errors="0" failures="0" skipped="0">
  </testsuite>
</testsuites>
""", encoding="utf-8")

    args = [
        "--policy", "PRODUCTION_STRICT",
        "--junit-xml", str(xml_file),
    ]

    exit_code = run_cli(args)
    assert exit_code == 0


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
    code = run_cli(["--policy", policy, "--total", "10", "--passed", "10", "--failed", "0",
                    "--traceability-json", report, "--output-markdown", str(out)])
    assert code == 1
    text = out.read_text(encoding="utf-8")
    assert "REQ-PAY-001 (HIGH): NO TESTS" in text
    assert "Untested High-Risk Requirements" in text and "❌ Gap" in text


def test_traceability_report_without_gaps_passes(tmp_path):
    out = tmp_path / "gate.md"
    assert run_cli(["--total", "10", "--passed", "10", "--failed", "0",
                    "--traceability-json", _trace_report(tmp_path, []), "--output-markdown", str(out)]) == 0
    assert "✅ Traced" in out.read_text(encoding="utf-8")


def test_traceability_errors_block(tmp_path):
    report = _trace_report(tmp_path, [], ["tests/a.py::test_b references unknown requirement REQ-X-1"])
    assert run_cli(["--total", "10", "--passed", "10", "--failed", "0", "--traceability-json", report]) == 1


def test_missing_traceability_report_fails_closed(tmp_path):
    assert run_cli(["--total", "10", "--passed", "10", "--failed", "0",
                    "--traceability-json", str(tmp_path / "missing.json")]) == 1


def test_traceability_not_evaluated_without_report():
    result = evaluate_policy_gate(QualityGateInput(total_tests=1, passed_tests=1),
                                  PRESET_POLICIES["PRODUCTION_STRICT"])
    assert result.passed and result.signals["untested_high_risk_requirements"] is None
    assert "Not evaluated" in generate_pr_markdown_report(result)


def test_failed_traceability_report_is_never_approved(tmp_path):
    import json
    path = tmp_path / "t.json"
    path.write_text(json.dumps({"passed": False, "gaps": [], "errors": [],
                                "blocking": ["COVERAGE_MATRIX.md is stale"]}), encoding="utf-8")
    out = tmp_path / "gate.md"
    assert run_cli(["--total", "10", "--passed", "10", "--failed", "0",
                    "--traceability-json", str(path), "--output-markdown", str(out)]) == 1
    assert "COVERAGE_MATRIX.md is stale" in out.read_text(encoding="utf-8")
