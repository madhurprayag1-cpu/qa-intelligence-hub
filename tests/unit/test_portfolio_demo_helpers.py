"""Unit tests for the helpers split out of portfolio_demo.run_portfolio_demonstration (S22)."""

import json

import pytest

import portfolio_demo
from portfolio_demo import (
    DEMO_MODULES,
    EXPECTED_DEFECT_COUNTS,
    DemoModuleResult,
    _check_defect_catalogs,
    _check_domain_registry,
    _check_quality_gate,
    _check_regression_selector,
    _run_module,
    _summarize_report,
    report_to_json_dict,
)


def _result(module_id: str, status: str) -> DemoModuleResult:
    return DemoModuleResult(module_id=module_id, title=f"T {module_id}", status=status, elapsed_ms=1.0, summary="s")


def test_demo_modules_keep_ids_and_order():
    assert [module_id for module_id, _, _ in DEMO_MODULES] == [
        "M1_DOMAIN_REGISTRY",
        "M2_DATA_FACTORIES",
        "M3_DEFECT_ENGINEERING",
        "M4_RAG_PIPELINE",
        "M5_SPECIALIST_AGENTS",
        "M6_REGRESSION_SELECTOR",
        "M7_QUALITY_GATE",
    ]


@pytest.mark.anyio
async def test_run_module_passed_carries_summary_and_details():
    result = await _run_module("MX", "Title", lambda: ("all good", {"k": 1}))
    assert (result.module_id, result.title, result.status) == ("MX", "Title", "PASSED")
    assert result.summary == "all good"
    assert result.details == {"k": 1}
    assert result.elapsed_ms >= 0


@pytest.mark.anyio
async def test_run_module_awaits_async_checks():
    async def check():
        return "async ok", {}

    result = await _run_module("MX", "Title", check)
    assert result.status == "PASSED"
    assert result.summary == "async ok"


@pytest.mark.anyio
async def test_run_module_turns_failed_assertion_into_failed_result():
    def check():
        raise AssertionError("Airline domain pack missing")

    result = await _run_module("MX", "Title", check)
    assert result.status == "FAILED"
    assert result.summary == "Failed: Airline domain pack missing"
    assert result.details == {}


@pytest.mark.anyio
async def test_run_module_catches_any_exception():
    def check():
        raise RuntimeError("boom")

    result = await _run_module("MX", "Title", check)
    assert result.status == "FAILED"
    assert result.summary == "Failed: boom"


def test_summarize_report_all_passed():
    report = _summarize_report([_result("A", "PASSED"), _result("B", "PASSED")], 12.5)
    assert report.overall_status == "PASSED"
    assert (report.total_modules, report.passed_modules, report.failed_modules) == (2, 2, 0)
    assert report.total_duration_ms == 12.5


def test_summarize_report_one_failure_fails_overall():
    report = _summarize_report([_result("A", "PASSED"), _result("B", "FAILED")], 3.0)
    assert report.overall_status == "FAILED"
    assert (report.passed_modules, report.failed_modules) == (1, 1)


def test_report_to_json_dict_shape():
    report = _summarize_report([_result("A", "FAILED")], 2.0)
    out = report_to_json_dict(report)
    assert list(out) == [
        "overall_status",
        "total_modules",
        "passed_modules",
        "failed_modules",
        "total_duration_ms",
        "modules",
    ]
    assert out["modules"] == [
        {"module_id": "A", "title": "T A", "status": "FAILED", "elapsed_ms": 1.0, "summary": "s", "details": {}}
    ]
    json.dumps(out)  # serializable


def test_check_domain_registry_reports_all_domains():
    summary, details = _check_domain_registry()
    assert "5 domain packs" in summary
    assert set(EXPECTED_DEFECT_COUNTS) <= set(details["registered_domains"])
    assert details["strict_validation_enforced"] is True


def test_check_defect_catalogs_counts_each_domain():
    _, details = _check_defect_catalogs()
    for domain_id, expected in EXPECTED_DEFECT_COUNTS.items():
        assert details[f"{domain_id}_defects_count"] == expected
    assert details["total_documented_defects"] == 29
    assert list(details)[-1] == "total_documented_defects"


def test_check_defect_catalogs_names_the_short_domain(monkeypatch):
    real_get = portfolio_demo.domain_registry.get
    monkeypatch.setattr(portfolio_demo.domain_registry, "get", lambda d: None if d == "fintech" else real_get(d))
    with pytest.raises(AssertionError, match="Expected 6 fintech defects, found 0"):
        _check_defect_catalogs()


def test_check_regression_selector_returns_pytest_plan():
    _, details = _check_regression_selector()
    assert details["changed_files_count"] == 5
    assert details["generated_pytest_cmd"].startswith("pytest ")


def test_check_quality_gate_approves_green_candidate():
    summary, details = _check_quality_gate()
    assert "APPROVED" in summary
    assert details == {
        "policy_tier": "PRODUCTION_STRICT",
        "gate_verdict": "PASSED",
        "pass_rate": "100.0%",
        "violations_count": 0,
    }
