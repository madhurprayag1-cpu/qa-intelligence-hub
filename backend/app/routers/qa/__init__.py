"""QA Platform Engine Router: Regression Impact, Test Execution & AI Reporting.

Adheres strictly to AGENTS.md Sections 2, 5, 6, 11, 12, 24, and 35:
- One connected QE system integrating SUT, Regression Impact, Test Runner, Quality Gate, and Reporting Agent
- Exposes /qa/layers for test pyramid topology
- Exposes /qa/regression/impact for PR git diff impact calculation
- Exposes /qa/test-runner/execute: a simulated demo run (never saved, never evidence)
- Exposes /qa/reporting/release-report for a template release summary (advisory, approves nothing)

The routes live in cohesive modules of this package (gap review S22); this
module assembles them into one ``router`` under ``/qa`` and re-exports the
names the single-file ``app.routers.qa`` module had, so imports keep working:

- ``_common``: engine paths, auth dependencies, input caps
- ``pipeline``: test pyramid, regression impact, simulated runner, agent reports, load test, orchestrator
- ``lifecycle``: requirement traceability and production incidents
- ``runtime``: process metrics, AI provider status, runtime QA domain, serving revision
- ``catalog``: prebuilt capability catalog (read-only, cached)
- ``evidence``: execution evidence explorer (latest evidence, tests, runs)

The catalog cache lives in ``app.routers.qa.catalog``: patch it there.
"""

import json  # noqa: F401  (kept importable as app.routers.qa.json)
import os  # noqa: F401  (kept importable as app.routers.qa.os)

from fastapi import APIRouter, Depends

from app.core.rate_limit import enforce_qa_post_rate_limit
from app.routers.qa import catalog, evidence, lifecycle, pipeline, runtime
from app.routers.qa._common import (  # noqa: F401  (re-exported)
    _REPO_ROOT,
    AUTHENTICATED,
    INCIDENT_RESPONDERS,
    MAX_LIST_ITEMS,
    MAX_PAGE_SIZE,
    QA_STAFF,
    LongText,
    PageSize,
    PathText,
    SearchQuery,
    ShortQuery,
    ShortText,
    logger,
)
from app.routers.qa.catalog import (  # noqa: F401  (re-exported)
    _CATALOG_RESPONSES,
    _CATALOG_UNAVAILABLE,
    _MASTER_CATALOG_PATH,
    _catalog_lock,
    _load_master_catalog,
    _require_master_catalog,
    get_capability_catalog,
    get_capability_details,
    get_catalog_summary,
    list_capabilities,
)
from app.routers.qa.evidence import (  # noqa: F401  (re-exported)
    get_latest_evidence,
    get_run_details,
    get_run_tests,
    get_test_details,
    list_runs,
    list_tests,
)
from app.routers.qa.lifecycle import (  # noqa: F401  (re-exported)
    EngineeringPlanRequest,
    ProductionObservationRequest,
    RequirementAnalysisRequest,
    ResolveIncidentRequest,
    analyze_requirement,
    create_engineering_plan,
    get_production_incident,
    get_requirement_test_plan,
    get_requirement_trace,
    list_production_incidents,
    record_production_observation,
    resolve_production_incident,
)
from app.routers.qa.pipeline import (  # noqa: F401  (re-exported)
    PRESET_PR_DIFFS,
    TEST_LAYERS,
    GenerateReleaseReportRequest,
    OrchestratorRunRequest,
    PerformanceStressTestRequest,
    RegressionImpactRequest,
    SelfHealSelectorRequest,
    TestRunnerExecuteRequest,
    calculate_regression_impact,
    execute_test_runner,
    generate_release_report,
    get_test_layers,
    run_stress_test,
    self_heal_selector,
    trigger_orchestrator_loop,
)
from app.routers.qa.runtime import (  # noqa: F401  (re-exported)
    get_ai_providers_status,
    get_runtime_domain_status,
    get_runtime_metrics,
    get_serving_revision,
)
from app.schemas.qa import TestItemResult, TestRunnerExecuteResponse  # noqa: F401  (re-exported)
from domain_registry import UnsupportedDomainError, domain_registry  # noqa: F401  (re-exported)

# Every POST under /qa shares one per-client budget (app/core/rate_limit.py); GETs are not counted.
router = APIRouter(prefix="/qa", tags=["qa-engine"], dependencies=[Depends(enforce_qa_post_rate_limit)])
for _module in (pipeline, lifecycle, runtime, catalog, evidence):
    router.include_router(_module.router)


def __getattr__(name):
    # Read the live catalog cache (it is rebound on every reload), not a stale copy.
    if name == "_catalog_cache":
        return catalog._catalog_cache
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
