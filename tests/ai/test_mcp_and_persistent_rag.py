import asyncio
import json
import subprocess
import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_REPO_ROOT / "ai-engine") not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT / "ai-engine"))

import mcp_server
from mcp_server import call_tool, handle_jsonrpc, list_tools

VALID_ARGUMENTS = {
    "audit_security_vulnerabilities": {"payload": {"name": "Asha"}, "endpoint": "/bookings", "role": "passenger"},
    "diagnose_defect_rca": {"log_text": "Synthetic timeout", "component": "payments"},
    "generate_qa_test_cases": {"requirement_text": "A user can cancel a booking", "focus_area": "API"},
    "evaluate_quality_gate": {"total_tests": 10, "passed_tests": 10, "failed_tests": 0},
    "query_rag_knowledge": {"query": "What is the standard checked baggage allowance?"},
    "generate_release_report": {"total_tests": 10, "passed_tests": 10, "rag_groundedness_score": 0.9},
    "heal_playwright_selector": {
        "broken_selector": "#old-submit",
        "dom_snippet": '<button data-testid="submit-pax">Continue</button>',
    },
}


def _rpc(method, params=None, req_id=1):
    request = {"jsonrpc": "2.0", "id": req_id, "method": method}
    if params is not None:
        request["params"] = params
    return handle_jsonrpc(request)


def _rpc_call(name, arguments):
    return _rpc("tools/call", {"name": name, "arguments": arguments})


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
        ({"policy_name": "Unverified policy"}, "policy_name must be one of: PRODUCTION_STRICT"),
    ],
)
def test_mcp_release_report_rejects_invalid_telemetry(telemetry, error):
    with pytest.raises(ValueError, match=error):
        call_tool("generate_release_report", telemetry)


def test_valid_arguments_cover_every_listed_tool():
    assert set(VALID_ARGUMENTS) == {tool["name"] for tool in list_tools()}


@pytest.mark.parametrize("name", sorted(VALID_ARGUMENTS))
def test_every_listed_tool_succeeds_with_valid_input(name):
    response = _rpc_call(name, VALID_ARGUMENTS[name])

    assert "error" not in response, response
    body = json.loads(response["result"]["content"][0]["text"])
    assert body["tool"] == name
    assert body["status"] == "success"
    assert body["result"]


def test_rag_tool_answers_from_registered_domain_knowledge_with_a_citation():
    result = call_tool("query_rag_knowledge", VALID_ARGUMENTS["query_rag_knowledge"])["result"]

    assert "23kg" in result["answer"]
    assert result["retrieved_count"] == 1
    assert result["citations"][0].startswith("AIRLINE-")  # registered airline knowledge, not a built-in text


@pytest.mark.parametrize("name", sorted(VALID_ARGUMENTS))
def test_every_listed_tool_works_inside_a_running_event_loop(name):
    async def call_from_async_code():
        return call_tool(name, VALID_ARGUMENTS[name])

    assert asyncio.run(call_from_async_code())["status"] == "success"


@pytest.mark.parametrize(
    "name,field", [(tool["name"], field) for tool in list_tools() for field in tool["inputSchema"]["required"]]
)
def test_missing_required_field_is_an_invalid_params_error(name, field):
    arguments = {key: value for key, value in VALID_ARGUMENTS[name].items() if key != field}

    response = _rpc_call(name, arguments)

    assert "result" not in response
    assert response["error"]["code"] == -32602
    assert f"{field} is required" in response["error"]["message"]


@pytest.mark.parametrize(
    "name,field", [(tool["name"], field) for tool in list_tools() for field in tool["inputSchema"]["properties"]]
)
def test_wrong_type_in_any_field_is_an_invalid_params_error(name, field):
    response = _rpc_call(name, {**VALID_ARGUMENTS[name], field: ["wrong type"]})

    assert "result" not in response
    assert response["error"]["code"] == -32602
    assert f"{field} must be" in response["error"]["message"]


@pytest.mark.parametrize(
    "name,change,message",
    [
        ("evaluate_quality_gate", {"total_tests": -5}, "total_tests must be a nonnegative integer"),
        ("evaluate_quality_gate", {"passed_tests": True}, "passed_tests must be a nonnegative integer"),
        ("evaluate_quality_gate", {"policy_name": "NOPE"}, "policy_name must be one of"),
        ("evaluate_quality_gate", {"rag_groundedness_score": 1.5}, "must be a number between 0 and 1"),
        ("evaluate_quality_gate", {"rag_groundedness_score": 10**400}, "must be a number between 0 and 1"),
        ("query_rag_knowledge", {"query": "  "}, "query must not be empty"),
        ("diagnose_defect_rca", {"log_text": ""}, "log_text must not be empty"),
        ("generate_qa_test_cases", {"requirement_text": ""}, "requirement_text must not be empty"),
        ("heal_playwright_selector", {"dom_snippet": "x" * 100_001}, "dom_snippet must be at most 100000 characters"),
    ],
)
def test_out_of_range_values_are_invalid_params_errors(name, change, message):
    response = _rpc_call(name, {**VALID_ARGUMENTS[name], **change})

    assert response["error"]["code"] == -32602
    assert message in response["error"]["message"]


@pytest.mark.parametrize("policy", ["PRODUCTION_STRICT", "STAGING_STANDARD", "DEV_PR_FAST"])
@pytest.mark.parametrize("name", ["evaluate_quality_gate", "generate_release_report"])
def test_every_listed_gate_policy_is_accepted(name, policy):
    tool = next(tool for tool in list_tools() if tool["name"] == name)
    assert policy in tool["inputSchema"]["properties"]["policy_name"]["enum"]
    assert call_tool(name, {**VALID_ARGUMENTS[name], "policy_name": policy})["status"] == "success"


def test_test_case_count_is_the_number_of_scenarios():
    result = call_tool("generate_qa_test_cases", VALID_ARGUMENTS["generate_qa_test_cases"])["result"]

    assert result["test_count"] == 3
    assert [case["type"] for case in result["test_cases"]] == ["POSITIVE", "NEGATIVE", "BOUNDARY"]


def test_tool_text_does_not_claim_a_dynamic_or_static_scan():
    text = json.dumps(list_tools())

    assert "DAST" not in text
    assert "SAST" not in text
    assert "sends no request" in text


@pytest.mark.parametrize("requested", ["2025-06-18", "2025-11-25", "1900-01-01"])
def test_initialize_answers_with_the_supported_revision(requested):
    from app.core.config import settings

    params = {"protocolVersion": requested, "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}}
    result = _rpc("initialize", params)["result"]

    assert result["protocolVersion"] == "2025-06-18"
    assert result["capabilities"] == {"tools": {}}
    assert result["serverInfo"] == {"name": "qa-intelligence-hub", "version": settings.app_version}


@pytest.mark.parametrize(
    "request_body,code",
    [
        ([], -32600),
        ({"jsonrpc": "2.0", "id": 1}, -32600),
        ({"jsonrpc": "2.0", "id": 1, "method": "initialize"}, -32602),
        ({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": []}, -32602),
        ({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "nope"}}, -32602),
        (
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "query_rag_knowledge", "arguments": "text"},
            },
            -32602,
        ),
        ({"jsonrpc": "2.0", "id": 1, "method": "resources/list"}, -32601),
    ],
)
def test_malformed_requests_get_a_json_rpc_error(request_body, code):
    assert handle_jsonrpc(request_body)["error"]["code"] == code


def test_stdio_session_replies_to_requests_and_not_to_notifications():
    messages = [
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}}),
        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "ping"}),
        "not json",
        json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/list"}),
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {"name": "query_rag_knowledge", "arguments": VALID_ARGUMENTS["query_rag_knowledge"]},
            }
        ),
    ]
    completed = subprocess.run(
        [sys.executable, str(_REPO_ROOT / "ai-engine" / "mcp_server.py")],
        input="\n".join(messages) + "\n",
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    replies = [json.loads(line) for line in completed.stdout.splitlines()]

    assert [reply["id"] for reply in replies] == [1, 2, None, 3, 4]
    assert replies[1]["result"] == {}
    assert replies[2]["error"]["code"] == -32700
    assert len(replies[3]["result"]["tools"]) == len(VALID_ARGUMENTS)
    assert "23kg" in replies[4]["result"]["content"][0]["text"]


def test_tool_that_fails_while_running_answers_a_result_marked_as_error(monkeypatch):
    def broken_pipeline():
        raise RuntimeError("synthetic index fault")

    monkeypatch.setattr(mcp_server, "RAGPipeline", broken_pipeline)
    response = _rpc_call("query_rag_knowledge", VALID_ARGUMENTS["query_rag_knowledge"])

    assert "error" not in response
    assert response["result"]["isError"] is True
    assert response["result"]["content"] == [{"type": "text", "text": "synthetic index fault"}]


def test_successful_tool_result_is_not_marked_as_error():
    response = _rpc_call("query_rag_knowledge", VALID_ARGUMENTS["query_rag_knowledge"])
    assert response["result"].get("isError", False) is False


@pytest.mark.parametrize("message", [{}, {"jsonrpc": "1.0"}, {"jsonrpc": 2.0}, {"jsonrpc": None}])
@pytest.mark.parametrize("method", ["ping", "tools/list", "initialize"])
def test_missing_or_wrong_jsonrpc_member_is_an_invalid_request(method, message):
    response = handle_jsonrpc({**message, "id": 7, "method": method, "params": {"protocolVersion": "2025-06-18"}})
    assert response["error"]["code"] == -32600
    assert response["id"] == 7


@pytest.mark.parametrize("req_id", [None, True, 1.5, [1], {"a": 1}])
def test_request_id_must_be_a_string_or_an_integer(req_id):
    response = handle_jsonrpc({"jsonrpc": "2.0", "id": req_id, "method": "ping"})
    assert response["error"]["code"] == -32600
    assert response["id"] is None


@pytest.mark.parametrize("name", ["evaluate_quality_gate", "generate_release_report"])
@pytest.mark.parametrize("counts", [(1, 50, 0), (10, 10, 1), (0, 1, 0)])
def test_more_results_than_tests_are_invalid_arguments(name, counts):
    total, passed, failed = counts
    arguments = {**VALID_ARGUMENTS[name], "total_tests": total, "passed_tests": passed, "failed_tests": failed}
    response = _rpc_call(name, arguments)

    assert response["error"]["code"] == -32602
    assert "passed_tests plus failed_tests must not be more than total_tests" in response["error"]["message"]
