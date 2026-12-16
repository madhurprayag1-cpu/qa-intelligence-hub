"""Test pyramid, regression impact, simulated runner, agent reports, load test and orchestrator routes."""

import asyncio
import time
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.core.config import settings
from app.routers.qa import catalog as _catalog
from app.routers.qa._common import MAX_LIST_ITEMS, QA_STAFF, LongText, PathText, ShortText
from app.schemas.common import ErrorDetail
from app.schemas.qa import (
    QaLayersResponse,
    QaOrchestratorRun,
    QaLoadTestResult,
    QaRegressionImpactResponse,
    QaReleaseReport,
    QaSelfHealResponse,
    TestItemResult,
    TestRunnerExecuteResponse,
)
from agents import ReportingAgent, UIHealingAgent
from load_generator import execute_load_test
from quality_gate import PRESET_POLICIES, QualityGateInput, evaluate_policy_gate
from regression_selector import select_regression_tests

router = APIRouter()

TEST_LAYERS: List[Dict[str, Any]] = [
    {
        "id": "database",
        "name": "Database Invariants",
        "path": "tests/database/",
        "test_count": 10,
        "description": "Foreign keys, transaction rollbacks, uniqueness, atomic inventory, and RAG chunk persistence",
        "layer_type": "Data Integrity",
    },
    {
        "id": "regression",
        "name": "Regression Selector",
        "path": "tests/regression/",
        "test_count": 12,
        "description": "Git diff impact analysis, multi-file PR union resolution, and tag filtering",
        "layer_type": "Impact Analysis",
    },
    {
        "id": "contract",
        "name": "OpenAPI Contract",
        "path": "tests/contract/",
        "test_count": 5,
        "description": "OpenAPI schema adherence, catalog schemas, and parameter boundary contracts",
        "layer_type": "Contract Governance",
    },
    {
        "id": "unit",
        "name": "Unit & Quality Gate",
        "path": "tests/unit/",
        "test_count": 22,
        "description": "Policy engine math, parsers (JUnit/Playwright), test data factories, and AI unit logic",
        "layer_type": "Component Unit",
    },
    {
        "id": "api",
        "name": "REST API Suite",
        "path": "tests/api/",
        "test_count": 41,
        "description": "Full SUT flight search, bookings, 3DS payments, ancillaries, cancellations, and defect injection",
        "layer_type": "Integration API",
    },
    {
        "id": "security",
        "name": "Security & RBAC",
        "path": "tests/security/",
        "test_count": 15,
        "description": "SQL injection, XSS sanitization, PCI DSS PAN masking, JWT validation, and IDOR protection",
        "layer_type": "AppSec Verification",
    },
    {
        "id": "ai",
        "name": "AI & RAG Platform",
        "path": "tests/ai/",
        "test_count": 22,
        "description": "Provider abstraction, groundedness evaluator, hallucination detection, and MCP tool protocols",
        "layer_type": "AI Reliability",
    },
    {
        "id": "agents",
        "name": "Specialist Agents",
        "path": "tests/agents/",
        "test_count": 10,
        "description": "Defect RCA agent benchmark accuracy and Security Testing Agent attack vector probes",
        "layer_type": "Agentic Evaluation",
    },
    {
        "id": "performance",
        "name": "Performance Benchmarks",
        "path": "tests/performance/",
        "test_count": 3,
        "description": "Latency percentiles (p95 < 250ms), concurrent load throughput, and observability overhead",
        "layer_type": "Performance SLA",
    },
]

PRESET_PR_DIFFS: Dict[str, List[str]] = {
    "PAYMENTS_3DS": [
        "backend/app/routers/payments.py",
        "backend/app/models/payment.py",
        "frontend/src/App.tsx",
    ],
    "DATABASE_SCHEMA": [
        "alembic/versions/001_initial_schema.py",
        "backend/app/models/booking.py",
        "backend/app/db/database.py",
    ],
    "SECURITY_AUTH": [
        "backend/app/core/auth.py",
        "backend/app/routers/auth.py",
    ],
    "AI_RAG_PIPELINE": [
        "ai-engine/rag.py",
        "ai-engine/agents.py",
        "backend/app/routers/ai.py",
    ],
    "FULL_PLATFORM": [
        "backend/app/routers/payments.py",
        "backend/app/models/flight.py",
        "ai-engine/rag.py",
        "frontend/src/App.tsx",
        "qa-engine/quality_gate.py",
    ],
}


class RegressionImpactRequest(BaseModel):
    changed_files: Optional[List[PathText]] = Field(default=None, max_length=MAX_LIST_ITEMS)
    preset: Optional[ShortText] = None


class TestRunnerExecuteRequest(BaseModel):
    layer: Optional[ShortText] = None
    tag: Optional[ShortText] = None
    files: Optional[List[PathText]] = Field(default=None, max_length=MAX_LIST_ITEMS)
    policy_name: ShortText = "PRODUCTION_STRICT"
    evaluate_quality_gate: bool = True


class GenerateReleaseReportRequest(BaseModel):
    policy_name: ShortText = "PRODUCTION_STRICT"
    total_tests: int = Field(default=0, ge=0)
    passed_tests: int = Field(default=0, ge=0)
    failed_tests: int = Field(default=0, ge=0)
    critical_defects: int = Field(default=0, ge=0)
    contract_failures: int = Field(default=0, ge=0)
    security_vulnerabilities: int = Field(default=0, ge=0)
    rag_groundedness_score: float = Field(default=0.95, ge=0.0, le=1.0)
    quality_gate_status: ShortText = "PASSED"
    violations: List[LongText] = Field(default_factory=list, max_length=MAX_LIST_ITEMS)


@router.get("/layers", response_model=QaLayersResponse, response_model_exclude_unset=True)
def get_test_layers(include_all: bool = False):
    """Returns the comprehensive test pyramid topology."""
    if include_all:
        data = _catalog._load_master_catalog()
        if data is not None:
            by_layer = data.get("summary", {}).get("by_layer", {})
            full_layers = [
                {
                    "id": "database",
                    "name": "Database Invariants",
                    "path": "tests/database/",
                    "test_count": by_layer.get("DATABASE", 18),
                    "description": "Foreign keys, transaction rollbacks, uniqueness, atomic inventory, and RAG chunk persistence",
                    "layer_type": "Data Integrity",
                },
                {
                    "id": "regression",
                    "name": "Regression Selector",
                    "path": "tests/regression/",
                    "test_count": by_layer.get("REGRESSION", 12),
                    "description": "Git diff impact analysis, multi-file PR union resolution, and tag filtering",
                    "layer_type": "Impact Analysis",
                },
                {
                    "id": "contract",
                    "name": "OpenAPI Contract",
                    "path": "tests/contract/",
                    "test_count": by_layer.get("CONTRACT", 5),
                    "description": "OpenAPI schema adherence, catalog schemas, and parameter boundary contracts",
                    "layer_type": "Contract Governance",
                },
                {
                    "id": "unit",
                    "name": "Unit & Quality Gate",
                    "path": "tests/unit/",
                    "test_count": by_layer.get("UNIT", 68),
                    "description": "Policy engine math, parsers (JUnit/Playwright), test data factories, and AI unit logic",
                    "layer_type": "Component Unit",
                },
                {
                    "id": "api",
                    "name": "REST API Suite",
                    "path": "tests/api/",
                    "test_count": by_layer.get("API", 66),
                    "description": "Full SUT flight search, bookings, 3DS payments, ancillaries, cancellations, and defect injection",
                    "layer_type": "Integration API",
                },
                {
                    "id": "security",
                    "name": "Security & RBAC",
                    "path": "tests/security/",
                    "test_count": by_layer.get("SECURITY", 41),
                    "description": "SQL injection, XSS sanitization, PCI DSS PAN masking, JWT validation, and IDOR protection",
                    "layer_type": "AppSec Verification",
                },
                {
                    "id": "ai",
                    "name": "AI & RAG Platform",
                    "path": "tests/ai/",
                    "test_count": by_layer.get("AI_RAG", 67),
                    "description": "Provider abstraction, groundedness evaluator, hallucination detection, 10D RAG dataset, and MCP tool protocols",
                    "layer_type": "AI Reliability",
                },
                {
                    "id": "agents",
                    "name": "Specialist Agents",
                    "path": "tests/agents/",
                    "test_count": by_layer.get("AGENTS", 44),
                    "description": "Defect RCA agent benchmark accuracy and Security Testing Agent attack vector probes",
                    "layer_type": "Agentic Evaluation",
                },
                {
                    "id": "domain",
                    "name": "Domain Packs",
                    "path": "domains/",
                    "test_count": by_layer.get("DOMAIN_PACK", 83),
                    "description": "Multi-industry domain validation: Airline NDC, Healthcare HL7/FHIR, Fintech ISO20022, Ecommerce, Telecom",
                    "layer_type": "Domain Engineering",
                },
                {
                    "id": "ui",
                    "name": "Playwright UI & E2E",
                    "path": "tests/ui/",
                    "test_count": by_layer.get("UI_E2E", 66),
                    "description": "Playwright browser automation: bookings, payment flows, self-healing, multi-domain E2E journeys",
                    "layer_type": "End-to-End UI",
                },
                {
                    "id": "performance",
                    "name": "Performance Benchmarks",
                    "path": "tests/performance/",
                    "test_count": by_layer.get("PERFORMANCE", 6),
                    "description": "Latency percentiles (p95 < 250ms), concurrent load throughput, and observability overhead",
                    "layer_type": "Performance SLA",
                },
            ]
            total_capabilities = sum(layer["test_count"] for layer in full_layers)
            return {
                "total_layers": len(full_layers),
                # Keep total_tests as a compatibility alias; these values are
                # cataloged capabilities, not a single CI execution's test count.
                "total_tests": total_capabilities,
                "total_capabilities": total_capabilities,
                "layers": full_layers,
            }
    total_tests = sum(layer["test_count"] for layer in TEST_LAYERS)
    return {
        "total_layers": len(TEST_LAYERS),
        "total_tests": total_tests,
        "layers": TEST_LAYERS,
    }


@router.post("/regression/impact", response_model=QaRegressionImpactResponse)
def calculate_regression_impact(req: RegressionImpactRequest):
    """Calculates minimal test impact set for a set of changed files or PR preset."""
    if req.preset and req.preset in PRESET_PR_DIFFS:
        files = PRESET_PR_DIFFS[req.preset]
    elif req.changed_files:
        files = req.changed_files
    else:
        files = PRESET_PR_DIFFS["PAYMENTS_3DS"]

    plan = select_regression_tests(files)
    return {
        "changed_files": plan.changed_files,
        "selected_test_files": plan.selected_test_files,
        "selected_tags": plan.selected_tags,
        "pytest_command": plan.pytest_command,
        "playwright_command": plan.playwright_command,
        "reasoning": plan.reasoning,
        "test_count": len(plan.selected_test_files),
    }


@router.post("/test-runner/execute", response_model=TestRunnerExecuteResponse, dependencies=[QA_STAFF])
def execute_test_runner(req: TestRunnerExecuteRequest):
    """
    Simulated demo run: generates a PASSED result for every cataloged test slot in the
    selected layer(s) without executing anything. The response is marked
    ``mode: "simulated"`` and is never saved to quality-gate history, so it cannot be
    mistaken for release evidence. Real results come from revision-bound CI runs.
    """
    start_time = time.time()
    selected_layers = [req.layer] if req.layer and req.layer != "all" else [layer["id"] for layer in TEST_LAYERS]

    results: List[TestItemResult] = []

    for layer_id in selected_layers:
        matched_layer = next((layer for layer in TEST_LAYERS if layer["id"] == layer_id), None)
        if not matched_layer:
            continue

        count = matched_layer["test_count"]
        layer_name = matched_layer["name"]

        for i in range(1, count + 1):
            results.append(
                TestItemResult(
                    id=f"TEST-{layer_id.upper()[:3]}-{i:02d}",
                    name=f"{layer_name} :: Spec Assertion #{i}",
                    layer=layer_id,
                    status="PASSED",
                    duration_ms=round(1.2 + (i % 3) * 0.4, 2),
                )
            )

    total = len(results)
    passed = sum(1 for r in results if r.status == "PASSED")
    failed = total - passed
    elapsed_ms = round((time.time() - start_time) * 1000, 2)

    gate_summary: Optional[Dict[str, Any]] = None

    if req.evaluate_quality_gate and total > 0:
        policy = PRESET_POLICIES.get(req.policy_name, PRESET_POLICIES["PRODUCTION_STRICT"])
        gate_input = QualityGateInput(
            total_tests=total,
            passed_tests=passed,
            failed_tests=failed,
            critical_defects=0,
            contract_failures=0,
            security_vulnerabilities=0,
            rag_groundedness_score=0.95,
        )
        gate_res = evaluate_policy_gate(gate_input, policy)

        # Simulated runs are not audit evidence: nothing is written to the
        # database, so there is no history run ID (roadmap P1-9).
        gate_summary = {
            "run_id": None,
            "simulated": True,
            "status": gate_res.status,
            "passed": gate_res.passed,
            "policy_name": policy.name,
            "pass_rate": gate_res.pass_rate,
            "violations": gate_res.violations,
        }

    return TestRunnerExecuteResponse(
        total_tests=total,
        passed_tests=passed,
        failed_tests=failed,
        duration_ms=elapsed_ms,
        results=results,
        quality_gate=gate_summary,
    )


@router.post("/reporting/release-report", response_model=QaReleaseReport)
async def generate_release_report(req: GenerateReleaseReportRequest):
    """Summarize caller telemetry without issuing production release approval."""
    agent = ReportingAgent()
    context = req.model_dump(exclude_unset=True)
    context["policy_name"] = req.policy_name if req.policy_name in PRESET_POLICIES else "Unrecognized policy"
    context["advisory_only"] = True
    run = await agent.execute(
        task="Summarize unverified release telemetry",
        context=context,
    )
    return {
        "run_id": run.run_id,
        "status": run.status,
        "report_markdown": run.output,
        "events": [
            {
                "timestamp": e.timestamp,
                "event_type": e.event_type,
                "description": e.description,
            }
            for e in run.events
        ],
    }


class SelfHealSelectorRequest(BaseModel):
    broken_selector: str = Field(..., max_length=2000, description="Broken or fragile Playwright locator")
    dom_snippet: str = Field(..., max_length=100_000, description="Target HTML DOM snippet (max 100,000 characters)")
    failure_message: str = Field(default="", max_length=10_000, description="Playwright error log")
    target_action: str = Field(default="click", max_length=50, description="Action to perform (click, fill)")


@router.post("/self-heal/selector", response_model=QaSelfHealResponse)
async def self_heal_selector(req: SelfHealSelectorRequest):
    """Invokes specialist UIHealingAgent to recover broken Playwright locators using W3C ARIA standards."""
    agent = UIHealingAgent()
    run = await agent.execute(
        task="Synthesize resilient Playwright locator",
        context=req.model_dump(),
    )
    return {
        "run_id": run.run_id,
        "status": run.status,
        "recommendation": agent.heal_selector(
            broken_selector=req.broken_selector,
            dom_snippet=req.dom_snippet,
            failure_message=req.failure_message,
            target_action=req.target_action,
        ),
    }


class PerformanceStressTestRequest(BaseModel):
    endpoint: str = Field(
        default="/search/flights?origin=ATH&destination=SKG", max_length=500, description="API route to stress test"
    )
    total_requests: int = Field(default=30, ge=5, le=300, description="Total requests to dispatch")
    concurrency: int = Field(default=6, ge=1, le=30, description="Concurrent async virtual users")


@router.post("/performance/stress-test", response_model=QaLoadTestResult, dependencies=[QA_STAFF])
async def run_stress_test(req: PerformanceStressTestRequest):
    """Executes an async high-concurrency load test and returns statistical latency distribution and RPS."""
    from fastapi.testclient import TestClient
    from app.main import app as main_app

    client = TestClient(main_app)

    async def call_endpoint():
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, lambda: client.get(req.endpoint))

    res = await execute_load_test(
        request_fn=call_endpoint,
        total_requests=req.total_requests,
        concurrency=req.concurrency,
    )
    return res.to_dict()


class OrchestratorRunRequest(BaseModel):
    policy_name: ShortText = "PRODUCTION_STRICT"
    filter_domain: Optional[ShortText] = None
    target_defect: Optional[ShortText] = None
    include_ui: bool = False


ORCHESTRATOR_RUN_DISABLED_DETAIL = (
    "The test orchestrator run is disabled on this deployment (QA_ORCHESTRATOR_RUN_ENABLED=false)"
)


@router.post(
    "/orchestrator/run",
    response_model=QaOrchestratorRun,
    responses={503: {"model": ErrorDetail, "description": "Turned off by QA_ORCHESTRATOR_RUN_ENABLED=false."}},
    dependencies=[QA_STAFF],
)
def trigger_orchestrator_loop(req: OrchestratorRunRequest):
    """Triggers the Master Agent Orchestrator closed-loop cycle.

    Answers 503 without starting a run when QA_ORCHESTRATOR_RUN_ENABLED is false.
    """
    if not settings.qa_orchestrator_run_enabled:
        raise HTTPException(status_code=503, detail=ORCHESTRATOR_RUN_DISABLED_DETAIL)
    from orchestrator import MasterAgentOrchestrator

    orchestrator = MasterAgentOrchestrator()
    report = orchestrator.run_autonomous_loop(
        policy_name=req.policy_name,
        filter_domain=req.filter_domain,
        target_defect=req.target_defect,
        include_ui=req.include_ui,
    )
    return {
        "run_id": report.run_id,
        "overall_status": report.overall_status,
        "total_duration_sec": report.total_duration_sec,
        "total_capabilities": report.total_capabilities,
        "executed_tests": report.executed_tests,
        "passed_tests": report.passed_tests,
        "failed_tests": report.failed_tests,
        "security_status": report.security_status,
        "quality_gate_status": report.quality_gate_status,
        "defects_found": report.defects_found,
        "defects_fixed": report.defects_fixed,
        "phases": [
            {
                "phase_name": p.phase_name,
                "status": p.status,
                "duration_ms": p.duration_ms,
                "details": p.details,
            }
            for p in report.phases
        ],
    }
