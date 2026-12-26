"""Unit tests for the helpers split out of cli_gate.run_cli / generate_pr_markdown_report (S22)."""

import json

import pytest

import security_scanner
from cli_gate import (
    _apply_cli_overrides,
    _apply_evidence,
    _flaky_section,
    _ingest_reports,
    _merge_rag_report,
    _merge_security_report,
    _security_findings_section,
    _violations_section,
    build_arg_parser,
    generate_pr_markdown_report,
    run_cli,
)
from quality_gate import QualityGateInput, QualityGateResult


def _args(*argv):
    parser = build_arg_parser()
    return parser.parse_args(list(argv)), parser


def _result(**signals) -> QualityGateResult:
    return QualityGateResult(
        passed=True,
        total=1,
        passed_tests=1,
        failed_tests=0,
        skipped=0,
        failure_rate=0.0,
        policy_name="PRODUCTION_STRICT",
        signals=signals,
    )


def test_parser_help_keeps_option_order():
    help_text = build_arg_parser().format_help()
    order = [
        "--policy",
        "--junit-xml",
        "--playwright-json",
        "--rag-json",
        "--total",
        "--passed",
        "--failed",
        "--critical-defects",
        "--contract-failures",
        "--security-findings",
        "--task-checkpoint",
        "--security-json",
        "--critical-security",
        "--pci-violations",
        "--rag-score",
        "--rag-relevance",
        "--rag-citations",
        "--rag-refusal",
        "--quarantine",
        "--flaky-history",
        "--revision",
        "--traceability-json",
        "--mutation-json",
        "--output-markdown",
    ]
    positions = [help_text.index(f"  {opt}") for opt in order]
    assert positions == sorted(positions)


def test_parser_rag_aliases_share_destination():
    args, _ = _args(
        "--rag-groundedness",
        "0.5",
        "--rag-context-relevance",
        "0.6",
        "--rag-citation-accuracy",
        "0.7",
        "--rag-truthful-refusal",
        "0.8",
    )
    assert (args.rag_groundedness, args.rag_relevance, args.rag_citations, args.rag_refusal) == (0.5, 0.6, 0.7, 0.8)


def test_merge_rag_report_fills_counts_only_when_empty(tmp_path):
    rag = tmp_path / "rag.json"
    rag.write_text(
        json.dumps({"total_queries": 4, "passed_queries": 3, "failed_queries": 1, "metrics": {"groundedness": 0.9}}),
        encoding="utf-8",
    )
    empty = QualityGateInput()
    _merge_rag_report(empty, str(rag))
    assert (empty.total_tests, empty.passed_tests, empty.failed_tests) == (4, 3, 1)
    assert empty.rag_groundedness_score == 0.9

    existing = QualityGateInput(total_tests=10, passed_tests=10)
    _merge_rag_report(existing, str(rag))
    assert (existing.total_tests, existing.passed_tests) == (10, 10)
    assert existing.rag_groundedness_score == 0.9


def test_merge_security_report_keeps_larger_counts_and_appends_findings(tmp_path):
    sec = tmp_path / "sec.json"
    sec.write_text(
        json.dumps(
            {
                "vulnerabilities_count": 1,
                "critical_vulnerabilities": 0,
                "pci_dss_violations": 0,
                "findings": [{"category": "XSS"}],
            }
        ),
        encoding="utf-8",
    )
    gate_input = QualityGateInput(security_vulnerabilities=3, security_findings=[{"category": "OLD"}])
    _merge_security_report(gate_input, str(sec))
    assert gate_input.security_vulnerabilities == 3
    assert [f["category"] for f in gate_input.security_findings] == ["OLD", "XSS"]


def test_ingest_reports_ignores_missing_files(tmp_path):
    args, _ = _args("--junit-xml", str(tmp_path / "missing.xml"), "--rag-json", str(tmp_path / "missing.json"))
    gate_input = _ingest_reports(args)
    assert gate_input.total_tests == 0
    assert gate_input.rag_groundedness_score is None


def test_apply_cli_overrides_sets_counts_and_scores():
    args, _ = _args(
        "--total",
        "9",
        "--passed",
        "8",
        "--failed",
        "1",
        "--critical-defects",
        "2",
        "--security-findings",
        "4",
        "--pci-violations",
        "1",
        "--rag-score",
        "0.4",
    )
    gate_input = QualityGateInput(security_vulnerabilities=1)
    _apply_cli_overrides(gate_input, args)
    assert (gate_input.total_tests, gate_input.passed_tests, gate_input.failed_tests) == (9, 8, 1)
    assert gate_input.critical_defects == 2
    assert gate_input.security_vulnerabilities == 4
    assert gate_input.pci_dss_violations == 1
    assert gate_input.rag_groundedness_score == 0.4


def test_apply_evidence_missing_traceability_blocks(tmp_path, capsys):
    args, parser = _args("--traceability-json", str(tmp_path / "nope.json"))
    assert _apply_evidence(QualityGateInput(), args, parser) == 1
    assert "Quality gate BLOCKED: traceability report not found" in capsys.readouterr().err


def test_apply_evidence_flaky_history_needs_revision(tmp_path):
    args, parser = _args("--flaky-history", str(tmp_path / "h.json"))
    with pytest.raises(SystemExit) as exc:
        _apply_evidence(QualityGateInput(), args, parser)
    assert exc.value.code == 2


def test_apply_evidence_stops_at_first_missing_report(tmp_path, capsys):
    args, parser = _args(
        "--flaky-history", str(tmp_path / "h.json"), "--revision", "abc", "--mutation-json", str(tmp_path / "m.json")
    )
    assert _apply_evidence(QualityGateInput(), args, parser) == 1
    err = capsys.readouterr().err
    assert "flaky history not found" in err
    assert "mutation report" not in err


def test_apply_evidence_loads_mutation_report(tmp_path):
    report = tmp_path / "m.json"
    report.write_text(json.dumps({"score": 0.8, "modules": [{}], "regressions": [], "errors": []}), encoding="utf-8")
    args, parser = _args("--mutation-json", str(report))
    gate_input = QualityGateInput()
    assert _apply_evidence(gate_input, args, parser) is None
    assert gate_input.mutation_score == 0.8


def test_security_findings_section_truncates_after_ten():
    assert _security_findings_section([]) == ""
    findings = [{"category": "XSS", "severity": "HIGH", "location": f"/p{i}"} for i in range(12)]
    section = _security_findings_section(findings)
    assert "10. **[HIGH] XSS** (`/p9`)" in section
    assert "/p10" not in section
    assert section.endswith("*...and 2 more findings.*")


def test_flaky_section_notes_quarantine_state():
    assert _flaky_section(_result()) == ""
    section = _flaky_section(
        _result(flaky_test_ids=["a", "b"], quarantined_flaky_test_ids=["a"], quarantine_honored=True)
    )
    assert "- `a` (quarantined)" in section
    assert "- `b` (**not quarantined**)" in section
    unhonored = _flaky_section(_result(flaky_test_ids=["c"], quarantine_honored=False))
    assert "counted: this policy does not honor quarantine" in unhonored


def test_violations_section():
    assert "All quality gate invariants satisfied" in _violations_section([])
    assert _violations_section(["x", "y"]) == "\n#### ⚠️ Policy Violations Detected:\n- ❌ x\n- ❌ y\n"


SECURITY_ROWS = ("Security Findings", "Critical OWASP Flaws", "PCI DSS Violations")


def _security_rows(result) -> list[str]:
    lines = generate_pr_markdown_report(result).splitlines()
    return [next(line for line in lines if line.startswith(f"| **{name}** |")) for name in SECURITY_ROWS]


def test_security_rows_without_a_report_say_not_evaluated():
    assert _security_rows(_result()) == [f"| **{name}** | `N/A` | 0 | ➖ Not evaluated |" for name in SECURITY_ROWS]


def test_security_rows_with_a_clean_report_say_none_found():
    rows = _security_rows(_result(security_compliance_rate=1.0))
    assert rows == [f"| **{name}** | `0` | 0 | ✅ None found |" for name in SECURITY_ROWS]


def test_security_count_given_without_a_report_is_still_shown():
    rows = _security_rows(_result(security_vulnerabilities=2))
    assert rows[0] == "| **Security Findings** | `2` | 0 | ❌ Finding |"
    assert "Not evaluated" in rows[1] and "Not evaluated" in rows[2]


@pytest.mark.parametrize("policy", ["PRODUCTION_STRICT", "STAGING_STANDARD", "DEV_PR_FAST"])
def test_missing_security_report_does_not_change_the_exit_code(policy, capsys):
    counts = ["--policy", policy, "--total", "5", "--passed", "5", "--failed", "0"]
    assert run_cli(counts) == 0
    assert capsys.readouterr().out.count("➖ Not evaluated") == 5  # 3 security rows, traceability, mutation


@pytest.mark.parametrize(
    "report",
    [{}, [], None, {"status": "SECURE"}, {"findings": []}, {"total_scans": 0, "findings": []}, {"total_scans": "5"}],
)
def test_security_report_without_a_result_blocks_as_not_measured(tmp_path, capsys, report):
    path = tmp_path / "sec.json"
    path.write_text(json.dumps(report), encoding="utf-8")

    assert run_cli(["--total", "5", "--passed", "5", "--failed", "0", "--security-json", str(path)]) == 1
    captured = capsys.readouterr()
    assert "None found" not in captured.out
    assert captured.err == (
        f"Quality gate BLOCKED: payload pattern check not measured, the report holds no result: {path}\n"
    )


def test_the_report_that_ci_writes_is_measured(tmp_path, capsys):
    path = tmp_path / "sec.json"
    assert security_scanner.run_cli(["--mode", "gate", "--output-json", str(path)]) == 0
    capsys.readouterr()

    assert run_cli(["--total", "5", "--passed", "5", "--failed", "0", "--security-json", str(path)]) == 0
    assert capsys.readouterr().out.count("✅ None found") == 3
