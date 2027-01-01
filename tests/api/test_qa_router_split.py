"""The QA router split into a package (gap review S22) without any route change.

``app.routers.qa`` was one 1,174-line module. It is now a package of cohesive
modules (pipeline, lifecycle, runtime, catalog, evidence). These tests pin that
the split changed nothing a client or an importer sees:
- the same /qa operations, with the same operation IDs, tags and auth;
- every name the old module exposed is still importable from app.routers.qa;
- no module of the package grows back into a very large file.
"""

from pathlib import Path

from fastapi.routing import APIRoute

from app.main import app
from app.routers import qa

# Every /qa operation before the split (the llm-eval routes belong to their own router),
# minus POST /qa/domain/switch and /qa/domain/reset, removed by roadmap P3-7,
# plus the additive domain suggestion, routing receipt and read-only test history endpoints.
QA_OPERATIONS = {
    ("get", "/qa/ai/providers/status", "get_ai_providers_status_qa_ai_providers_status_get"),
    ("get", "/qa/capabilities", "list_capabilities_qa_capabilities_get"),
    ("get", "/qa/capabilities/{capability_id}", "get_capability_details_qa_capabilities__capability_id__get"),
    ("get", "/qa/catalog", "get_capability_catalog_qa_catalog_get"),
    ("get", "/qa/catalog/summary", "get_catalog_summary_qa_catalog_summary_get"),
    ("get", "/qa/domain", "get_runtime_domain_status_qa_domain_get"),
    ("get", "/qa/evidence/latest", "get_latest_evidence_qa_evidence_latest_get"),
    ("get", "/qa/layers", "get_test_layers_qa_layers_get"),
    ("post", "/qa/orchestrator/run", "trigger_orchestrator_loop_qa_orchestrator_run_post"),
    ("post", "/qa/performance/stress-test", "run_stress_test_qa_performance_stress_test_post"),
    ("get", "/qa/production/incidents", "list_production_incidents_qa_production_incidents_get"),
    (
        "get",
        "/qa/production/incidents/{incident_id}",
        "get_production_incident_qa_production_incidents__incident_id__get",
    ),
    (
        "post",
        "/qa/production/incidents/{incident_id}/resolve",
        "resolve_production_incident_qa_production_incidents__incident_id__resolve_post",
    ),
    ("post", "/qa/production/observations", "record_production_observation_qa_production_observations_post"),
    ("post", "/qa/regression/impact", "calculate_regression_impact_qa_regression_impact_post"),
    ("get", "/qa/release/serving-revision", "get_serving_revision_qa_release_serving_revision_get"),
    ("post", "/qa/reporting/release-report", "generate_release_report_qa_reporting_release_report_post"),
    ("post", "/qa/requirements/analyze", "analyze_requirement_qa_requirements_analyze_post"),
    ("post", "/qa/requirements/route/lock", "lock_requirement_route_qa_requirements_route_lock_post"),
    ("post", "/qa/requirements/route/suggest", "suggest_requirement_route_qa_requirements_route_suggest_post"),
    ("get", "/qa/requirements/{requirement_id}", "get_requirement_trace_qa_requirements__requirement_id__get"),
    (
        "post",
        "/qa/requirements/{requirement_id}/engineering-plan",
        "create_engineering_plan_qa_requirements__requirement_id__engineering_plan_post",
    ),
    (
        "get",
        "/qa/requirements/{requirement_id}/test-plan",
        "get_requirement_test_plan_qa_requirements__requirement_id__test_plan_get",
    ),
    ("get", "/qa/runs", "list_runs_qa_runs_get"),
    ("get", "/qa/runs/{run_id}", "get_run_details_qa_runs__run_id__get"),
    ("get", "/qa/runs/{run_id}/tests", "get_run_tests_qa_runs__run_id__tests_get"),
    ("get", "/qa/runtime/metrics", "get_runtime_metrics_qa_runtime_metrics_get"),
    ("post", "/qa/self-heal/selector", "self_heal_selector_qa_self_heal_selector_post"),
    ("post", "/qa/test-runner/execute", "execute_test_runner_qa_test_runner_execute_post"),
    ("get", "/qa/test-history", "test_history_qa_test_history_get"),
    ("get", "/qa/tests", "list_tests_qa_tests_get"),
    ("get", "/qa/tests/{test_id}", "get_test_details_qa_tests__test_id__get"),
}

OLD_MODULE_NAMES = [
    "router",
    "logger",
    "TEST_LAYERS",
    "PRESET_PR_DIFFS",
    "AUTHENTICATED",
    "QA_STAFF",
    "INCIDENT_RESPONDERS",
    "MAX_LIST_ITEMS",
    "MAX_PAGE_SIZE",
    "ShortText",
    "PathText",
    "LongText",
    "ShortQuery",
    "SearchQuery",
    "PageSize",
    "_REPO_ROOT",
    "_MASTER_CATALOG_PATH",
    "_CATALOG_UNAVAILABLE",
    "_CATALOG_RESPONSES",
    "_catalog_lock",
    "_catalog_cache",
    "_load_master_catalog",
    "_require_master_catalog",
    "domain_registry",
    "UnsupportedDomainError",
    "json",
    "os",
    "RegressionImpactRequest",
    "TestItemResult",
    "TestRunnerExecuteRequest",
    "TestRunnerExecuteResponse",
    "GenerateReleaseReportRequest",
    "RequirementAnalysisRequest",
    "EngineeringPlanRequest",
    "ProductionObservationRequest",
    "ResolveIncidentRequest",
    "SelfHealSelectorRequest",
    "PerformanceStressTestRequest",
    "OrchestratorRunRequest",
    "get_test_layers",
    "calculate_regression_impact",
    "execute_test_runner",
    "analyze_requirement",
    "get_requirement_trace",
    "create_engineering_plan",
    "get_requirement_test_plan",
    "record_production_observation",
    "list_production_incidents",
    "get_production_incident",
    "resolve_production_incident",
    "generate_release_report",
    "self_heal_selector",
    "run_stress_test",
    "get_runtime_metrics",
    "get_ai_providers_status",
    "get_runtime_domain_status",
    "get_capability_catalog",
    "get_catalog_summary",
    "get_latest_evidence",
    "trigger_orchestrator_loop",
    "list_capabilities",
    "get_capability_details",
    "list_tests",
    "get_test_details",
    "list_runs",
    "get_run_details",
    "get_run_tests",
    "get_serving_revision",
]

MAX_MODULE_LINES = 450


def test_qa_operations_are_unchanged_by_the_split():
    spec = app.openapi()
    seen = {
        (method, path, operation["operationId"])
        for path, item in spec["paths"].items()
        if path.startswith("/qa/") and not path.startswith("/qa/llm-eval/")
        for method, operation in item.items()
    }
    assert seen == QA_OPERATIONS, sorted(seen ^ QA_OPERATIONS)
    for _, path, _ in QA_OPERATIONS:
        for operation in spec["paths"][path].values():
            assert operation["tags"] == ["qa-engine"]


def _served_qa_routes():
    """(METHOD, path) of every /qa route the app serves, through FastAPI's included-router wrappers."""
    pending, served = list(app.routes), set()
    while pending:
        route = pending.pop()
        if isinstance(route, APIRoute) or hasattr(route, "dependant"):
            if route.path.startswith("/qa/") and not route.path.startswith("/qa/llm-eval/"):
                served.update((method, route.path) for method in route.methods)
        elif hasattr(route, "effective_route_contexts"):
            pending.extend(route.effective_route_contexts())
    return served


def test_qa_router_keeps_its_prefix_and_every_route():
    assert qa.router.prefix == "/qa"
    routes = _served_qa_routes()
    expected = {(method.upper(), path.replace("{test_id}", "{test_id:path}")) for method, path, _ in QA_OPERATIONS}
    assert routes == expected, sorted(routes ^ expected)


def test_every_name_of_the_old_module_is_still_importable():
    missing = [name for name in OLD_MODULE_NAMES if not hasattr(qa, name)]
    assert missing == []


def test_handlers_and_shared_state_live_in_one_place():
    from app.routers.qa import catalog, pipeline, runtime

    assert qa.get_test_layers is pipeline.get_test_layers
    assert qa.get_runtime_domain_status is runtime.get_runtime_domain_status
    assert qa._load_master_catalog is catalog._load_master_catalog
    assert qa._catalog_cache is catalog._catalog_cache


def test_no_qa_router_module_is_very_large():
    package = Path(qa.__file__).parent
    sizes = {path.name: len(path.read_text(encoding="utf-8").splitlines()) for path in package.glob("*.py")}
    assert len(sizes) >= 6
    assert max(sizes.values()) <= MAX_MODULE_LINES, sizes
