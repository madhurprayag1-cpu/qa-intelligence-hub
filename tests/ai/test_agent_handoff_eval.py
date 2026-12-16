"""Multi-agent handoff and tool-call evaluation (ai-engine/agent_evaluation.py, gap S26).

Deterministic harness: rule-based agents, local tools over synthetic data, no model.
Each negative test breaks one thing in a good trace and checks that the evaluator
names that failure, so the evaluator is shown to catch it (not just to pass).
"""

import copy

import pytest

from agent_evaluation import (
    RCA_AGENT,
    REPORTER_AGENT,
    STANDARD_HANDOFF_SCENARIOS,
    TRIAGE_AGENT,
    ToolCall,
    TriageRCAReporterPipeline,
    evaluate_multi_agent_handoffs,
    evaluate_trace,
)


async def _good_trace(scenario=None):
    scenario = scenario or STANDARD_HANDOFF_SCENARIOS[0]
    return scenario, await TriageRCAReporterPipeline().run(scenario)


@pytest.mark.anyio
async def test_standard_handoff_scenarios_all_pass():
    report = await evaluate_multi_agent_handoffs()
    assert report.harness == "deterministic_rule_based_agents_no_llm"
    assert report.total_scenarios == len(STANDARD_HANDOFF_SCENARIOS) >= 3
    assert report.passed_scenarios == report.total_scenarios, [d["failures"] for d in report.details]
    for rate in (
        report.tool_selection_accuracy,
        report.argument_validity_rate,
        report.call_order_accuracy,
        report.handoff_context_completeness,
        report.outcome_accuracy,
    ):
        assert rate == 1.0


@pytest.mark.anyio
async def test_pipeline_trace_records_calls_and_context_carried_across_handoffs():
    scenario, trace = await _good_trace()
    assert [(c.agent, c.tool) for c in trace.tool_calls] == scenario.expected_calls
    to_rca, to_reporter = trace.handoffs
    assert (to_rca.from_agent, to_rca.to_agent) == (TRIAGE_AGENT, RCA_AGENT)
    assert to_rca.context["owner"] == "team-payments" and to_rca.context["status_code"] == 504
    assert (to_reporter.from_agent, to_reporter.to_agent) == (RCA_AGENT, REPORTER_AGENT)
    # Context set by the first agent reaches the last one unchanged.
    assert to_reporter.context["test_id"] == to_rca.context["test_id"] == scenario.context["test_id"]
    assert trace.final_output["defect_id"] == "DEFECT-TC-PAY-3DS-07"


@pytest.mark.anyio
async def test_wrong_tool_is_a_tool_selection_failure():
    scenario, trace = await _good_trace()
    trace.tool_calls[1] = ToolCall(
        TRIAGE_AGENT, "file_defect", {"test_id": "x", "diagnosis": "d", "severity": "LOW", "owner": "o"}
    )
    result = evaluate_trace(scenario, trace)
    assert not result["passed"] and not result["checks"]["tool_selection"]
    assert f"{TRIAGE_AGENT} did not call lookup_endpoint_owner" in result["failures"]
    assert f"{TRIAGE_AGENT} called file_defect, which it is not allowed to use" in result["failures"]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "mutate, expected",
    [
        (lambda args: args.pop("status_code"), "run_rca: missing argument 'status_code'"),
        (lambda args: args.update(status_code="504"), "run_rca: argument 'status_code' should be int"),
        (lambda args: args.update(status_code=True), "run_rca: argument 'status_code' should be int"),
        (lambda args: args.update(endpoint="  "), "run_rca: argument 'endpoint' is empty"),
        (lambda args: args.update(api_key="leak"), "run_rca: unexpected argument 'api_key'"),
        (lambda args: args.update(failure_code=7), "run_rca: argument 'failure_code' should be str"),
    ],
)
async def test_invalid_arguments_are_named(mutate, expected):
    scenario, trace = await _good_trace()
    mutate(trace.tool_calls[2].args)
    result = evaluate_trace(scenario, trace)
    assert not result["checks"]["arguments_valid"]
    assert expected in result["failures"]


@pytest.mark.anyio
async def test_unknown_tool_is_an_argument_and_selection_failure():
    scenario, trace = await _good_trace()
    trace.tool_calls.append(ToolCall(REPORTER_AGENT, "delete_database", {}))
    result = evaluate_trace(scenario, trace)
    assert "delete_database: unknown tool" in result["failures"]
    assert not result["checks"]["tool_selection"]


@pytest.mark.anyio
async def test_calls_out_of_order_fail_the_order_check():
    scenario, trace = await _good_trace()
    trace.tool_calls[2], trace.tool_calls[3] = trace.tool_calls[3], trace.tool_calls[2]
    result = evaluate_trace(scenario, trace)
    assert result["checks"]["tool_selection"], "same tools, only the order differs"
    assert not result["checks"]["call_order"]
    assert any(f.startswith("calls out of order") for f in result["failures"])


@pytest.mark.anyio
async def test_extra_calls_between_expected_steps_keep_order_valid():
    scenario, trace = await _good_trace()
    trace.tool_calls.insert(1, ToolCall(TRIAGE_AGENT, "fetch_test_logs", {"test_id": "TC-PAY-3DS-07"}))
    assert evaluate_trace(scenario, trace)["checks"]["call_order"]


@pytest.mark.anyio
@pytest.mark.parametrize("key", ["owner", "status_code", "test_id"])
async def test_handoff_missing_required_context_is_named(key):
    scenario, trace = await _good_trace()
    del trace.handoffs[0].context[key]
    result = evaluate_trace(scenario, trace)
    assert not result["checks"]["handoff_context"]
    assert f"handoff {TRIAGE_AGENT} -> {RCA_AGENT} missing '{key}'" in result["failures"]


@pytest.mark.anyio
async def test_missing_handoff_is_named():
    scenario, trace = await _good_trace()
    trace.handoffs.pop()
    result = evaluate_trace(scenario, trace)
    assert f"no handoff {RCA_AGENT} -> {REPORTER_AGENT}" in result["failures"]


@pytest.mark.anyio
async def test_wrong_outcome_fails_even_with_a_clean_trace():
    scenario = copy.deepcopy(STANDARD_HANDOFF_SCENARIOS[2])
    scenario.expected_severity = "HIGH"  # the 404 case is really LOW
    _, trace = await _good_trace(scenario)
    result = evaluate_trace(scenario, trace)
    assert result["checks"]["tool_selection"] and result["checks"]["handoff_context"]
    assert not result["checks"]["outcome"] and not result["passed"]


@pytest.mark.anyio
async def test_report_aggregates_a_broken_pipeline():
    class DropsOwner(TriageRCAReporterPipeline):
        async def run(self, scenario):
            trace = await super().run(scenario)
            trace.handoffs[0].context.pop("owner")
            return trace

    report = await evaluate_multi_agent_handoffs(pipeline=DropsOwner())
    assert report.passed_scenarios == 0
    assert report.handoff_context_completeness == 0.0
    assert report.tool_selection_accuracy == 1.0
