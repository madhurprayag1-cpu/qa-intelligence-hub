import pytest
from quality_gate import PRESET_POLICIES, QualityGateInput, evaluate_gate, evaluate_policy_gate
from test_registry import TestCase, TestRegistry


def test_quality_gate_passes_with_zero_failures():
    result = evaluate_gate(total=29, passed=29, failed=0, max_failure_rate=0.0)
    assert result.passed is True
    assert result.failure_rate == 0.0
    assert result.total == 29
    assert result.passed_tests == 29
    assert result.failed_tests == 0


def test_quality_gate_fails_when_threshold_exceeded():
    result = evaluate_gate(total=10, passed=8, failed=2, max_failure_rate=0.1)
    assert result.passed is False
    assert result.failure_rate == 0.2


def test_quality_gate_handles_empty_suite():
    result = evaluate_gate(total=0, passed=0, failed=0)
    assert result.passed is False
    assert result.failure_rate == 1.0


def test_test_registry_registration_and_filtering():
    registry = TestRegistry()
    case1 = TestCase(id="TC-01", name="3DS Success", layer="api", tags=("payment", "regression"))
    case2 = TestCase(id="TC-02", name="Search Routes", layer="ui", tags=("flight", "smoke"))

    registry.register(case1)
    registry.register(case2)

    assert len(registry.list()) == 2
    payment_tests = registry.by_tag("payment")
    assert len(payment_tests) == 1
    assert payment_tests[0].id == "TC-01"

    smoke_tests = registry.by_tag("smoke")
    assert len(smoke_tests) == 1
    assert smoke_tests[0].id == "TC-02"


def test_multi_signal_quality_gate_policy_evaluation():
    from quality_gate import PRESET_POLICIES, QualityGateInput, evaluate_policy_gate

    policy = PRESET_POLICIES["PRODUCTION_STRICT"]

    # Valid pristine input passes
    valid_input = QualityGateInput(
        total_tests=50,
        passed_tests=50,
        failed_tests=0,
        critical_defects=0,
        contract_failures=0,
        rag_groundedness_score=0.92,
    )
    result = evaluate_policy_gate(valid_input, policy)
    assert result.passed is True
    assert result.status == "PASSED"
    assert len(result.violations) == 0

    # RAG groundedness failure blocks production release
    low_rag_input = QualityGateInput(
        total_tests=50,
        passed_tests=50,
        failed_tests=0,
        rag_groundedness_score=0.68,  # Below 0.85
    )
    rag_result = evaluate_policy_gate(low_rag_input, policy)
    assert rag_result.passed is False
    assert any("groundedness" in v.lower() for v in rag_result.violations)

    # Critical defect blocks release
    defect_input = QualityGateInput(
        total_tests=50,
        passed_tests=50,
        failed_tests=0,
        critical_defects=1,
    )
    defect_result = evaluate_policy_gate(defect_input, policy)
    assert defect_result.passed is False
    assert any("critical defect" in v.lower() for v in defect_result.violations)


def test_junit_xml_parser():
    from quality_gate import parse_junit_xml

    sample_xml = """<?xml version="1.0" encoding="utf-8"?>
    <testsuites>
        <testsuite name="pytest" tests="20" errors="0" failures="1" skipped="2">
        </testsuite>
    </testsuites>
    """
    parsed = parse_junit_xml(sample_xml)
    assert parsed.total_tests == 20
    assert parsed.failed_tests == 1
    assert parsed.skipped_tests == 2
    assert parsed.passed_tests == 17


def test_playwright_json_parser():
    from quality_gate import parse_playwright_json

    sample_json = """{
        "stats": {
            "startTime": "2026-09-27T10:00:00Z",
            "duration": 12500,
            "expected": 8,
            "unexpected": 0,
            "flaky": 1,
            "skipped": 0
        }
    }"""
    parsed = parse_playwright_json(sample_json)
    assert parsed.total_tests == 9
    assert parsed.passed_tests == 8
    assert parsed.failed_tests == 0
    assert parsed.flaky_tests == 1


# --- Regression: parser bugs found by mutation testing (PR 125) ---


def test_parse_junit_inline_content_longer_than_a_file_name_is_parsed():
    """Inline XML past the 255-byte file-name limit must not be treated as a path."""
    from quality_gate import parse_junit_xml

    # No "/" in the first 255 bytes, so the OS sees one over-long file name.
    xml = f'<testsuite name="{"s" * 300}" tests="20" failures="0" errors="0" skipped="0"/>'
    parsed = parse_junit_xml(xml)
    assert (parsed.total_tests, parsed.passed_tests) == (20, 20)


def test_parse_json_reports_accept_inline_content_longer_than_a_file_name():
    import json

    from quality_gate import parse_playwright_json, parse_rag_eval_json, parse_security_scan_json

    padding = {"note": "x" * 400}
    pw = parse_playwright_json(json.dumps({"stats": {"expected": 3, "unexpected": 1}, **padding}))
    assert (pw.total_tests, pw.failed_tests) == (4, 1)
    for parser in (parse_rag_eval_json, parse_security_scan_json):
        assert parser(json.dumps(padding)) is not None


def test_parse_junit_testsuites_root_totals_are_not_double_counted():
    """A <testsuites> root that repeats its children's totals counts each test once."""
    from quality_gate import parse_junit_xml

    xml = (
        '<testsuites tests="5" failures="1" errors="1" skipped="1">'
        '<testsuite tests="3" failures="1" errors="0" skipped="1"/>'
        '<testsuite tests="2" failures="0" errors="1" skipped="0"/>'
        "</testsuites>"
    )
    parsed = parse_junit_xml(xml)
    assert (parsed.total_tests, parsed.failed_tests, parsed.skipped_tests, parsed.passed_tests) == (5, 2, 1, 2)


def test_parse_junit_testsuites_root_without_children_uses_root_totals():
    from quality_gate import parse_junit_xml

    parsed = parse_junit_xml('<testsuites tests="4" failures="1" errors="0" skipped="0"/>')
    assert (parsed.total_tests, parsed.failed_tests, parsed.passed_tests) == (4, 1, 3)


def test_parse_junit_reads_a_report_file(tmp_path):
    from quality_gate import parse_junit_xml

    report = tmp_path / "report.xml"
    report.write_text('<testsuite tests="2" failures="1" errors="0" skipped="0"/>', encoding="utf-8")
    parsed = parse_junit_xml(str(report))
    assert (parsed.total_tests, parsed.failed_tests) == (2, 1)


# --- Strict release integrity: inconsistent counts and unexpected skips -------
def _strict():
    from dataclasses import replace

    return replace(PRESET_POLICIES["PRODUCTION_STRICT"], require_consistent_counts=True, max_skipped_tests=0)


class TestStrictCountAndSkipChecks:
    def _inp(self, **kw):
        base = dict(total_tests=10, passed_tests=10, failed_tests=0, skipped_tests=0, mutation_score=1.0)
        base.update(kw)
        return QualityGateInput(**base)

    def test_rejects_counts_that_do_not_add_up(self):
        r = evaluate_policy_gate(self._inp(total_tests=10, passed_tests=8), _strict())
        assert r.passed is False
        assert any("Inconsistent test counts" in v for v in r.violations)

    def test_rejects_counts_above_total(self):
        r = evaluate_policy_gate(self._inp(total_tests=10, passed_tests=10, failed_tests=1), _strict())
        assert any("Inconsistent test counts" in v for v in r.violations)

    def test_rejects_any_skip(self):
        r = evaluate_policy_gate(self._inp(passed_tests=9, skipped_tests=1), _strict())
        assert r.passed is False
        assert any("1 skipped tests, maximum allowed is 0" in v for v in r.violations)

    def test_consistent_counts_without_skips_pass(self):
        r = evaluate_policy_gate(self._inp(), _strict())
        assert r.passed is True and r.violations == []

    def test_allowed_skips_need_an_explicit_cap(self):
        from dataclasses import replace

        policy = replace(_strict(), max_skipped_tests=2, min_pass_rate=0.0, max_failure_rate=1.0)
        r = evaluate_policy_gate(self._inp(passed_tests=9, skipped_tests=1), policy)
        assert not any("skipped" in v or "Inconsistent" in v for v in r.violations)

    def test_playwright_flaky_is_not_flagged_as_inconsistent(self):
        inp = self._inp(total_tests=10, passed_tests=8, failed_tests=0, flaky_tests=2)
        r = evaluate_policy_gate(inp, _strict())
        assert not any("Inconsistent" in v for v in r.violations)

    @pytest.mark.parametrize("name", sorted(PRESET_POLICIES))
    def test_presets_do_not_enable_it_by_default(self, name):
        inp = self._inp(total_tests=10, passed_tests=8, skipped_tests=1)
        r = evaluate_policy_gate(inp, PRESET_POLICIES[name])
        assert not any("Inconsistent" in v or "skipped tests" in v for v in r.violations)


def _junit(tmp_path, tests, failures=0, skipped=0):
    path = tmp_path / "junit.xml"
    path.write_text(
        f'<testsuite tests="{tests}" failures="{failures}" errors="0" skipped="{skipped}"/>', encoding="utf-8"
    )
    return str(path)


def test_cli_strict_integrity_blocks_a_skip_but_default_does_not(tmp_path):
    from cli_gate import run_cli

    xml = _junit(tmp_path, tests=50, skipped=1)
    base = ["--policy", "STAGING_STANDARD", "--junit-xml", xml]
    assert run_cli(base) == 0
    assert run_cli(base + ["--strict-integrity"]) != 0


def test_cli_strict_integrity_passes_a_clean_run(tmp_path):
    from cli_gate import run_cli

    xml = _junit(tmp_path, tests=50)
    assert run_cli(["--policy", "STAGING_STANDARD", "--junit-xml", xml, "--strict-integrity"]) == 0
