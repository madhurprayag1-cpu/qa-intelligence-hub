"""Reporting Specialist Agent Tests.

Adheres to AGENTS.md Section 6 & Section 20:
- Tests ReportingAgent executive report synthesis
- Tests GO decision logic when all gates pass with zero regressions
- Tests NO-GO decision logic when critical defects or policy violations occur
- Tests MCP tool call integration for generate_release_report
"""

import pytest
from agents import ReportingAgent
from mcp_server import call_tool


@pytest.mark.anyio
async def test_reporting_agent_go_decision():
    """ReportingAgent recommends GO when all quality signals pass thresholds."""
    agent = ReportingAgent()
    context = {
        "policy_name": "PRODUCTION_STRICT",
        "total_tests": 143,
        "passed_tests": 143,
        "failed_tests": 0,
        "critical_defects": 0,
        "contract_failures": 0,
        "security_vulnerabilities": 0,
        "rag_groundedness_score": 0.95,
        "quality_gate_status": "PASSED",
        "violations": [],
        "security_passed": True,
        "coverage_complete": True,
        "review_approved": True,
        "tested_revision": "release-sha-123",
        "release_revision": "release-sha-123",
        "evidence_uri": "ci://runs/123/artifacts",
        "skipped_tests": 0,
    }
    run = await agent.execute("Generate release sign-off", context)

    assert run.status == "COMPLETED"
    assert run.run_id.startswith("RUN-")
    assert "GO — APPROVED FOR RELEASE" in run.output
    assert "Deployment to production authorized" in run.output
    assert any(e.event_type == "REPORT_GENERATED" for e in run.events)


@pytest.mark.anyio
async def test_reporting_agent_no_go_on_violations():
    """ReportingAgent recommends NO-GO and actionable remediation when violations occur."""
    agent = ReportingAgent()
    context = {
        "policy_name": "PRODUCTION_STRICT",
        "total_tests": 100,
        "passed_tests": 95,
        "failed_tests": 5,
        "critical_defects": 1,
        "contract_failures": 0,
        "security_vulnerabilities": 1,
        "rag_groundedness_score": 0.70,
        "quality_gate_status": "BLOCKED",
        "violations": [
            "Test pass rate 95.0% < threshold 100.0%",
            "Critical defects 1 > allowed 0",
            "Security vulnerabilities 1 > allowed 0",
        ],
    }
    run = await agent.execute("Generate release sign-off", context)

    assert run.status == "COMPLETED"
    assert "NO-GO — RELEASE BLOCKED" in run.output
    assert "Critical defects 1 > allowed 0" in run.output
    assert "DefectRCAAgent" in run.output
    assert "SecurityTestingAgent" in run.output


def test_mcp_generate_release_report_tool():
    """MCP telemetry and caller-supplied approval cannot certify a release."""
    args = {
        "policy_name": "PRODUCTION_STRICT",
        "total_tests": 50,
        "passed_tests": 50,
        "failed_tests": 0,
        "critical_defects": 0,
        "security_vulnerabilities": 0,
        "rag_groundedness_score": 0.94,
        "quality_gate_status": "PASSED",
        "security_passed": True,
        "coverage_complete": True,
        "review_approved": True,
        "tested_revision": "release-sha-123",
        "release_revision": "release-sha-123",
        "evidence_uri": "ci://runs/123/artifacts",
        "skipped_tests": 0,
    }
    res = call_tool("generate_release_report", args)

    assert res["status"] == "success"
    assert res["tool"] == "generate_release_report"
    assert res["result"]["advisory_only"] is True
    assert res["result"]["release_authorized"] is False
    report = res["result"]["report_markdown"]
    assert "UNVERIFIED" in report
    assert "| Passed tests | 50 |" in report
    assert "| API contract failures | Not supplied |" in report
    assert "Deployment to production authorized" not in report
    assert "APPROVED FOR RELEASE" not in report
    assert "defenses intact" not in report
    assert "ci://runs/123/artifacts" not in report


@pytest.mark.anyio
async def test_reporting_agent_blocks_go_when_revision_bound_evidence_is_missing():
    agent = ReportingAgent()
    context = {
        "total_tests": 10,
        "passed_tests": 10,
        "failed_tests": 0,
        "critical_defects": 0,
        "security_vulnerabilities": 0,
        "quality_gate_status": "PASSED",
    }
    run = await agent.execute("Generate release sign-off", context)
    assert "NO-GO — RELEASE BLOCKED" in run.output
    assert "tested revision must match release revision" in run.output
    assert "review_approved must be true" in run.output
    assert "evidence reference is required" in run.output
