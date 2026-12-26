"""Template release summary tests (ReportingAgent).

See AGENTS.md Section 6 & Section 20:
- Tests that the supplied numbers are filled into the template
- Tests GO decision logic when all gates pass with zero regressions
- Tests NO-GO decision logic when critical defects or policy violations occur
- Tests MCP tool call integration for generate_release_report
- Tests that none of the five rule-based assistants calls a model
"""

import pytest
from agents import DefectRCAAgent, ReportingAgent, RequirementAgent, SecurityTestingAgent, UIHealingAgent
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
    assert "**GO: the supplied signals pass the rules**" in run.output
    assert "It is not a release approval" in run.output
    assert "Release still needs the CI checkpoint and human approval" in run.output
    for claim in ("authorized", "APPROVED FOR RELEASE", "defenses intact", "correlation IDs verified"):
        assert claim not in run.output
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
    assert "NO-GO: the supplied signals fail the rules" in run.output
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
    assert "NO-GO: the supplied signals fail the rules" in run.output
    assert "tested revision must match release revision" in run.output
    assert "review_approved must be true" in run.output
    assert "evidence reference is required" in run.output
    assert "| **AI Groundedness Score** | Not supplied |" in run.output


@pytest.mark.anyio
@pytest.mark.parametrize("contract_failures, decision", [(0, "**GO:"), (2, "**NO-GO:")])
async def test_contract_failures_alone_give_no_go(contract_failures, decision):
    context = {
        "total_tests": 10,
        "passed_tests": 10,
        "contract_failures": contract_failures,
        "security_passed": True,
        "coverage_complete": True,
        "review_approved": True,
        "tested_revision": "release-sha-123",
        "release_revision": "release-sha-123",
        "evidence_uri": "ci://runs/123/artifacts",
    }
    run = await ReportingAgent().execute("Generate release sign-off", context)

    assert decision in run.output
    assert ("API contract failures 2 > allowed 0" in run.output) is (contract_failures > 0)


@pytest.mark.anyio
@pytest.mark.parametrize(
    "assistant", [DefectRCAAgent, RequirementAgent, SecurityTestingAgent, ReportingAgent, UIHealingAgent]
)
async def test_assistants_never_call_a_model(assistant):
    """The five assistants are fixed rules: a provider that fails on any use changes nothing."""

    class NoModel:
        def __getattribute__(self, name):
            raise AssertionError(f"model provider used: {name}")

    run = await assistant(ai_provider=NoModel()).execute(
        "Check a booking", {"broken_selector": "#a", "dom_snippet": ""}
    )

    assert run.status in {"COMPLETED", "FAILED"}
    assert run.output
