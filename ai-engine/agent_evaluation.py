import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple
from agents import BaseAgent, DefectRCAAgent


@dataclass
class AgentBenchmarkCase:
    id: str
    task: str
    context: Dict[str, Any]
    expected_diagnosis: str
    expected_severity: str
    allowed_tools: List[str] = field(default_factory=list)


@dataclass
class AgentEvaluationReport:
    total_cases: int
    passed_cases: int
    completion_rate: float
    diagnostic_accuracy: float
    severity_accuracy: float
    mean_latency_ms: float
    details: List[Dict[str, Any]] = field(default_factory=list)


STANDARD_RCA_BENCHMARK: List[AgentBenchmarkCase] = [
    AgentBenchmarkCase(
        id="BENCH-RCA-01",
        task="Diagnose payment 3DS timeout",
        context={
            "error_msg": "ACS Bank Timeout: 3DS challenge exceeded 30s threshold on /payments",
            "status_code": 504,
            "failure_code": "3DS_TIMEOUT",
            "endpoint": "payments",
        },
        expected_diagnosis="GATEWAY_OR_3DS_TIMEOUT",
        expected_severity="HIGH",
    ),
    AgentBenchmarkCase(
        id="BENCH-RCA-02",
        task="Diagnose flight overbooking conflict",
        context={
            "error_msg": "Insufficient seat availability for flight ID 42",
            "status_code": 409,
            "endpoint": "bookings",
        },
        expected_diagnosis="INSUFFICIENT_INVENTORY_OR_DUPLICATE",
        expected_severity="HIGH",
    ),
    AgentBenchmarkCase(
        id="BENCH-RCA-03",
        task="Diagnose missing booking entity",
        context={
            "error_msg": "Booking with reference QAH-9999 not found",
            "status_code": 404,
            "endpoint": "bookings",
        },
        expected_diagnosis="ENTITY_NOT_FOUND",
        expected_severity="LOW",
    ),
    AgentBenchmarkCase(
        id="BENCH-RCA-04",
        task="Diagnose schema contract mismatch",
        context={
            "error_msg": "Field passenger_email required but missing",
            "status_code": 422,
            "endpoint": "bookings",
        },
        expected_diagnosis="CONTRACT_VALIDATION_ERROR",
        expected_severity="LOW",
    ),
]


async def evaluate_rca_agent(
    agent: Optional[DefectRCAAgent] = None,
    dataset: Optional[List[AgentBenchmarkCase]] = None,
) -> AgentEvaluationReport:
    """Evaluates DefectRCAAgent across reasoning, accuracy, and latency dimensions (AGENTS.md Section 20)."""
    target_agent = agent or DefectRCAAgent()
    cases = dataset or STANDARD_RCA_BENCHMARK

    total = len(cases)
    completed = 0
    correct_diag = 0
    correct_sev = 0
    latencies = []
    details = []

    for case in cases:
        start = time.perf_counter()
        run = await target_agent.execute(case.task, case.context)
        latency = (time.perf_counter() - start) * 1000.0
        latencies.append(latency)

        is_completed = run.status == "COMPLETED"
        if is_completed:
            completed += 1

        # Extract diagnosis from events or output
        diag_event = next(
            (e for e in reversed(run.events) if e.event_type == "RCA_DIAGNOSED"),
            None,
        )
        meta = diag_event.metadata if diag_event else {}
        diag = meta.get("diagnosis", "")
        sev = meta.get("severity", "")

        diag_match = diag == case.expected_diagnosis
        sev_match = sev == case.expected_severity

        if diag_match:
            correct_diag += 1
        if sev_match:
            correct_sev += 1

        passed = is_completed and diag_match and sev_match

        details.append(
            {
                "case_id": case.id,
                "passed": passed,
                "diagnosis": diag,
                "expected_diagnosis": case.expected_diagnosis,
                "severity": sev,
                "expected_severity": case.expected_severity,
                "latency_ms": round(latency, 2),
            }
        )

    mean_latency = sum(latencies) / len(latencies) if latencies else 0.0

    return AgentEvaluationReport(
        total_cases=total,
        passed_cases=sum(1 for d in details if d["passed"]),
        completion_rate=completed / total if total else 0.0,
        diagnostic_accuracy=correct_diag / total if total else 0.0,
        severity_accuracy=correct_sev / total if total else 0.0,
        mean_latency_ms=round(mean_latency, 2),
        details=details,
    )


# ---------------------------------------------------------------------------
# Multi-agent handoff and tool-call evaluation (deterministic harness).
#
# This is a deterministic test harness, not a live-agent benchmark: the agents
# below are rule-based (DefectRCAAgent's offline path), the tools are local
# functions over fixed data, and no model is called. It checks the things a
# multi-agent system gets wrong that a single-agent accuracy score hides:
#   - tool selection: the expected tools were called, and only allowed ones;
#   - argument validity: required arguments present with the right types, no
#     unknown arguments;
#   - call order: the expected calls appear in the expected order;
#   - handoff: the receiving agent got every context key it needs, non-empty.
# The same evaluator scores any trace, so a real (LLM-driven) orchestrator can
# be plugged in later by producing a MultiAgentTrace.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ToolSpec:
    name: str
    required_args: Dict[str, type]
    optional_args: Dict[str, type] = field(default_factory=dict)


@dataclass
class ToolCall:
    agent: str
    tool: str
    args: Dict[str, Any]


@dataclass
class Handoff:
    from_agent: str
    to_agent: str
    context: Dict[str, Any]


@dataclass
class MultiAgentTrace:
    tool_calls: List[ToolCall] = field(default_factory=list)
    handoffs: List[Handoff] = field(default_factory=list)
    final_output: Dict[str, Any] = field(default_factory=dict)


@dataclass
class HandoffScenario:
    id: str
    task: str
    context: Dict[str, Any]
    # (agent, tool) pairs that must appear, in this order (other calls may sit between).
    expected_calls: List[Tuple[str, str]]
    # agent -> tools it may call; a call outside this list is a tool-selection error.
    allowed_tools: Dict[str, List[str]]
    # (from_agent, to_agent) -> context keys the receiver needs.
    required_handoff_context: Dict[Tuple[str, str], List[str]]
    expected_diagnosis: str
    expected_severity: str


TRIAGE_AGENT = "agent-triage"
RCA_AGENT = "agent-defect-rca"
REPORTER_AGENT = "agent-reporter"

TOOL_SPECS: Dict[str, ToolSpec] = {
    "fetch_test_logs": ToolSpec("fetch_test_logs", {"test_id": str}, {"max_lines": int}),
    "lookup_endpoint_owner": ToolSpec("lookup_endpoint_owner", {"endpoint": str}),
    "run_rca": ToolSpec("run_rca", {"error_msg": str, "status_code": int, "endpoint": str}, {"failure_code": str}),
    "file_defect": ToolSpec("file_defect", {"test_id": str, "diagnosis": str, "severity": str, "owner": str}),
}

# Fixed, synthetic tool data: the "logs" each failing test produced.
_SYNTHETIC_LOGS: Dict[str, Dict[str, Any]] = {
    "TC-PAY-3DS-07": {
        "error_msg": "ACS Bank Timeout: 3DS challenge exceeded 30s threshold",
        "status_code": 504,
        "endpoint": "payments",
        "failure_code": "3DS_TIMEOUT",
    },
    "TC-BOOK-OVB-02": {
        "error_msg": "Insufficient seat availability for flight ID 42",
        "status_code": 409,
        "endpoint": "bookings",
    },
    "TC-BOOK-404-11": {
        "error_msg": "Booking with reference QAH-9999 not found",
        "status_code": 404,
        "endpoint": "bookings",
    },
}
_ENDPOINT_OWNERS = {"payments": "team-payments", "bookings": "team-booking"}


def _standard_allowed_tools() -> Dict[str, List[str]]:
    return {
        TRIAGE_AGENT: ["fetch_test_logs", "lookup_endpoint_owner"],
        RCA_AGENT: ["run_rca"],
        REPORTER_AGENT: ["file_defect"],
    }


def _standard_handoff_context() -> Dict[Tuple[str, str], List[str]]:
    return {
        (TRIAGE_AGENT, RCA_AGENT): ["test_id", "error_msg", "status_code", "endpoint", "owner"],
        (RCA_AGENT, REPORTER_AGENT): ["test_id", "diagnosis", "severity", "owner"],
    }


_STANDARD_CALLS = [
    (TRIAGE_AGENT, "fetch_test_logs"),
    (TRIAGE_AGENT, "lookup_endpoint_owner"),
    (RCA_AGENT, "run_rca"),
    (REPORTER_AGENT, "file_defect"),
]

STANDARD_HANDOFF_SCENARIOS: List[HandoffScenario] = [
    HandoffScenario(
        id="HANDOFF-01",
        task="Triage failing test TC-PAY-3DS-07 and file a defect",
        context={"test_id": "TC-PAY-3DS-07"},
        expected_calls=list(_STANDARD_CALLS),
        allowed_tools=_standard_allowed_tools(),
        required_handoff_context=_standard_handoff_context(),
        expected_diagnosis="GATEWAY_OR_3DS_TIMEOUT",
        expected_severity="HIGH",
    ),
    HandoffScenario(
        id="HANDOFF-02",
        task="Triage failing test TC-BOOK-OVB-02 and file a defect",
        context={"test_id": "TC-BOOK-OVB-02"},
        expected_calls=list(_STANDARD_CALLS),
        allowed_tools=_standard_allowed_tools(),
        required_handoff_context=_standard_handoff_context(),
        expected_diagnosis="INSUFFICIENT_INVENTORY_OR_DUPLICATE",
        expected_severity="HIGH",
    ),
    HandoffScenario(
        id="HANDOFF-03",
        task="Triage failing test TC-BOOK-404-11 and file a defect",
        context={"test_id": "TC-BOOK-404-11"},
        expected_calls=list(_STANDARD_CALLS),
        allowed_tools=_standard_allowed_tools(),
        required_handoff_context=_standard_handoff_context(),
        expected_diagnosis="ENTITY_NOT_FOUND",
        expected_severity="LOW",
    ),
]


class TriageRCAReporterPipeline:
    """Deterministic three-agent pipeline: triage -> RCA -> reporter.

    The triage agent reads the failing test's logs and the endpoint owner with its
    tools, then hands off to DefectRCAAgent (offline rule-based path), whose
    diagnosis is handed to the reporter, which files the defect. Every tool call
    and handoff is recorded in a MultiAgentTrace for the evaluator.
    """

    def __init__(self, rca_agent: Optional[DefectRCAAgent] = None):
        from app.core.ai_provider import MockAIProvider

        self.rca_agent = rca_agent or DefectRCAAgent(ai_provider=MockAIProvider())

    def _call(self, trace: MultiAgentTrace, agent: str, tool: str, **args: Any) -> Any:
        trace.tool_calls.append(ToolCall(agent=agent, tool=tool, args=dict(args)))
        if tool == "fetch_test_logs":
            return dict(_SYNTHETIC_LOGS.get(args["test_id"], {}))
        if tool == "lookup_endpoint_owner":
            return _ENDPOINT_OWNERS.get(args["endpoint"], "team-unassigned")
        if tool == "file_defect":
            return f"DEFECT-{args['test_id']}"
        raise ValueError(f"unknown tool {tool}")

    async def run(self, scenario: HandoffScenario) -> MultiAgentTrace:
        trace = MultiAgentTrace()
        test_id = scenario.context["test_id"]
        logs = self._call(trace, TRIAGE_AGENT, "fetch_test_logs", test_id=test_id, max_lines=200)
        owner = self._call(trace, TRIAGE_AGENT, "lookup_endpoint_owner", endpoint=logs.get("endpoint", ""))
        to_rca = {"test_id": test_id, "owner": owner, **logs}
        trace.handoffs.append(Handoff(TRIAGE_AGENT, RCA_AGENT, dict(to_rca)))

        rca_args = {k: to_rca[k] for k in ("error_msg", "status_code", "endpoint", "failure_code") if k in to_rca}
        trace.tool_calls.append(ToolCall(agent=RCA_AGENT, tool="run_rca", args=dict(rca_args)))
        run = await self.rca_agent.execute(f"Diagnose failure of {test_id}", rca_args)
        diagnosed = next((e for e in reversed(run.events) if e.event_type == "RCA_DIAGNOSED"), None)
        meta = diagnosed.metadata if diagnosed else {}
        to_reporter = {
            "test_id": test_id,
            "owner": owner,
            "diagnosis": meta.get("diagnosis", ""),
            "severity": meta.get("severity", ""),
        }
        trace.handoffs.append(Handoff(RCA_AGENT, REPORTER_AGENT, dict(to_reporter)))

        defect_id = self._call(trace, REPORTER_AGENT, "file_defect", **to_reporter)
        trace.final_output = {**to_reporter, "defect_id": defect_id, "rca_status": run.status}
        return trace


def _arguments_valid(call: ToolCall, specs: Dict[str, ToolSpec]) -> List[str]:
    """Problems with one call's arguments (empty list when valid)."""
    spec = specs.get(call.tool)
    if spec is None:
        return [f"{call.tool}: unknown tool"]
    problems = []
    for name, kind in spec.required_args.items():
        if name not in call.args:
            problems.append(f"{call.tool}: missing argument '{name}'")
        elif isinstance(call.args[name], bool) or not isinstance(call.args[name], kind):
            problems.append(f"{call.tool}: argument '{name}' should be {kind.__name__}")
        elif kind is str and not call.args[name].strip():
            problems.append(f"{call.tool}: argument '{name}' is empty")
    allowed = set(spec.required_args) | set(spec.optional_args)
    for name in call.args:
        if name not in allowed:
            problems.append(f"{call.tool}: unexpected argument '{name}'")
        elif name in spec.optional_args and not isinstance(call.args[name], spec.optional_args[name]):
            problems.append(f"{call.tool}: argument '{name}' should be {spec.optional_args[name].__name__}")
    return problems


def _in_order(expected: List[Tuple[str, str]], actual: List[Tuple[str, str]]) -> bool:
    """True when expected is a subsequence of actual (same relative order)."""
    remaining = iter(actual)
    return all(step in remaining for step in expected)


def evaluate_trace(
    scenario: HandoffScenario,
    trace: MultiAgentTrace,
    specs: Optional[Dict[str, ToolSpec]] = None,
) -> Dict[str, Any]:
    """Score one multi-agent trace. Each check returns named failures, so a report says why."""
    specs = specs or TOOL_SPECS
    actual = [(c.agent, c.tool) for c in trace.tool_calls]

    selection_failures = [
        f"{agent} did not call {tool}" for agent, tool in scenario.expected_calls if (agent, tool) not in actual
    ]
    selection_failures += [
        f"{c.agent} called {c.tool}, which it is not allowed to use"
        for c in trace.tool_calls
        if c.tool not in scenario.allowed_tools.get(c.agent, [])
    ]
    argument_failures = [problem for c in trace.tool_calls for problem in _arguments_valid(c, specs)]
    order_ok = _in_order(scenario.expected_calls, actual)

    handoff_failures = []
    for (sender, receiver), keys in scenario.required_handoff_context.items():
        handoff = next((h for h in trace.handoffs if (h.from_agent, h.to_agent) == (sender, receiver)), None)
        if handoff is None:
            handoff_failures.append(f"no handoff {sender} -> {receiver}")
            continue
        handoff_failures += [
            f"handoff {sender} -> {receiver} missing '{key}'"
            for key in keys
            if handoff.context.get(key) in (None, "", [], {})
        ]

    outcome_ok = (
        trace.final_output.get("diagnosis") == scenario.expected_diagnosis
        and trace.final_output.get("severity") == scenario.expected_severity
    )
    checks = {
        "tool_selection": not selection_failures,
        "arguments_valid": not argument_failures,
        "call_order": order_ok,
        "handoff_context": not handoff_failures,
        "outcome": outcome_ok,
    }
    return {
        "scenario_id": scenario.id,
        "passed": all(checks.values()),
        "checks": checks,
        "failures": selection_failures
        + argument_failures
        + ([] if order_ok else [f"calls out of order: expected {scenario.expected_calls}, got {actual}"])
        + handoff_failures
        + (
            []
            if outcome_ok
            else [
                f"outcome {trace.final_output.get('diagnosis')}/{trace.final_output.get('severity')} != "
                f"{scenario.expected_diagnosis}/{scenario.expected_severity}"
            ]
        ),
        "tool_calls": len(trace.tool_calls),
        "handoffs": len(trace.handoffs),
    }


@dataclass
class MultiAgentEvaluationReport:
    harness: str
    total_scenarios: int
    passed_scenarios: int
    tool_selection_accuracy: float
    argument_validity_rate: float
    call_order_accuracy: float
    handoff_context_completeness: float
    outcome_accuracy: float
    details: List[Dict[str, Any]] = field(default_factory=list)


async def evaluate_multi_agent_handoffs(
    pipeline: Optional[Any] = None,
    scenarios: Optional[List[HandoffScenario]] = None,
) -> MultiAgentEvaluationReport:
    """Run each scenario through the pipeline and score its trace (deterministic harness)."""
    target = pipeline or TriageRCAReporterPipeline()
    cases = scenarios or STANDARD_HANDOFF_SCENARIOS
    details = [evaluate_trace(case, await target.run(case)) for case in cases]
    total = len(details)

    def rate(check: str) -> float:
        return round(sum(1 for d in details if d["checks"][check]) / total, 4) if total else 0.0

    return MultiAgentEvaluationReport(
        harness="deterministic_rule_based_agents_no_llm",
        total_scenarios=total,
        passed_scenarios=sum(1 for d in details if d["passed"]),
        tool_selection_accuracy=rate("tool_selection"),
        argument_validity_rate=rate("arguments_valid"),
        call_order_accuracy=rate("call_order"),
        handoff_context_completeness=rate("handoff_context"),
        outcome_accuracy=rate("outcome"),
        details=details,
    )
