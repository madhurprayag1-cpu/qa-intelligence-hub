"""Boundary and parser tests for the release-gate decision code.

These tests pin the exact verdict-changing behaviour of qa-engine/quality_gate.py
and the signal ingestion in qa-engine/cli_gate.py run_cli, so that mutation
testing (qa-engine/mutation_gate.py) can tell "the tests catch a wrong
comparison/count/fallback" from "the tests merely execute the code".

All data is synthetic and deterministic.
"""

import json
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_REPO_ROOT / "qa-engine") not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT / "qa-engine"))

import cli_gate
from tests.unit.gate_threshold_observation import decision, record
import flaky_tests as ft
from cli_gate import parse_traceability_json, run_cli
from quality_gate import (
    PRESET_POLICIES,
    QualityGateInput,
    evaluate_gate,
    evaluate_policy_gate,
    parse_junit_xml,
    parse_playwright_json,
    parse_rag_eval_json,
    parse_security_scan_json,
)

POLICY_NAMES = sorted(PRESET_POLICIES)
SHA = "c" * 40


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def at_threshold_input(policy) -> QualityGateInput:
    """Every signal sits exactly on the policy threshold: the gate must pass."""
    passed = round(policy.min_pass_rate * 100)
    return QualityGateInput(
        total_tests=100,
        passed_tests=passed,
        failed_tests=100 - passed,
        critical_defects=policy.max_critical_defects,
        contract_failures=policy.max_contract_failures,
        security_vulnerabilities=policy.max_security_vulnerabilities,
        critical_security_vulnerabilities=policy.max_critical_security_vulnerabilities,
        pci_dss_violations=policy.max_pci_dss_violations,
        security_compliance_rate=policy.min_security_compliance_rate,
        flaky_tests=policy.max_flaky_tests,
        untested_high_risk_requirements=[f"REQ-{i}" for i in range(policy.max_untested_high_risk_requirements)],
        mutation_score=policy.min_mutation_score,
        rag_groundedness_score=policy.min_rag_groundedness,
        rag_context_relevance_score=policy.min_rag_context_relevance,
        rag_citation_accuracy_score=policy.min_rag_citation_accuracy,
        rag_truthful_refusal_score=policy.min_rag_truthful_refusal,
    )


def _nudge(field, delta):
    def apply(inp, p):
        setattr(inp, field, getattr(inp, field) + delta)

    return apply


def _below_pass_rate(inp, p):
    # One passing test becomes skipped: pass rate drops, failure rate unchanged.
    inp.passed_tests -= 1
    inp.skipped_tests += 1


def _extra_gap(inp, p):
    inp.untested_high_risk_requirements = inp.untested_high_risk_requirements + ["REQ-EXTRA"]


EPS = 0.01
JUST_BEYOND = {
    "pass rate": (_below_pass_rate, "Pass rate "),
    "failure rate": (_nudge("failed_tests", 1), "Failure rate "),
    "critical defects": (_nudge("critical_defects", 1), "Found {} critical defects"),
    "contract failures": (_nudge("contract_failures", 1), "API contract failures"),
    "security findings": (_nudge("security_vulnerabilities", 1), "security findings, maximum"),
    "critical security": (_nudge("critical_security_vulnerabilities", 1), "critical security findings"),
    "pci": (_nudge("pci_dss_violations", 1), "PCI DSS cardholder data violations"),
    "compliance": (_nudge("security_compliance_rate", -EPS), "Security compliance rate"),
    "flaky": (_nudge("flaky_tests", 1), "flaky tests, threshold"),
    "traceability": (_extra_gap, "high-risk requirements without executed passing tests"),
    "mutation": (_nudge("mutation_score", -EPS), "Mutation score "),
    "groundedness": (_nudge("rag_groundedness_score", -EPS), "RAG groundedness score"),
    "relevance": (_nudge("rag_context_relevance_score", -EPS), "RAG context relevance score"),
    "citations": (_nudge("rag_citation_accuracy_score", -EPS), "RAG citation accuracy score"),
    "refusal": (_nudge("rag_truthful_refusal_score", -EPS), "RAG truthful refusal score"),
}


def run_capture(monkeypatch, args):
    """Run the CLI and capture the QualityGateInput and result it evaluated."""
    seen = {}
    real = cli_gate.evaluate_policy_gate

    def spy(inp, policy=None):
        seen["input"] = inp
        seen["result"] = real(inp, policy=policy)
        return seen["result"]

    monkeypatch.setattr(cli_gate, "evaluate_policy_gate", spy)
    code = run_cli(args)
    return code, seen.get("input"), seen.get("result")


def write_json(tmp_path, name, data):
    path = tmp_path / name
    path.write_text(json.dumps(data), encoding="utf-8")
    return str(path)


def write_junit(tmp_path, tests, failures=0, errors=0, skipped=0, name="junit.xml"):
    path = tmp_path / name
    path.write_text(
        f'<testsuite tests="{tests}" failures="{failures}" errors="{errors}" skipped="{skipped}"/>',
        encoding="utf-8",
    )
    return str(path)


def pw_report(statuses, stats=None):
    """Minimal Playwright JSON report: one file suite with one spec per test title."""
    specs = [
        {"title": title, "file": "cart.spec.ts", "tests": [{"projectName": "chromium", "status": status}]}
        for title, status in statuses.items()
    ]
    if stats is None:
        stats = {k: sum(s == k for s in statuses.values()) for k in ("expected", "unexpected", "flaky", "skipped")}
    return {"stats": stats, "suites": [{"title": "cart.spec.ts", "file": "cart.spec.ts", "specs": specs}]}


def pw_id(title):
    return f"playwright::cart.spec.ts::[chromium] > {title}"


# --------------------------------------------------------------------------- #
# evaluate_policy_gate: thresholds per preset
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("policy_name", POLICY_NAMES)
def test_every_signal_exactly_at_threshold_passes(policy_name, request):
    p = PRESET_POLICIES[policy_name]
    inp = at_threshold_input(p)
    result = evaluate_policy_gate(inp, p)
    record(request, policy_name, [decision(inp, result)])
    assert result.violations == []
    assert result.passed is True and result.status == "PASSED"
    assert result.policy_name == policy_name
    assert result.pass_rate == p.min_pass_rate
    assert result.failure_rate == pytest.approx(1 - p.min_pass_rate)


@pytest.mark.parametrize("policy_name", POLICY_NAMES)
@pytest.mark.parametrize("signal", sorted(JUST_BEYOND))
def test_each_signal_just_beyond_threshold_blocks(policy_name, signal, request):
    p = PRESET_POLICIES[policy_name]
    inp = at_threshold_input(p)
    mutate, expected = JUST_BEYOND[signal]
    mutate(inp, p)
    result = evaluate_policy_gate(inp, p)
    record(request, policy_name, [decision(inp, result)])
    assert result.passed is False and result.status == "FAILED"
    assert len(result.violations) == 1, result.violations
    assert expected.format(inp.critical_defects) in result.violations[0]


@pytest.mark.parametrize("policy_name", POLICY_NAMES)
def test_minimum_suite_size_boundary(policy_name):
    p = PRESET_POLICIES[policy_name]
    assert p.min_total_tests == 1
    ok = evaluate_policy_gate(QualityGateInput(total_tests=1, passed_tests=1), p)
    assert ok.passed and ok.pass_rate == 1.0 and ok.failure_rate == 0.0

    empty = evaluate_policy_gate(QualityGateInput(), p)
    assert empty.passed is False
    assert empty.pass_rate == 0.0 and empty.failure_rate == 1.0
    assert empty.violations[0] == "Suite contains 0 tests, below minimum required 1"
    assert len(empty.violations) == 3  # size + pass rate + failure rate


def test_default_policy_is_production_strict():
    result = evaluate_policy_gate(QualityGateInput(total_tests=1, passed_tests=1))
    assert result.policy_name == "PRODUCTION_STRICT"
    strict_only = QualityGateInput(total_tests=1, passed_tests=1, flaky_tests=1)
    assert evaluate_policy_gate(strict_only).passed is False


def test_unset_optional_signals_are_not_evaluated():
    p = PRESET_POLICIES["PRODUCTION_STRICT"]
    result = evaluate_policy_gate(QualityGateInput(total_tests=1, passed_tests=1), p)
    assert result.passed and result.violations == []


def test_signals_payload_is_complete_and_exact():
    inp = QualityGateInput(
        total_tests=10,
        passed_tests=7,
        failed_tests=2,
        skipped_tests=1,
        critical_defects=1,
        contract_failures=2,
        security_vulnerabilities=3,
        critical_security_vulnerabilities=4,
        pci_dss_violations=5,
        security_compliance_rate=0.5,
        security_findings=[{"category": "XSS"}],
        rag_groundedness_score=0.1,
        rag_context_relevance_score=0.2,
        rag_citation_accuracy_score=0.3,
        rag_truthful_refusal_score=0.4,
        flaky_tests=2,
        flaky_test_ids=["t1", "t2"],
        quarantined_test_ids=["t2"],
        quarantine_errors=["q-err"],
        untested_high_risk_requirements=["REQ-1"],
        traceability_errors=["t-err"],
        mutation_score=0.3,
        mutation_regressions=["m-reg"],
        mutation_errors=["m-err"],
    )
    result = evaluate_policy_gate(inp, PRESET_POLICIES["STAGING_STANDARD"])
    assert result.total == 10 and result.passed_tests == 7
    assert result.failed_tests == 2 and result.skipped == 1
    assert result.pass_rate == 0.7 and result.failure_rate == 0.2
    assert result.signals == {
        "total_tests": 10,
        "passed_tests": 7,
        "failed_tests": 2,
        "critical_defects": 1,
        "contract_failures": 2,
        "security_vulnerabilities": 3,
        "critical_security_vulnerabilities": 4,
        "pci_dss_violations": 5,
        "security_compliance_rate": 0.5,
        "security_findings": [{"category": "XSS"}],
        "rag_groundedness_score": 0.1,
        "rag_context_relevance_score": 0.2,
        "rag_citation_accuracy_score": 0.3,
        "rag_truthful_refusal_score": 0.4,
        "flaky_tests": 2,
        "flaky_test_ids": ["t1", "t2"],
        "quarantined_flaky_test_ids": ["t2"],
        "quarantine_honored": True,
        "quarantine_errors": ["q-err"],
        "untested_high_risk_requirements": ["REQ-1"],
        "traceability_errors": ["t-err"],
        "mutation_score": 0.3,
        "mutation_regressions": ["m-reg"],
        "mutation_errors": ["m-err"],
    }
    assert "Quarantine registry: q-err" in result.violations
    assert "Requirement traceability: t-err" in result.violations
    assert "Mutation testing: m-reg" in result.violations
    assert "Mutation testing: m-err" in result.violations


def test_flaky_violation_names_at_most_five_unquarantined_tests():
    ids = [f"t{i}" for i in range(7)]
    p = PRESET_POLICIES["STAGING_STANDARD"]  # honors quarantine, max 2
    inp = QualityGateInput(
        total_tests=1, passed_tests=1, flaky_tests=7, flaky_test_ids=ids, quarantined_test_ids=["t0"]
    )
    result = evaluate_policy_gate(inp, p)
    assert result.violations == ["Found 6 flaky tests, threshold is 2: t1, t2, t3, t4, t5"]


def test_flaky_violation_without_ids_has_no_name_suffix():
    inp = QualityGateInput(total_tests=1, passed_tests=1, flaky_tests=1)
    result = evaluate_policy_gate(inp, PRESET_POLICIES["PRODUCTION_STRICT"])
    assert result.violations == ["Found 1 flaky tests, threshold is 0"]


@pytest.mark.parametrize(
    "policy_name,expected_pass",
    [
        ("PRODUCTION_STRICT", False),
        ("STAGING_STANDARD", True),
        ("DEV_PR_FAST", True),
    ],
)
def test_quarantine_only_discounts_flakes_where_policy_honors_it(policy_name, expected_pass):
    p = PRESET_POLICIES[policy_name]
    extra = p.max_flaky_tests + 1
    ids = [f"t{i}" for i in range(extra)]
    inp = QualityGateInput(
        total_tests=1, passed_tests=1, flaky_tests=extra, flaky_test_ids=ids, quarantined_test_ids=["t0", "not-flaky"]
    )
    result = evaluate_policy_gate(inp, p)
    assert result.passed is expected_pass
    assert result.signals["quarantined_flaky_test_ids"] == (["t0"] if expected_pass else [])


def test_quarantine_never_drives_counted_flakes_negative():
    p = PRESET_POLICIES["STAGING_STANDARD"]
    inp = QualityGateInput(
        total_tests=1,
        passed_tests=1,
        flaky_tests=0,
        flaky_test_ids=["a", "b", "c"],
        quarantined_test_ids=["a", "b", "c"],
    )
    assert evaluate_policy_gate(inp, p).passed


def test_traceability_violation_names_at_most_five_gaps():
    gaps = [f"REQ-{i}" for i in range(7)]
    inp = QualityGateInput(total_tests=1, passed_tests=1, untested_high_risk_requirements=gaps)
    result = evaluate_policy_gate(inp, PRESET_POLICIES["PRODUCTION_STRICT"])
    assert result.violations == [
        "Found 7 high-risk requirements without executed passing tests, maximum allowed is 0: "
        "REQ-0, REQ-1, REQ-2, REQ-3, REQ-4"
    ]


# --------------------------------------------------------------------------- #
# evaluate_gate (legacy)
# --------------------------------------------------------------------------- #
def test_legacy_gate_rate_exactly_at_threshold_passes():
    result = evaluate_gate(total=10, passed=9, failed=1, skipped=0, max_failure_rate=0.1)
    assert result.passed is True and result.status == "PASSED"
    assert result.violations == []
    assert result.failure_rate == 0.1 and result.pass_rate == 0.9


def test_legacy_gate_full_result_on_failure():
    result = evaluate_gate(total=10, passed=7, failed=2, skipped=1, max_failure_rate=0.1)
    assert result.passed is False and result.status == "FAILED"
    assert result.policy_name == "LEGACY_EVALUATE_GATE"
    assert result.total == 10 and result.passed_tests == 7 and result.failed_tests == 2
    assert result.skipped == 1
    assert result.pass_rate == 0.7 and result.failure_rate == 0.2
    assert result.violations == ["Failure rate 20.00% exceeded threshold 10.00%"]
    assert result.signals == {"total": 10, "passed": 7, "failed": 2, "skipped": 1, "failure_rate": 0.2}


def test_legacy_gate_defaults_are_zero_tolerance():
    result = evaluate_gate(total=10, passed=9, failed=1)
    assert result.passed is False and result.skipped == 0
    assert evaluate_gate(total=1, passed=1, failed=0).passed is True


def test_legacy_gate_empty_suite():
    result = evaluate_gate(total=0, passed=0, failed=0, max_failure_rate=1.0)
    # Rate 1.0 does not exceed 1.0, but an empty suite never passes.
    assert result.passed is False and result.status == "FAILED"
    assert result.pass_rate == 0.0 and result.failure_rate == 1.0
    assert result.violations == ["Test suite is empty (total = 0)"]


# --------------------------------------------------------------------------- #
# parse_junit_xml
# --------------------------------------------------------------------------- #
def test_junit_single_suite_counts_errors_as_failures():
    inp = parse_junit_xml('<testsuite tests="10" failures="2" errors="1" skipped="3"/>')
    assert (inp.total_tests, inp.passed_tests, inp.failed_tests, inp.skipped_tests) == (10, 4, 3, 3)
    assert inp.metadata == {"source": "junit_xml"}


def test_junit_missing_attributes_default_to_zero():
    inp = parse_junit_xml('<testsuite tests="5"/>')
    assert (inp.total_tests, inp.passed_tests, inp.failed_tests, inp.skipped_tests) == (5, 5, 0, 0)


def test_junit_testsuites_sums_every_child_suite():
    xml = (
        "<testsuites>"
        '<testsuite tests="4" failures="1" errors="1" skipped="1"/>'
        '<testsuite tests="6" failures="2" errors="0" skipped="0"/>'
        '<testsuite tests="2"/>'
        "<testsuite/>"
        "</testsuites>"
    )
    inp = parse_junit_xml(xml)
    assert (inp.total_tests, inp.passed_tests, inp.failed_tests, inp.skipped_tests) == (12, 7, 4, 1)


def test_junit_passed_never_negative():
    inp = parse_junit_xml('<testsuite tests="2" failures="2" errors="1" skipped="1"/>')
    assert inp.passed_tests == 0 and inp.failed_tests == 3


def test_junit_reads_from_file(tmp_path):
    path = write_junit(tmp_path, tests=3, failures=1)
    inp = parse_junit_xml(path)
    assert (inp.total_tests, inp.passed_tests, inp.failed_tests) == (3, 2, 1)


# --------------------------------------------------------------------------- #
# parse_playwright_json
# --------------------------------------------------------------------------- #
def test_playwright_stats_and_flaky_ids(tmp_path):
    report = pw_report(
        {"adds item": "expected", "removes item": "flaky", "pays": "unexpected", "gift": "skipped"},
        stats={"expected": 5, "unexpected": 2, "flaky": 1, "skipped": 3, "duration": 1234.5},
    )
    path = write_json(tmp_path, "pw.json", report)
    inp = parse_playwright_json(path)
    assert inp.total_tests == 11
    assert (inp.passed_tests, inp.failed_tests, inp.skipped_tests, inp.flaky_tests) == (5, 2, 3, 1)
    assert inp.flaky_test_ids == [pw_id("removes item")]
    assert inp.metadata == {"source": "playwright_json", "duration": 1234.5}


def test_playwright_empty_report_is_all_zero():
    inp = parse_playwright_json("{}")
    assert (inp.total_tests, inp.passed_tests, inp.failed_tests, inp.skipped_tests, inp.flaky_tests) == (0,) * 5
    assert inp.flaky_test_ids == []
    assert inp.metadata == {"source": "playwright_json", "duration": 0}


@pytest.mark.parametrize("key", ["expected", "unexpected", "flaky", "skipped"])
def test_playwright_each_missing_stat_defaults_to_zero(key):
    inp = parse_playwright_json(json.dumps({"stats": {key: 2}}))
    assert inp.total_tests == 2
    assert inp.passed_tests == (2 if key == "expected" else 0)
    assert inp.failed_tests == (2 if key == "unexpected" else 0)
    assert inp.flaky_tests == (2 if key == "flaky" else 0)
    assert inp.skipped_tests == (2 if key == "skipped" else 0)


# --------------------------------------------------------------------------- #
# parse_rag_eval_json
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("prefix,suffix", [("", "_queries"), ("", "_tests"), ("", "")])
def test_rag_count_aliases(prefix, suffix):
    data = {f"total{suffix}": 10, f"passed{suffix}": 7, f"failed{suffix}": 2, f"skipped{suffix}": 1}
    inp = parse_rag_eval_json(json.dumps(data))
    assert (inp.total_tests, inp.passed_tests, inp.failed_tests, inp.skipped_tests) == (10, 7, 2, 1)


def test_rag_count_alias_priority():
    data = {
        "total_queries": 3,
        "total_tests": 4,
        "total": 5,
        "passed_tests": 2,
        "passed": 1,
        "failed_tests": 1,
        "failed": 9,
        "skipped_tests": 0,
        "skipped": 9,
    }
    inp = parse_rag_eval_json(json.dumps(data))
    assert (inp.total_tests, inp.passed_tests, inp.failed_tests, inp.skipped_tests) == (3, 2, 1, 0)


def test_rag_passed_defaults_to_total():
    inp = parse_rag_eval_json(json.dumps({"total": 7}))
    assert (inp.total_tests, inp.passed_tests, inp.failed_tests, inp.skipped_tests) == (7, 7, 0, 0)


METRIC_FIELDS = {
    "groundedness": "rag_groundedness_score",
    "context_relevance": "rag_context_relevance_score",
    "citation_accuracy": "rag_citation_accuracy_score",
    "truthful_refusal": "rag_truthful_refusal_score",
}


@pytest.mark.parametrize("style", ["short", "rag_prefixed", "score_suffixed"])
@pytest.mark.parametrize("nested", [True, False])
def test_rag_metric_aliases(style, nested):
    names = {
        "short": lambda m: m,
        "rag_prefixed": lambda m: f"rag_{m}_score",
        "score_suffixed": lambda m: f"{m}_score",
    }[style]
    metrics = {names(m): 0.5 + i / 10 for i, m in enumerate(METRIC_FIELDS)}
    data = {"metrics": metrics} if nested else dict(metrics)
    inp = parse_rag_eval_json(json.dumps(data))
    for i, field in enumerate(METRIC_FIELDS.values()):
        assert getattr(inp, field) == pytest.approx(0.5 + i / 10)


def test_rag_integer_scores_become_floats_and_metadata_merges(tmp_path):
    data = {"metrics": {m: 1 for m in METRIC_FIELDS}, "metadata": {"suite": "golden-v1"}}
    inp = parse_rag_eval_json(write_json(tmp_path, "rag.json", data))
    for field in METRIC_FIELDS.values():
        assert getattr(inp, field) == 1.0 and isinstance(getattr(inp, field), float)
    assert inp.metadata == {"source": "rag_eval_json", "suite": "golden-v1"}


def test_rag_empty_report_has_no_scores():
    inp = parse_rag_eval_json("{}")
    assert (inp.total_tests, inp.passed_tests, inp.failed_tests, inp.skipped_tests) == (0, 0, 0, 0)
    for field in METRIC_FIELDS.values():
        assert getattr(inp, field) is None
    assert inp.metadata == {"source": "rag_eval_json"}


# --------------------------------------------------------------------------- #
# parse_security_scan_json
# --------------------------------------------------------------------------- #
FINDINGS = [
    {"severity": "CRITICAL", "category": "SQL_INJECTION"},
    {"severity": "HIGH", "category": "PCI_DSS_UNMASKED_PAN"},
    {"severity": "CRITICAL", "category": "PCI_DSS_CVV_STORED"},
    {"description": "finding without severity or category"},
    {"severity": "MEDIUM", "category": "XSS"},
]


def test_security_counts_derived_from_findings(tmp_path):
    inp = parse_security_scan_json(write_json(tmp_path, "sec.json", {"findings": FINDINGS}))
    assert (inp.total_tests, inp.passed_tests, inp.failed_tests) == (5, 0, 5)
    assert inp.security_vulnerabilities == 5
    assert inp.critical_security_vulnerabilities == 2
    assert inp.pci_dss_violations == 2
    assert inp.security_compliance_rate == 0.0
    assert inp.security_findings == FINDINGS
    assert inp.metadata == {"source": "security_dast_json", "status": "COMPLETED"}


def test_security_total_scans_gives_compliance_ratio(tmp_path):
    inp = parse_security_scan_json(write_json(tmp_path, "sec.json", {"total_scans": 10, "findings": FINDINGS}))
    assert (inp.total_tests, inp.passed_tests, inp.failed_tests) == (10, 5, 5)
    assert inp.security_compliance_rate == 0.5


def test_security_scans_count_alias():
    inp = parse_security_scan_json(json.dumps({"scans_count": 5, "findings": FINDINGS[:1]}))
    assert (inp.total_tests, inp.passed_tests, inp.failed_tests) == (5, 4, 1)
    assert inp.security_compliance_rate == 0.8


def test_security_empty_report_is_one_clean_scan():
    inp = parse_security_scan_json("{}")
    assert (inp.total_tests, inp.passed_tests, inp.failed_tests) == (1, 1, 0)
    assert inp.security_vulnerabilities == 0
    assert inp.critical_security_vulnerabilities == 0 and inp.pci_dss_violations == 0
    assert inp.security_compliance_rate == 1.0
    assert inp.security_findings == []
    assert inp.metadata["status"] == "COMPLETED"


def test_security_explicit_counts_override_findings(tmp_path):
    data = {
        "findings": FINDINGS,
        "total_scans": 9,
        "failed_scans": 2,
        "passed_scans": 5,
        "critical_vulnerabilities": 3,
        "pci_dss_violations": 1,
        "vulnerabilities_count": 7,
        "compliance_rate": 0.25,
        "status": "FAILED",
    }
    inp = parse_security_scan_json(write_json(tmp_path, "sec.json", data))
    assert (inp.total_tests, inp.passed_tests, inp.failed_tests) == (9, 5, 2)
    assert inp.critical_security_vulnerabilities == 3 and inp.pci_dss_violations == 1
    assert inp.security_vulnerabilities == 7
    assert inp.security_compliance_rate == 0.25
    assert inp.metadata == {"source": "security_dast_json", "status": "FAILED"}


def test_security_single_scan_uses_ratio_not_finding_count():
    data = {"total_scans": 1, "passed_scans": 1, "failed_scans": 0, "vulnerabilities_count": 1}
    assert parse_security_scan_json(json.dumps(data)).security_compliance_rate == 1.0


@pytest.mark.parametrize("vulns,expected", [(0, 1.0), (2, 0.0)])
def test_security_zero_scans_compliance_follows_findings(vulns, expected):
    data = {"total_scans": 0, "vulnerabilities_count": vulns}
    assert parse_security_scan_json(json.dumps(data)).security_compliance_rate == expected


def test_security_passed_scans_never_negative(tmp_path):
    inp = parse_security_scan_json(write_json(tmp_path, "sec.json", {"total_scans": 2, "findings": FINDINGS}))
    assert inp.passed_tests == 0


# --------------------------------------------------------------------------- #
# run_cli: signal ingestion, override precedence, exit codes
# --------------------------------------------------------------------------- #
def test_cli_junit_takes_precedence_over_playwright(tmp_path, monkeypatch):
    junit = write_junit(tmp_path, tests=4)
    pw = write_json(tmp_path, "pw.json", pw_report({"a": "expected"}))
    code, inp, _ = run_capture(monkeypatch, ["--junit-xml", junit, "--playwright-json", pw])
    assert code == 0 and inp.total_tests == 4 and inp.metadata["source"] == "junit_xml"


def test_cli_falls_back_to_playwright_when_junit_missing(tmp_path, monkeypatch):
    pw = write_json(tmp_path, "pw.json", pw_report({"a": "expected", "b": "expected"}))
    code, inp, _ = run_capture(monkeypatch, ["--junit-xml", str(tmp_path / "absent.xml"), "--playwright-json", pw])
    assert code == 0 and inp.total_tests == 2 and inp.metadata["source"] == "playwright_json"


def test_cli_no_evidence_blocks(monkeypatch):
    code, inp, result = run_capture(monkeypatch, [])
    assert code == 1 and inp.total_tests == 0
    assert inp.critical_defects == 0 and inp.contract_failures == 0 and inp.security_vulnerabilities == 0
    assert inp.critical_security_vulnerabilities == 0 and inp.pci_dss_violations == 0
    assert result.policy_name == "PRODUCTION_STRICT"


RAG_REPORT = {
    "total_queries": 1,
    "passed_queries": 1,
    "failed_queries": 0,
    "skipped_queries": 0,
    "metrics": {"groundedness": 0.91, "context_relevance": 0.82, "citation_accuracy": 0.93, "truthful_refusal": 0.94},
}


def test_cli_rag_report_supplies_counts_and_scores_when_no_test_report(tmp_path, monkeypatch):
    rag = write_json(tmp_path, "rag.json", RAG_REPORT)
    code, inp, _ = run_capture(monkeypatch, ["--rag-json", rag])
    assert code == 0
    assert (inp.total_tests, inp.passed_tests, inp.failed_tests, inp.skipped_tests) == (1, 1, 0, 0)
    assert (
        inp.rag_groundedness_score,
        inp.rag_context_relevance_score,
        inp.rag_citation_accuracy_score,
        inp.rag_truthful_refusal_score,
    ) == (0.91, 0.82, 0.93, 0.94)


def test_cli_rag_counts_fill_every_count_field(tmp_path, monkeypatch):
    data = {"total_queries": 20, "passed_queries": 17, "failed_queries": 2, "skipped_queries": 1}
    _, inp, _ = run_capture(monkeypatch, ["--rag-json", write_json(tmp_path, "rag.json", data)])
    assert (inp.total_tests, inp.passed_tests, inp.failed_tests, inp.skipped_tests) == (20, 17, 2, 1)


def test_cli_rag_counts_do_not_replace_test_report_counts(tmp_path, monkeypatch):
    junit = write_junit(tmp_path, tests=6)
    rag = write_json(tmp_path, "rag.json", {**RAG_REPORT, "total_queries": 3, "passed_queries": 0, "failed_queries": 3})
    code, inp, _ = run_capture(monkeypatch, ["--junit-xml", junit, "--rag-json", rag])
    assert code == 0 and (inp.total_tests, inp.passed_tests, inp.failed_tests) == (6, 6, 0)
    assert inp.rag_groundedness_score == 0.91


def test_cli_rag_flags_override_report_scores(tmp_path, monkeypatch):
    rag = write_json(tmp_path, "rag.json", RAG_REPORT)
    code, inp, _ = run_capture(
        monkeypatch,
        [
            "--rag-json",
            rag,
            "--rag-groundedness",
            "0.11",
            "--rag-context-relevance",
            "0.12",
            "--rag-citation-accuracy",
            "0.13",
            "--rag-truthful-refusal",
            "0.14",
        ],
    )
    assert code == 1
    assert (
        inp.rag_groundedness_score,
        inp.rag_context_relevance_score,
        inp.rag_citation_accuracy_score,
        inp.rag_truthful_refusal_score,
    ) == (0.11, 0.12, 0.13, 0.14)


@pytest.mark.parametrize(
    "flag,threshold_attr",
    [
        ("--rag-score", "min_rag_groundedness"),
        ("--rag-relevance", "min_rag_context_relevance"),
        ("--rag-citations", "min_rag_citation_accuracy"),
        ("--rag-refusal", "min_rag_truthful_refusal"),
    ],
)
@pytest.mark.parametrize("policy_name", POLICY_NAMES)
def test_cli_rag_flag_boundary_per_policy(policy_name, flag, threshold_attr, request):
    floor = getattr(PRESET_POLICIES[policy_name], threshold_attr)
    base = ["--policy", policy_name, "--total", "10", "--passed", "10", "--failed", "0"]
    first_args = [*base, flag, str(floor)]
    first = run_cli(first_args)
    # Preserve original short-circuit: record a failed first call before asserting.
    if first != 0:
        record(request, policy_name, [{"args": first_args, "exit": first}])
    assert first == 0
    second_args = [*base, flag, str(round(floor - 0.01, 2))]
    second = run_cli(second_args)
    record(request, policy_name, [{"args": first_args, "exit": first}, {"args": second_args, "exit": second}])
    assert second == 1


def test_cli_security_report_merges_into_gate_input(tmp_path, monkeypatch):
    junit = write_junit(tmp_path, tests=5)
    sec = write_json(tmp_path, "sec.json", {"total_scans": 10, "findings": FINDINGS})
    code, inp, _ = run_capture(monkeypatch, ["--junit-xml", junit, "--security-json", sec])
    assert code == 1
    assert inp.total_tests == 5  # security scans never replace test counts
    assert inp.security_vulnerabilities == 5
    assert inp.critical_security_vulnerabilities == 2
    assert inp.pci_dss_violations == 2
    assert inp.security_compliance_rate == 0.5
    assert inp.security_findings == FINDINGS


def test_cli_security_findings_flag_takes_the_larger_count(tmp_path, monkeypatch):
    sec = write_json(tmp_path, "sec.json", {"findings": FINDINGS[:1]})
    base = ["--total", "1", "--passed", "1", "--failed", "0", "--security-json", sec]
    _, inp, _ = run_capture(monkeypatch, [*base, "--security-findings", "3"])
    assert inp.security_vulnerabilities == 3
    _, inp, _ = run_capture(monkeypatch, [*base, "--security-findings", "0"])
    assert inp.security_vulnerabilities == 1


def test_cli_security_findings_flag_alone_blocks(monkeypatch):
    code, inp, _ = run_capture(
        monkeypatch, ["--total", "1", "--passed", "1", "--failed", "0", "--security-findings", "1"]
    )
    assert code == 1 and inp.security_vulnerabilities == 1


def test_cli_manual_overrides_replace_report_values(tmp_path, monkeypatch):
    junit = write_junit(tmp_path, tests=10, failures=5)
    sec = write_json(tmp_path, "sec.json", {"findings": FINDINGS[1:3]})  # 1 critical, 2 PCI
    code, inp, _ = run_capture(
        monkeypatch,
        [
            "--junit-xml",
            junit,
            "--security-json",
            sec,
            "--total",
            "8",
            "--passed",
            "8",
            "--failed",
            "0",
            "--critical-security",
            "0",
            "--pci-violations",
            "0",
        ],
    )
    assert (inp.total_tests, inp.passed_tests, inp.failed_tests) == (8, 8, 0)
    assert inp.critical_security_vulnerabilities == 0 and inp.pci_dss_violations == 0
    assert inp.security_vulnerabilities == 2
    assert code == 1  # the two findings still count


def test_cli_manual_counts_and_defects(monkeypatch):
    code, inp, _ = run_capture(
        monkeypatch,
        [
            "--policy",
            "DEV_PR_FAST",
            "--total",
            "10",
            "--passed",
            "9",
            "--failed",
            "1",
            "--critical-defects",
            "0",
            "--contract-failures",
            "2",
            "--critical-security",
            "0",
            "--pci-violations",
            "0",
        ],
    )
    assert code == 0
    assert (inp.total_tests, inp.passed_tests, inp.failed_tests) == (10, 9, 1)
    assert inp.contract_failures == 2 and inp.critical_defects == 0


@pytest.mark.parametrize(
    "flag", ["--critical-defects", "--contract-failures", "--critical-security", "--pci-violations"]
)
def test_cli_count_flags_block_strict(flag, monkeypatch):
    code, inp, _ = run_capture(monkeypatch, ["--total", "1", "--passed", "1", "--failed", "0", flag, "1"])
    assert code == 1


@pytest.mark.parametrize("policy_name", POLICY_NAMES)
def test_cli_selects_requested_policy(policy_name, monkeypatch):
    p = PRESET_POLICIES[policy_name]
    passed = round(p.min_pass_rate * 100)
    code, _, result = run_capture(
        monkeypatch, ["--policy", policy_name, "--total", "100", "--passed", str(passed), "--failed", str(100 - passed)]
    )
    assert code == 0 and result.policy_name == policy_name
    code, _, _ = run_capture(
        monkeypatch,
        ["--policy", policy_name, "--total", "100", "--passed", str(passed - 1), "--failed", str(101 - passed)],
    )
    assert code == 1


def test_cli_writes_markdown_into_existing_directory(tmp_path):
    out = tmp_path / "pr.md"
    assert run_cli(["--total", "1", "--passed", "1", "--failed", "0", "--output-markdown", str(out)]) == 0
    assert "APPROVED" in out.read_text(encoding="utf-8")


def test_cli_writes_markdown_into_new_nested_directory(tmp_path, capsys):
    out = tmp_path / "reports" / "gate" / "pr.md"
    assert run_cli(["--total", "1", "--passed", "1", "--failed", "0", "--output-markdown", str(out)]) == 0
    text = out.read_text(encoding="utf-8")
    assert "APPROVED" in text
    stdout = capsys.readouterr().out
    assert f"Quality gate PR report written to: {out}" in stdout
    assert text in stdout


def _history(tmp_path, *runs):
    history = ft.empty_history()
    for run in runs:
        history = ft.merge_run(history, run)
    return write_json(tmp_path, "history.json", history)


def _run(results, attempt, revision=SHA, run_id="7"):
    return ft.build_run(
        results, revision=revision, run_id=run_id, attempt=attempt, recorded_at="2026-12-01T00:00:00+00:00"
    )


def test_cli_flaky_history_adds_only_new_flaky_ids(tmp_path, monkeypatch):
    pw = write_json(tmp_path, "pw.json", pw_report({"a": "flaky", "b": "expected", "c": "expected"}))
    a, b, c = pw_id("a"), pw_id("b"), pw_id("c")
    history = _history(
        tmp_path,
        _run({a: ft.FAIL, b: ft.FAIL, c: ft.PASS}, attempt=1),
        _run({a: ft.PASS, b: ft.PASS, c: ft.PASS}, attempt=2),
        _run({c: ft.FAIL}, attempt=1, revision="d" * 40, run_id="8"),  # other revision: ignored
    )
    code, inp, _ = run_capture(
        monkeypatch, ["--policy", "DEV_PR_FAST", "--playwright-json", pw, "--flaky-history", history, "--revision", SHA]
    )
    assert inp.flaky_test_ids == [a, b]
    assert inp.flaky_tests == 2  # 1 from the report + 1 new from history (a is not double counted)


def test_cli_quarantine_registry_is_loaded(tmp_path, monkeypatch):
    today = date.today()
    entry = {
        "test_id": "pytest::x::test_a",
        "owner": "qa",
        "issue": "https://example.invalid/1",
        "reason": "synthetic",
        "priority": "P3",
        "added": (today - timedelta(days=1)).isoformat(),
        "expires": (today + timedelta(days=30)).isoformat(),
    }
    q = write_json(tmp_path, "q.json", {"schema_version": 1, "entries": [entry, dict(entry, test_id="pytest::x::b")]})
    code, inp, _ = run_capture(monkeypatch, ["--total", "1", "--passed", "1", "--failed", "0", "--quarantine", q])
    assert code == 0
    assert inp.quarantined_test_ids == ["pytest::x::b", "pytest::x::test_a"]
    assert inp.quarantine_errors == []


def test_cli_traceability_report_is_ingested(tmp_path, monkeypatch):
    report = write_json(
        tmp_path, "t.json", {"gaps": [{"id": "REQ-1", "risk": "HIGH", "status": "FAILED"}], "errors": ["e1"]}
    )
    code, inp, _ = run_capture(
        monkeypatch, ["--total", "1", "--passed", "1", "--failed", "0", "--traceability-json", report]
    )
    assert code == 1
    assert inp.untested_high_risk_requirements == ["REQ-1 (HIGH): FAILED"]
    assert inp.traceability_errors == ["e1"]


def test_parse_traceability_json_variants(tmp_path):
    ok = write_json(tmp_path, "ok.json", {"passed": True, "gaps": [], "errors": []})
    assert parse_traceability_json(ok) == ([], [])
    bare = write_json(tmp_path, "bare.json", {})
    assert parse_traceability_json(bare) == ([], [])
    failed = write_json(tmp_path, "failed.json", {"passed": False})
    assert parse_traceability_json(failed) == ([], ["report marked as failed"])
    blocking = write_json(tmp_path, "blocking.json", {"passed": False, "blocking": ["stale", 3]})
    assert parse_traceability_json(blocking) == ([], ["stale", "3"])
    with_gap = write_json(
        tmp_path,
        "gap.json",
        {"passed": False, "blocking": ["x"], "gaps": [{"id": "R", "risk": "HIGH", "status": "NO TESTS"}]},
    )
    assert parse_traceability_json(with_gap) == (["R (HIGH): NO TESTS"], [])
    with_err = write_json(tmp_path, "err.json", {"passed": False, "blocking": ["x"], "errors": [5]})
    assert parse_traceability_json(with_err) == ([], ["5"])


# --------------------------------------------------------------------------- #
# run_cli --task-checkpoint: argument forwarding and exit code
# --------------------------------------------------------------------------- #
class _FakeCheckpointReport:
    def __init__(self, status):
        self.final_status = status

    def to_formatted_text(self):
        return f"CHECKPOINT {self.final_status}"


@pytest.mark.parametrize("status,expected_code", [("PASSED", 0), ("FAILED", 1), ("BLOCKED", 1)])
def test_cli_task_checkpoint_forwards_inputs_and_maps_exit_code(tmp_path, monkeypatch, capsys, status, expected_code):
    import task_checkpoint

    calls = []

    def fake(**kwargs):
        calls.append(kwargs)
        return _FakeCheckpointReport(status)

    monkeypatch.setattr(task_checkpoint, "evaluate_task_checkpoint", fake)
    out = tmp_path / "nested" / "dir" / "cp.md"
    code = run_cli(
        [
            "--task-checkpoint",
            "TASK-42",
            "--junit-xml",
            "j.xml",
            "--playwright-json",
            "p.json",
            "--security-json",
            "s.json",
            "--rag-json",
            "r.json",
            "--total",
            "5",
            "--passed",
            "4",
            "--failed",
            "1",
            "--output-markdown",
            str(out),
        ]
    )
    assert code == expected_code
    assert calls == [
        {
            "task_name": "TASK-42",
            "junit_xml": "j.xml",
            "playwright_json": "p.json",
            "security_json": "s.json",
            "rag_json": "r.json",
            "total_override": 5,
            "passed_override": 4,
            "failed_override": 1,
        }
    ]
    assert out.read_text(encoding="utf-8") == f"```text\nCHECKPOINT {status}\n```\n"
    assert capsys.readouterr().out == f"\nCHECKPOINT {status}\n\n"
    # The output directory now exists; a second run must overwrite, not fail.
    assert run_cli(["--task-checkpoint", "TASK-42", "--output-markdown", str(out)]) == expected_code


@pytest.mark.parametrize(
    "flag,label",
    [
        ("--flaky-history", "flaky history not found"),
        ("--traceability-json", "traceability report not found"),
        ("--mutation-json", "mutation report not found"),
    ],
)
def test_cli_missing_evidence_fails_closed_on_stderr(tmp_path, monkeypatch, capsys, flag, label):
    missing = str(tmp_path / "absent.json")
    extra = ["--revision", SHA] if flag == "--flaky-history" else []
    code, inp, _ = run_capture(monkeypatch, ["--total", "1", "--passed", "1", "--failed", "0", flag, missing, *extra])
    assert code == 1 and inp is None  # blocked before evaluation
    captured = capsys.readouterr()
    assert captured.err == f"Quality gate BLOCKED: {label}: {missing}\n"
    assert captured.out == ""


def test_cli_flaky_history_without_revision_is_usage_error(tmp_path, capsys):
    with pytest.raises(SystemExit) as exc:
        run_cli(["--total", "1", "--passed", "1", "--flaky-history", str(tmp_path / "h.json")])
    assert exc.value.code == 2
    assert "--flaky-history requires --revision" in capsys.readouterr().err


def test_parse_mutation_json_fields_and_fail_closed(tmp_path):
    full = write_json(tmp_path, "m1.json", {"score": 0.5, "regressions": [1, "r"], "errors": [2]})
    assert cli_gate.parse_mutation_json(full) == (0.5, ["1", "r"], ["2"])
    assert cli_gate.parse_mutation_json(write_json(tmp_path, "m2.json", {})) == (None, [], [])
    only_reg = write_json(tmp_path, "m3.json", {"passed": False, "score": 0.9, "regressions": ["r"]})
    assert cli_gate.parse_mutation_json(only_reg) == (0.9, ["r"], [])
