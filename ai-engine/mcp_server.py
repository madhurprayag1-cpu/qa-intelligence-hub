"""Hand-written JSON-RPC 2.0 tool server over stdio, MCP-style.

It uses no MCP SDK or framework. It answers the part of the Model Context
Protocol that a local tool client needs: initialize, ping, tools/list and
tools/call, as described in protocol revision 2025-06-18. It has no resources,
prompts, HTTP transport or caller identity, and it does not speak the later
revision without an initialize handshake (2026-07-28).

The tools are independent of the AI model provider. Every call is checked
against the tool's own inputSchema before the tool runs.
"""

import asyncio
import json
import logging
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Coroutine, Dict, List, Optional, TypeVar

# Ensure parent directory is in path
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))
if str(_REPO_ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT / "backend"))
if str(_REPO_ROOT / "qa-engine") not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT / "qa-engine"))
if str(_REPO_ROOT / "ai-engine") not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT / "ai-engine"))

from agents import DefectRCAAgent, ReportingAgent, RequirementAgent, SecurityTestingAgent, UIHealingAgent
from governance_controls import authorize_action
from quality_gate import PRESET_POLICIES, QualityGateInput, evaluate_policy_gate
from rag import RAGPipeline

logger = logging.getLogger(__name__)

T = TypeVar("T")

PROTOCOL_VERSION = "2025-06-18"
SERVER_INFO = {"name": "qa-intelligence-hub", "version": "0.1.0"}

_INVALID_REQUEST = -32600
_METHOD_NOT_FOUND = -32601
_INVALID_PARAMS = -32602
_PARSE_ERROR = -32700

_POLICY_NAMES = list(PRESET_POLICIES)
_COUNT = {"type": "integer", "minimum": 0}
_SCORE = {"type": "number", "minimum": 0, "maximum": 1}

MCP_TOOLS: List[Dict[str, Any]] = [
    {
        "name": "audit_security_vulnerabilities",
        "description": "Check a request payload for fixed text patterns: SQL injection, script tags, unmasked card data and prompt injection phrases. Payload pattern checker only: it sends no request to the endpoint.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "payload": {"type": "object", "description": "Request payload to check"},
                "endpoint": {"type": "string", "description": "API route the payload belongs to (used as a label)"},
                "role": {"type": "string", "description": "Caller user role (passenger, admin, anonymous)"},
            },
            "required": ["payload"],
        },
    },
    {
        "name": "diagnose_defect_rca",
        "description": "Match an error log or stack trace against fixed rules and return the likely cause category. Uses no model.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "log_text": {"type": "string", "minLength": 1, "description": "The raw error log or stacktrace"},
                "component": {"type": "string", "description": "Affected subsystem (e.g. payments, booking, search)"},
            },
            "required": ["log_text"],
        },
    },
    {
        "name": "generate_qa_test_cases",
        "description": "Fill a fixed template with one positive, one negative and one boundary test scenario for a requirement. Uses no model.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "requirement_text": {
                    "type": "string",
                    "minLength": 1,
                    "description": "User story, API specification, or acceptance criteria",
                },
                "focus_area": {"type": "string", "description": "Optional label. It does not change the scenarios."},
            },
            "required": ["requirement_text"],
        },
    },
    {
        "name": "evaluate_quality_gate",
        "description": "Simulate a quality gate using caller-supplied telemetry. The result is advisory, not verified release evidence.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "policy_name": {"type": "string", "enum": _POLICY_NAMES},
                "total_tests": _COUNT,
                "passed_tests": _COUNT,
                "failed_tests": _COUNT,
                "critical_defects": _COUNT,
                "rag_groundedness_score": _SCORE,
            },
            "required": ["total_tests", "passed_tests", "failed_tests"],
        },
    },
    {
        "name": "query_rag_knowledge",
        "description": "Answer a question from the registered knowledge of one domain (default airline), with citations. It sees only that domain's knowledge and refuses when nothing matches.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "minLength": 1,
                    "description": "Question about the selected domain's knowledge",
                },
                "domain": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 50,
                    "description": "Registered domain id (default airline)",
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "generate_release_report",
        "description": "Summarize caller-supplied quality telemetry in advisory Markdown. This tool cannot certify a release.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "policy_name": {
                    "type": "string",
                    "enum": _POLICY_NAMES,
                    "description": "Gate policy",
                },
                "total_tests": {**_COUNT, "description": "Total tests executed"},
                "passed_tests": {**_COUNT, "description": "Passed tests count"},
                "failed_tests": {**_COUNT, "description": "Failed tests count"},
                "critical_defects": {**_COUNT, "description": "Active critical defects count"},
                "contract_failures": {**_COUNT, "description": "Schema contract failure count"},
                "security_vulnerabilities": {**_COUNT, "description": "Security audit findings count"},
                "rag_groundedness_score": {**_SCORE, "description": "RAG groundedness score (0.0 - 1.0)"},
                "skipped_tests": {**_COUNT, "description": "Number of skipped mandatory tests"},
            },
            "required": ["total_tests", "passed_tests"],
        },
    },
    {
        "name": "heal_playwright_selector",
        "description": "Suggest a replacement for a broken Playwright locator from a DOM snippet, using fixed rules (test id, role, placeholder). A person must review the suggestion.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "broken_selector": {
                    "type": "string",
                    "minLength": 1,
                    "description": "The failed selector (e.g. xpath, fragile CSS class)",
                },
                "dom_snippet": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 100000,
                    "description": "HTML snippet surrounding the target element",
                },
                "failure_message": {"type": "string", "description": "Playwright error message or timeout trace"},
                "target_action": {
                    "type": "string",
                    "description": "Action being performed, for example click, fill('ATH') or check()",
                },
            },
            "required": ["broken_selector", "dom_snippet"],
        },
    },
]


_ENVIRONMENT_ALIASES = {"preview": "staging", "development": "local"}

_RELEASE_REPORT_FIELDS = (
    "total_tests",
    "passed_tests",
    "failed_tests",
    "critical_defects",
    "contract_failures",
    "security_vulnerabilities",
    "skipped_tests",
    "rag_groundedness_score",
)


class InvalidToolArguments(ValueError):
    """The arguments do not match the inputSchema of the tool."""


def _describe_problem(field: str, value: Any, rule: Dict[str, Any]) -> Optional[str]:
    """Check one value against the JSON Schema keywords used in MCP_TOOLS."""
    kind = rule["type"]
    if kind == "object":
        return None if isinstance(value, dict) else f"{field} must be an object"
    if kind == "integer":
        return None if type(value) is int and value >= 0 else f"{field} must be a nonnegative integer"
    if kind == "number":
        low, high = rule["minimum"], rule["maximum"]
        valid = type(value) in (int, float) and low <= value <= high
        return None if valid else f"{field} must be a number between {low} and {high}"
    if not isinstance(value, str):
        return f"{field} must be a string"
    if "enum" in rule and value not in rule["enum"]:
        return f"{field} must be one of: {', '.join(rule['enum'])}"
    if rule.get("minLength") and not value.strip():
        return f"{field} must not be empty"
    if len(value) > rule.get("maxLength", len(value)):
        return f"{field} must be at most {rule['maxLength']} characters"
    return None


def validate_arguments(name: str, arguments: Any) -> None:
    """Reject missing required fields and wrong types before a tool runs.

    Fields that the schema does not list are ignored, as JSON Schema does.
    """
    if not isinstance(arguments, dict):
        raise InvalidToolArguments("arguments must be an object")
    schema = next(tool["inputSchema"] for tool in MCP_TOOLS if tool["name"] == name)
    problems = [f"{field} is required" for field in schema["required"] if field not in arguments]
    for field, rule in schema["properties"].items():
        if field in arguments:
            problem = _describe_problem(field, arguments[field], rule)
            if problem:
                problems.append(problem)
    if not problems and "total_tests" in schema["properties"]:
        if arguments["passed_tests"] + arguments.get("failed_tests", 0) > arguments["total_tests"]:
            problems.append("passed_tests plus failed_tests must not be more than total_tests")
    if problems:
        raise InvalidToolArguments(f"Invalid arguments for {name}: {'; '.join(problems)}")


def _run(coroutine: Coroutine[Any, Any, T]) -> T:
    """Run a coroutine to its result, also when the caller already has a running loop."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coroutine)
    with ThreadPoolExecutor(max_workers=1) as executor:
        return executor.submit(asyncio.run, coroutine).result()


def _advisory_report_context(arguments: Dict[str, Any]) -> Dict[str, Any]:
    """Accept measurements only; callers cannot provide approval or evidence."""
    context = {"policy_name": arguments.get("policy_name", "PRODUCTION_STRICT"), "advisory_only": True}
    context.update({key: arguments[key] for key in _RELEASE_REPORT_FIELDS if key in arguments})
    return context


def list_tools() -> List[Dict[str, Any]]:
    """Returns all available MCP tool definitions."""
    return MCP_TOOLS


def authorize_mcp_tool(name: str, environment: str = "test"):
    """Authorize a registered MCP tool as a read-only analysis or proposal action.

    MCP tools may analyze, test, report, or propose locator repairs; they cannot
    mutate production. Unknown tools fail closed before dispatch.
    """
    environment = environment.strip().lower()
    environment = _ENVIRONMENT_ALIASES.get(environment, environment)
    registered = {tool["name"] for tool in MCP_TOOLS}
    if name not in registered:
        return authorize_action("unknown", environment)
    action = {
        "heal_playwright_selector": "generate_test_proposal",
        "generate_release_report": "report",
        "evaluate_quality_gate": "report",
        "audit_security_vulnerabilities": "run_test",
    }.get(name, "analyze")
    return authorize_action(action, environment)


def call_tool(name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
    """Dispatches a tool call after the runtime governance check and the input check pass."""
    environment = (
        (os.getenv("QA_ENVIRONMENT") or os.getenv("VERCEL_ENV") or os.getenv("ENVIRONMENT") or "test").strip().lower()
    )
    authorization = authorize_mcp_tool(name, environment)
    if not authorization.passed:
        raise PermissionError("; ".join(authorization.errors))
    validate_arguments(name, arguments)
    start_time = time.time()

    if name == "audit_security_vulnerabilities":
        agent = SecurityTestingAgent()
        payload = arguments["payload"]
        endpoint = arguments.get("endpoint", "/api")
        role = arguments.get("role", "passenger")

        run = _run(
            agent.execute(
                f"Audit endpoint {endpoint}",
                {"payload": payload, "endpoint": endpoint, "role": role},
            )
        )
        report_data = json.loads(run.output or "{}")

        return {
            "tool": name,
            "status": "success",
            "result": report_data,
            "latency_ms": int((time.time() - start_time) * 1000),
        }

    elif name == "diagnose_defect_rca":
        agent = DefectRCAAgent()
        log_text = arguments["log_text"]
        component = arguments.get("component", "system")

        context = {"error_msg": log_text, "endpoint": component}
        if "timeout" in log_text.lower() or "3ds" in log_text.lower():
            context["status_code"] = 504
            context["failure_code"] = "3DS_TIMEOUT"
        elif "insufficient" in log_text.lower() or "conflict" in log_text.lower():
            context["status_code"] = 409
        elif "not found" in log_text.lower():
            context["status_code"] = 404

        run = _run(agent.execute(f"Diagnose failure in {component}", context))
        diag_event = next((e for e in reversed(run.events) if e.event_type == "RCA_DIAGNOSED"), None)
        meta = diag_event.metadata if diag_event else {}

        return {
            "tool": name,
            "status": "success",
            "result": {
                "category": meta.get("diagnosis", "UNKNOWN_FAILURE"),
                "severity": meta.get("severity", "MEDIUM"),
                "output": run.output,
                "recommended_fix": "Verify service logs and request payload.",
            },
            "latency_ms": int((time.time() - start_time) * 1000),
        }

    elif name == "generate_qa_test_cases":
        agent = RequirementAgent()
        req_text = arguments["requirement_text"]
        focus_area = arguments.get("focus_area", "API")

        run = _run(agent.execute(req_text, {"focus_area": focus_area}))
        scenarios = json.loads(run.output or "{}").get("test_scenarios", [])

        return {
            "tool": name,
            "status": "success",
            "result": {
                "requirement": req_text,
                "test_count": len(scenarios),
                "test_cases": scenarios,
                "status": run.status,
            },
            "latency_ms": int((time.time() - start_time) * 1000),
        }

    elif name == "evaluate_quality_gate":
        policy = PRESET_POLICIES[arguments.get("policy_name", "PRODUCTION_STRICT")]

        gate_input = QualityGateInput(
            total_tests=arguments["total_tests"],
            passed_tests=arguments["passed_tests"],
            failed_tests=arguments["failed_tests"],
            critical_defects=arguments.get("critical_defects", 0),
            rag_groundedness_score=arguments.get("rag_groundedness_score"),
        )
        gate_res = evaluate_policy_gate(gate_input, policy)
        return {
            "tool": name,
            "status": "success",
            "result": {
                "passed": gate_res.passed,
                "status": gate_res.status,
                "pass_rate": gate_res.pass_rate,
                "advisory_only": True,
                "violations": gate_res.violations,
            },
            "latency_ms": int((time.time() - start_time) * 1000),
        }

    elif name == "query_rag_knowledge":
        domain_id = str(arguments.get("domain", "airline")).strip().lower()
        pipeline = RAGPipeline()
        pipeline.bootstrap_registered_domains()
        if not any(c.metadata.get("domain") == domain_id for c in pipeline.index._chunks.values()):
            raise ValueError(f"Unknown domain '{domain_id}'")
        rag_res = _run(pipeline.query(arguments["query"], domain=domain_id))
        return {
            "tool": name,
            "status": "success",
            "result": {
                "answer": rag_res.answer,
                "citations": rag_res.citations,
                "retrieved_count": len(rag_res.retrieved_chunks),
            },
            "latency_ms": int((time.time() - start_time) * 1000),
        }

    elif name == "generate_release_report":
        agent = ReportingAgent()
        run = _run(
            agent.execute(
                task="Summarize unverified release telemetry",
                context=_advisory_report_context(arguments),
            )
        )
        return {
            "tool": name,
            "status": "success",
            "result": {
                "run_id": run.run_id,
                "report_markdown": run.output,
                "advisory_only": True,
                "release_authorized": False,
                "events_count": len(run.events),
            },
            "latency_ms": int((time.time() - start_time) * 1000),
        }

    elif name == "heal_playwright_selector":
        agent = UIHealingAgent()
        run = _run(
            agent.execute(
                task="Synthesize resilient Playwright locator",
                context=arguments,
            )
        )
        report_data = json.loads(run.output or "{}")
        return {
            "tool": name,
            "status": "success",
            "result": report_data,
            "latency_ms": int((time.time() - start_time) * 1000),
        }

    else:
        raise ValueError(f"Unknown tool: '{name}'. Supported: {[t['name'] for t in MCP_TOOLS]}")


def _result(req_id: Any, result: Dict[str, Any]) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _error(req_id: Any, code: int, message: str) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def _call_tool_response(req_id: Any, params: Dict[str, Any]) -> Dict[str, Any]:
    tool_name = params.get("name")
    if not isinstance(tool_name, str) or tool_name not in {tool["name"] for tool in MCP_TOOLS}:
        return _error(req_id, _INVALID_PARAMS, f"Unknown tool: {tool_name}")
    try:
        res = call_tool(tool_name, params.get("arguments", {}))
    except InvalidToolArguments as e:
        return _error(req_id, _INVALID_PARAMS, str(e))
    except Exception as e:
        # A known tool that fails is a result marked as an error, not a protocol error.
        logger.debug("MCP tool %r failed", tool_name, exc_info=True)
        return _result(req_id, {"content": [{"type": "text", "text": str(e)}], "isError": True})
    return _result(req_id, {"content": [{"type": "text", "text": json.dumps(res, indent=2)}]})


def handle_jsonrpc(request: Any) -> Optional[Dict[str, Any]]:
    """Processes one JSON-RPC 2.0 message. Returns None for a notification, which gets no reply."""
    if not isinstance(request, dict) or not isinstance(request.get("method"), str):
        return _error(None, _INVALID_REQUEST, "Request must be a JSON object with a method")
    req_id = request.get("id")
    if "id" in request and type(req_id) not in (str, int):
        return _error(None, _INVALID_REQUEST, "id must be a string or an integer")
    if request.get("jsonrpc") != "2.0":
        return _error(req_id, _INVALID_REQUEST, 'jsonrpc must be "2.0"')
    if "id" not in request:
        return None
    method = request["method"]
    params = request.get("params", {})
    if not isinstance(params, dict):
        return _error(req_id, _INVALID_PARAMS, "params must be an object")

    if method == "initialize":
        if not isinstance(params.get("protocolVersion"), str):
            return _error(req_id, _INVALID_PARAMS, "protocolVersion must be a string")
        # One revision is supported, so it is the answer to every requested version.
        return _result(
            req_id,
            {"protocolVersion": PROTOCOL_VERSION, "capabilities": {"tools": {}}, "serverInfo": SERVER_INFO},
        )
    if method == "ping":
        return _result(req_id, {})
    if method == "tools/list":
        return _result(req_id, {"tools": list_tools()})
    if method == "tools/call":
        return _call_tool_response(req_id, params)
    return _error(req_id, _METHOD_NOT_FOUND, f"Method '{method}' not found")


def serve() -> None:
    """Read one JSON-RPC message per line from stdin and write each reply to stdout."""
    print(f"QA Intelligence Hub tool server ready. Exposed tools: {len(MCP_TOOLS)}", file=sys.stderr)
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except (ValueError, RecursionError) as err:
            response: Optional[Dict[str, Any]] = _error(None, _PARSE_ERROR, f"Parse error: {err}")
        else:
            response = handle_jsonrpc(request)
        if response is not None:
            print(json.dumps(response), flush=True)


if __name__ == "__main__":
    serve()
