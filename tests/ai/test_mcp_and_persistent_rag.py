import json
import pytest
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_REPO_ROOT / "ai-engine") not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT / "ai-engine"))

from mcp_server import call_tool, handle_jsonrpc, list_tools


def test_mcp_list_tools():
    tools = list_tools()
    tool_names = [t["name"] for t in tools]
    assert "diagnose_defect_rca" in tool_names
    assert "generate_qa_test_cases" in tool_names
    assert "evaluate_quality_gate" in tool_names
    assert "query_rag_knowledge" in tool_names
    assert "audit_security_vulnerabilities" in tool_names


def test_mcp_jsonrpc_tools_list_dispatch():
    req = {"jsonrpc": "2.0", "method": "tools/list", "id": 100}
    res = handle_jsonrpc(req)
    assert res["jsonrpc"] == "2.0"
    assert res["id"] == 100
    assert "tools" in res["result"]
    assert len(res["result"]["tools"]) >= 5



def test_mcp_call_diagnose_defect():
    args = {
        "log_text": "Transaction failed: 3DS_AUTH_FAILED for booking QAH-9912. Bank ACS rejected challenge.",
        "component": "payments",
    }
    res = call_tool("diagnose_defect_rca", args)
    assert res["status"] == "success"
    assert res["result"]["category"] == "GATEWAY_OR_3DS_TIMEOUT"
    assert "recommended_fix" in res["result"]
    assert res["latency_ms"] >= 0


def test_mcp_call_generate_test_cases():
    args = {
        "requirement_text": "System must release reserved flight seats and process full refund when a confirmed booking is cancelled.",
        "focus_area": "API",
    }
    res = call_tool("generate_qa_test_cases", args)
    assert res["status"] == "success"
    assert res["result"]["test_count"] >= 3
    assert len(res["result"]["test_cases"]) >= 3


def test_mcp_call_evaluate_quality_gate():
    args = {
        "policy_name": "PRODUCTION_STRICT",
        "total_tests": 100,
        "passed_tests": 100,
        "failed_tests": 0,
        "critical_defects": 0,
        "rag_groundedness_score": 0.96,
    }
    res = call_tool("evaluate_quality_gate", args)
    assert res["status"] == "success"
    assert res["result"]["passed"] is True
    assert res["result"]["advisory_only"] is True
    assert res["result"]["pass_rate"] == 1.0


@pytest.mark.parametrize("environment", ["preview", "development", "production"])
def test_mcp_uses_supported_vercel_runtime_environments(monkeypatch, environment):
    monkeypatch.delenv("QA_ENVIRONMENT", raising=False)
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    monkeypatch.setenv("VERCEL_ENV", environment)

    result = call_tool("diagnose_defect_rca", {"log_text": "Synthetic timeout"})
    assert result["status"] == "success"
    with pytest.raises(PermissionError, match="unrecognized action"):
        call_tool("unregistered_tool", {})


def test_mcp_unknown_runtime_environment_fails_closed(monkeypatch):
    monkeypatch.delenv("QA_ENVIRONMENT", raising=False)
    monkeypatch.setenv("VERCEL_ENV", "unknown")

    with pytest.raises(PermissionError, match="unknown environment"):
        call_tool("diagnose_defect_rca", {"log_text": "Synthetic timeout"})


@pytest.mark.parametrize(
    "telemetry,error",
    [
        ({"total_tests": True}, "nonnegative integer"),
        ({"rag_groundedness_score": float("nan")}, "number between 0 and 1"),
        ({"policy_name": "Unverified policy"}, "Unknown quality gate policy"),
    ],
)
def test_mcp_release_report_rejects_invalid_telemetry(telemetry, error):
    with pytest.raises(ValueError, match=error):
        call_tool("generate_release_report", telemetry)

