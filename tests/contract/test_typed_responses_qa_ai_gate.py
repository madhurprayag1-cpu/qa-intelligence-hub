"""Typed response contract for the qa, ai and quality-gate routers (roadmap P2-11).

Same pattern as test_typed_responses.py (#199): every route declares a
Pydantic ``response_model`` so the OpenAPI breaking-change gate can see its
response shape, and typing must not change what clients receive.

To prove the bytes are unchanged for routes whose answers hold run IDs and
timestamps, ``raw_bodies`` records the exact value each handler returned
(FastAPI hands it to ``fastapi.routing.serialize_response``) and the tests
require the HTTP body to equal what FastAPI sent for that value before the
route was typed (``jsonable_encoder`` + ``JSONResponse``): no key dropped,
renamed, reordered or added, and no integer turned into a float.
"""

import secrets
from typing import Any, Dict, List

import fastapi.routing
import pytest
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import TypeAdapter

import orchestrator
from app.main import app
from app.routers import ai as ai_router
from app.routers.qa import _common as qa_common
from app.schemas.ai import AiRagQueryResponse
from app.schemas.common import ErrorDetail
from app.schemas.qa import InputOrderedModel, Number, QaCatalogSummary, QaTestEvidence
from orchestrator import AutonomousRunReport, LoopPhaseResult
from rag import RAGPipeline
from tests.conftest import authenticated

# (method, path, component the 200 response references)
TYPED_ROUTES = [
    ("get", "/qa/layers", "QaLayersResponse"),
    ("post", "/qa/regression/impact", "QaRegressionImpactResponse"),
    ("post", "/qa/test-runner/execute", "TestRunnerExecuteResponse"),
    ("post", "/qa/requirements/analyze", "QaRequirementAnalysis"),
    ("post", "/qa/requirements/route/lock", "QaRoutingDecision"),
    ("post", "/qa/requirements/route/suggest", "QaDomainSuggestion"),
    ("get", "/qa/requirements/{requirement_id}", "QaRequirementTrace"),
    ("post", "/qa/requirements/{requirement_id}/engineering-plan", "QaEngineeringPlan"),
    ("get", "/qa/requirements/{requirement_id}/test-plan", "QaRequirementTestPlan"),
    ("post", "/qa/production/observations", "QaObservationRecorded"),
    ("get", "/qa/production/incidents", "QaIncidentList"),
    ("get", "/qa/production/incidents/{incident_id}", "QaIncident"),
    ("post", "/qa/production/incidents/{incident_id}/resolve", "QaIncidentResolution"),
    ("post", "/qa/reporting/release-report", "QaReleaseReport"),
    ("post", "/qa/self-heal/selector", "QaSelfHealResponse"),
    ("post", "/qa/performance/stress-test", "QaLoadTestResult"),
    ("get", "/qa/runtime/metrics", "QaRuntimeMetrics"),
    ("get", "/qa/ai/providers/status", "QaAiProvidersStatus"),
    ("get", "/qa/domain", "QaDomainStatus"),
    ("get", "/qa/catalog", "QaCatalogPage"),
    ("get", "/qa/catalog/summary", "QaCatalogSummary"),
    ("get", "/qa/evidence/latest", "QaLatestEvidence"),
    ("post", "/qa/orchestrator/run", "QaOrchestratorRun"),
    ("get", "/qa/capabilities", "QaCatalogPage"),
    ("get", "/qa/capabilities/{capability_id}", "QaCapabilityDetail"),
    ("get", "/qa/test-history", "QaTestHistory"),
    ("get", "/qa/tests", "QaTestPage"),
    ("get", "/qa/tests/{test_id}", "QaTestEvidence"),
    ("get", "/qa/runs", "QaRunPage"),
    ("get", "/qa/runs/{run_id}", "QaRunSummary"),
    ("get", "/qa/runs/{run_id}/tests", "QaTestPage"),
    ("get", "/qa/release/serving-revision", "QaServingRevision"),
    ("get", "/ai/providers", "AiProvidersResponse"),
    ("post", "/ai/evaluate/groundedness", "AiMetricResult"),
    ("post", "/ai/rag/knowledge", "AiKnowledgeIngested"),
    ("get", "/ai/rag/knowledge", "AiKnowledgeStats"),
    ("post", "/ai/rag/query", "AiRagQueryResponse"),
    ("post", "/ai/rca", "AiRcaResponse"),
    ("post", "/ai/rca/remediate", "AiRemediationResponse"),
    ("post", "/ai/security/audit", "AiSecurityAuditResponse"),
    ("post", "/ai/security/scan-suite", "AiSecurityScanReport"),
    ("post", "/quality-gate/evaluate", "QualityGateResponse"),
    ("get", "/quality-gate/runs/{run_id}", "QualityGateResponse"),
    ("post", "/quality-gate/override", "QualityGateOverrideResponse"),
]
# Routes whose success schema is a container of a model rather than the model itself.
CONTAINER_ROUTES = {
    ("get", "/quality-gate/policies"): ("additionalProperties", "QualityPolicySchema"),
    ("get", "/quality-gate/runs"): ("items", "QualityGateResponse"),
}
# /qa/llm-eval belongs to the llm_eval router (already typed, not part of this change).
ROUTER_PREFIXES = ("/qa/", "/ai/", "/quality-gate/")
OTHER_ROUTERS = ("/qa/llm-eval/",)

DOCUMENTED_ERRORS = [
    ("get", "/qa/requirements/{requirement_id}", "404"),
    ("post", "/qa/requirements/{requirement_id}/engineering-plan", "400"),
    ("post", "/qa/requirements/{requirement_id}/engineering-plan", "404"),
    ("get", "/qa/requirements/{requirement_id}/test-plan", "404"),
    ("get", "/qa/production/incidents/{incident_id}", "404"),
    ("post", "/qa/production/incidents/{incident_id}/resolve", "404"),
    ("get", "/qa/catalog", "503"),
    ("get", "/qa/catalog/summary", "503"),
    ("get", "/qa/capabilities", "503"),
    ("get", "/qa/capabilities/{capability_id}", "404"),
    ("get", "/qa/tests", "404"),
    ("get", "/qa/tests/{test_id}", "404"),
    ("get", "/qa/runs/{run_id}", "404"),
    ("get", "/qa/runs/{run_id}/tests", "404"),
    ("post", "/ai/rag/knowledge", "400"),
    ("post", "/ai/rag/query", "400"),
    ("post", "/ai/rag/query", "502"),
    ("post", "/ai/rag/query", "503"),
    ("post", "/quality-gate/evaluate", "400"),
    ("post", "/quality-gate/evaluate", "503"),
    ("get", "/quality-gate/runs", "503"),
    ("get", "/quality-gate/runs/{run_id}", "404"),
    ("get", "/quality-gate/runs/{run_id}", "503"),
]


def _openapi():
    return app.openapi()


def _success_schema(spec, method, path):
    return spec["paths"][path][method]["responses"]["200"]["content"]["application/json"]["schema"]


def _legacy_body(raw) -> bytes:
    """The bytes FastAPI sent for ``raw`` while the route had no response_model."""
    return JSONResponse(jsonable_encoder(raw)).body


@pytest.fixture
def raw_bodies(monkeypatch):
    """Record the value each handler returned, before FastAPI serialises it."""
    seen: List[Any] = []
    original = fastapi.routing.serialize_response

    async def recording_serialize_response(**kwargs):
        seen.append(kwargs.get("response_content"))
        return await original(**kwargs)

    monkeypatch.setattr(fastapi.routing, "serialize_response", recording_serialize_response)
    return seen


def _assert_bytes_unchanged(response, raw_bodies, status=200):
    assert response.status_code == status, response.text
    assert raw_bodies, "the handler's return value was not recorded"
    assert response.content == _legacy_body(raw_bodies[-1])
    return response.json()


@pytest.fixture
def qa_staff(client):
    with authenticated(client, "qa@qahub.io"):
        yield client


# ---------------------------------------------------------------------------
# OpenAPI: every route references its model; documented errors use ErrorDetail
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("method,path,component", TYPED_ROUTES)
def test_typed_route_success_response_references_its_model(method, path, component):
    schema = _success_schema(_openapi(), method, path)
    assert schema.get("$ref") == f"#/components/schemas/{component}", schema


@pytest.mark.parametrize("route,shape", sorted(CONTAINER_ROUTES.items()))
def test_container_routes_reference_their_model(route, shape):
    method, path = route
    key, component = shape
    assert _success_schema(_openapi(), method, path)[key] == {"$ref": f"#/components/schemas/{component}"}


def test_every_route_of_these_routers_is_typed():
    spec = _openapi()
    expected = {(m, p) for m, p, _ in TYPED_ROUTES} | set(CONTAINER_ROUTES)
    seen = {
        (method, path)
        for path, item in spec["paths"].items()
        if path.startswith(ROUTER_PREFIXES) and not path.startswith(OTHER_ROUTERS)
        for method in item
    }
    assert seen == expected, sorted(seen ^ expected)


@pytest.mark.parametrize("method,path,status", DOCUMENTED_ERRORS)
def test_documented_errors_use_error_detail(method, path, status):
    response = _openapi()["paths"][path][method]["responses"][status]
    assert response["content"]["application/json"]["schema"] == {"$ref": "#/components/schemas/ErrorDetail"}


@pytest.mark.parametrize(
    "path",
    [
        "/qa/requirements/REQ-NO-SUCH",
        "/qa/requirements/REQ-NO-SUCH/test-plan",
        "/qa/production/incidents/INC-NO-SUCH",
        "/qa/capabilities/CAP-NO-SUCH-CAPABILITY",
        "/qa/tests/no_such_test_anywhere_xyz",
        "/qa/runs/RUN-NO-SUCH",
        "/qa/tests?run_id=RUN-NO-SUCH",
        "/qa/runs/RUN-NO-SUCH/tests",
        "/quality-gate/runs/QG-RUN-NO-SUCH",
    ],
)
def test_not_found_bodies_match_error_detail(client, path):
    with authenticated(client, "qa@qahub.io"):
        response = client.get(path)
    assert response.status_code == 404
    assert set(response.json()) == {"detail"}
    ErrorDetail.model_validate(response.json())


# ---------------------------------------------------------------------------
# /qa: same bytes as the untyped routes
# ---------------------------------------------------------------------------


def test_qa_pipeline_reads_bytes_unchanged(qa_staff, raw_bodies):
    client = qa_staff
    default_view = _assert_bytes_unchanged(client.get("/qa/layers"), raw_bodies)
    assert "total_capabilities" not in default_view
    catalog_view = _assert_bytes_unchanged(client.get("/qa/layers", params={"include_all": True}), raw_bodies)
    assert list(catalog_view) == ["total_layers", "total_tests", "total_capabilities", "layers"]

    for body in ({"preset": "FULL_PLATFORM"}, {"changed_files": ["backend/app/routers/payments.py"]}):
        _assert_bytes_unchanged(client.post("/qa/regression/impact", json=body), raw_bodies)
    _assert_bytes_unchanged(client.post("/qa/test-runner/execute", json={"layer": "contract"}), raw_bodies)
    _assert_bytes_unchanged(client.post("/qa/reporting/release-report", json={"total_tests": 10}), raw_bodies)
    # VERIFIED, AMBIGUOUS_MATCH (healed_selector null) and HEALING_FAILED verdicts.
    for snippet, verdict in (
        ('<button data-testid="buy-now">Buy</button>', "VERIFIED"),
        ('<button data-testid="buy-now">Buy</button><button data-testid="buy-now">Buy</button>', "AMBIGUOUS_MATCH"),
        ("<div></div>", "HEALING_FAILED"),
    ):
        healed = _assert_bytes_unchanged(
            client.post("/qa/self-heal/selector", json={"broken_selector": "#buy", "dom_snippet": snippet}),
            raw_bodies,
        )
        assert healed["recommendation"]["status"] == verdict
    load = _assert_bytes_unchanged(
        client.post("/qa/performance/stress-test", json={"endpoint": "/health", "total_requests": 5, "concurrency": 1}),
        raw_bodies,
    )
    assert load["status_codes"] == {"200": 5}


def test_qa_requirement_lifecycle_bytes_unchanged(qa_staff, raw_bodies):
    client = qa_staff
    requirement_id = f"REQ-TYPED-{secrets.token_hex(4).upper()}"
    analysis = _assert_bytes_unchanged(
        client.post(
            "/qa/requirements/analyze",
            json={"requirement": "Passengers can add a checked bag after booking", "requirement_id": requirement_id},
        ),
        raw_bodies,
    )
    assert analysis["impacted_components"] is None
    _assert_bytes_unchanged(client.get(f"/qa/requirements/{requirement_id}"), raw_bodies)
    _assert_bytes_unchanged(
        client.post(
            f"/qa/requirements/{requirement_id}/engineering-plan",
            json={"requirement_id": requirement_id, "implementation_scope": ["database", "security"]},
        ),
        raw_bodies,
    )
    trace = _assert_bytes_unchanged(client.get(f"/qa/requirements/{requirement_id}"), raw_bodies)
    assert trace["engineering_plan"]["status"] == "PLAN_READY_FOR_CONTROLLED_IMPLEMENTATION"
    _assert_bytes_unchanged(client.get(f"/qa/requirements/{requirement_id}/test-plan"), raw_bodies)


def test_qa_production_incident_bytes_unchanged(qa_staff, raw_bodies):
    client = qa_staff
    quiet = _assert_bytes_unchanged(
        client.post("/qa/production/observations", json={"signal": "checkout", "status": "ok", "summary": "All green"}),
        raw_bodies,
    )
    assert quiet["incident_id"] is None
    recorded = _assert_bytes_unchanged(
        client.post(
            "/qa/production/observations",
            json={
                "signal": "checkout",
                "status": "ERROR",
                "summary": "Checkout answered 500",
                "details": {"status_code": 500},
            },
        ),
        raw_bodies,
    )
    incident_id = recorded["incident_id"]
    assert incident_id
    _assert_bytes_unchanged(client.get("/qa/production/incidents", params={"limit": 5}), raw_bodies)
    _assert_bytes_unchanged(client.get(f"/qa/production/incidents/{incident_id}"), raw_bodies)
    _assert_bytes_unchanged(
        client.post(f"/qa/production/incidents/{incident_id}/resolve", json={"corrective_action": "Rolled back."}),
        raw_bodies,
    )
    resolved = _assert_bytes_unchanged(client.get(f"/qa/production/incidents/{incident_id}"), raw_bodies)
    assert resolved["resolved_at"]


def test_qa_runtime_and_domain_bytes_unchanged(qa_staff, raw_bodies):
    client = qa_staff
    _assert_bytes_unchanged(client.get("/qa/runtime/metrics"), raw_bodies)
    _assert_bytes_unchanged(client.get("/qa/ai/providers/status"), raw_bodies)
    _assert_bytes_unchanged(client.get("/qa/release/serving-revision"), raw_bodies)
    status = _assert_bytes_unchanged(client.get("/qa/domain"), raw_bodies)
    assert status["runtime_override_active"] is False


def test_qa_catalog_bytes_and_key_order_unchanged(client, raw_bodies):
    # Every catalog record (typed QaCapabilityRecord) keeps its keys and order.
    first = _assert_bytes_unchanged(client.get("/qa/catalog", params={"limit": 200}), raw_bodies)
    for number in range(2, first["total_pages"] + 1):
        _assert_bytes_unchanged(client.get("/qa/catalog", params={"limit": 200, "page": number}), raw_bodies)
    page = _assert_bytes_unchanged(client.get("/qa/capabilities", params={"limit": 3, "domain": "airline"}), raw_bodies)
    summary = _assert_bytes_unchanged(client.get("/qa/catalog/summary"), raw_bodies)
    # The catalog's own summary keys come first, in the file's order.
    assert list(summary) == list(raw_bodies[-1])
    assert list(summary)[-1] == "active_domain"

    capability_id = page["capabilities"][0]["id"]
    detail = _assert_bytes_unchanged(client.get(f"/qa/capabilities/{capability_id}"), raw_bodies)
    assert list(detail) == list(raw_bodies[-1])
    assert list(detail)[-5:] == ["capability_id", "name", "status", "capability", "latest_execution"]


def test_qa_evidence_explorer_bytes_unchanged(client, raw_bodies):
    latest = _assert_bytes_unchanged(client.get("/qa/evidence/latest", params={"limit": 3}), raw_bodies)
    assert "message" not in latest

    tests = _assert_bytes_unchanged(client.get("/qa/tests", params={"limit": 3}), raw_bodies)
    assert tests["items"], "no evidence records to compare"
    _assert_bytes_unchanged(client.get(f"/qa/tests/{tests['items'][0]['test_id']}"), raw_bodies)
    # One test per layer: each layer gets its own typed assertion records.
    by_layer = {}
    for item in _assert_bytes_unchanged(client.get("/qa/tests", params={"limit": 200}), raw_bodies)["items"]:
        by_layer.setdefault(item["layer"], item["test_id"])
    for test_id in by_layer.values():
        evidence = _assert_bytes_unchanged(client.get(f"/qa/tests/{test_id}"), raw_bodies)
        # An empty list means the run stored no per-check details for this test.
        assert isinstance(evidence["assertions"], list)

    runs = _assert_bytes_unchanged(client.get("/qa/runs"), raw_bodies)
    assert runs["runs"], "no evidence runs to compare"
    run_id = runs["runs"][0]["run_id"]
    _assert_bytes_unchanged(client.get(f"/qa/runs/{run_id}"), raw_bodies)
    _assert_bytes_unchanged(client.get(f"/qa/runs/{run_id}/tests", params={"limit": 3}), raw_bodies)


def test_qa_evidence_placeholder_bytes_unchanged(client, raw_bodies, monkeypatch, tmp_path):
    monkeypatch.setattr(qa_common, "_REPO_ROOT", tmp_path)
    body = _assert_bytes_unchanged(client.get("/qa/evidence/latest"), raw_bodies)
    assert list(body) == ["run_id", "total_tests", "passed_tests", "failed_tests", "pass_rate", "records", "message"]


class _FakeOrchestrator:
    def run_autonomous_loop(self, **kwargs):
        return AutonomousRunReport(
            run_id="RUN-TYPED-FAKE",
            timestamp="2026-12-15T00:00:00Z",
            overall_status="CONDITIONAL",
            total_duration_sec=2,
            phases=[
                LoopPhaseResult("DISCOVERY", "PASSED", 12, {"capabilities": 3}),
                LoopPhaseResult("EXECUTION", "FAILED", 20.5, {"failed": 1, "rate": 0.5}),
            ],
            total_capabilities=3,
            executed_tests=4,
            passed_tests=3,
            failed_tests=1,
            security_status="PASSED",
            quality_gate_status="FAILED",
            defects_found=1,
            defects_fixed=0,
            remaining_defects=1,
        )


def test_qa_orchestrator_run_bytes_unchanged(qa_staff, raw_bodies, monkeypatch):
    monkeypatch.setattr(orchestrator, "MasterAgentOrchestrator", _FakeOrchestrator)
    response = qa_staff.post("/qa/orchestrator/run", json={})
    body = _assert_bytes_unchanged(response, raw_bodies)
    # Integers stay integers: a float field would have sent 2.0 and 12.0.
    assert b'"total_duration_sec":2,' in response.content
    assert body["phases"][0]["duration_ms"] == 12


# ---------------------------------------------------------------------------
# /ai: same bytes as the untyped routes
# ---------------------------------------------------------------------------


@pytest.fixture
def isolated_rag(monkeypatch):
    """A fresh RAG index for this test, so ingested documents do not leak into other tests."""
    pipeline = RAGPipeline()
    pipeline.bootstrap_registered_domains(ai_router.domain_registry)
    monkeypatch.setattr(ai_router, "_rag_pipeline", pipeline)
    return pipeline


def test_ai_rag_bytes_unchanged(qa_staff, raw_bodies, isolated_rag):
    client = qa_staff
    _assert_bytes_unchanged(client.get("/ai/providers"), raw_bodies)
    _assert_bytes_unchanged(
        client.post(
            "/ai/evaluate/groundedness", json={"answer": "Bags cost 30 EUR.", "context": "Checked bags cost 30 EUR."}
        ),
        raw_bodies,
    )
    _assert_bytes_unchanged(
        client.post(
            "/ai/rag/knowledge",
            json={
                "document_id": "DOC-TYPED-CONTRACT",
                "text": "Typed contract probe: zephyr luggage allowance is twenty three kilograms per passenger.",
                "domain": "airline",
                "metadata": {"source": 7},
            },
        ),
        raw_bodies,
    )
    _assert_bytes_unchanged(client.get("/ai/rag/knowledge"), raw_bodies)
    answered = _assert_bytes_unchanged(
        client.post(
            "/ai/rag/query",
            json={"question": "What is the zephyr luggage allowance per passenger?", "domain": "airline"},
        ),
        raw_bodies,
    )
    # A client-supplied source keeps its JSON type.
    assert 7 in [citation["source"] for citation in answered["citations"]]
    refused = _assert_bytes_unchanged(
        client.post("/ai/rag/query", json={"question": "qqqq xxxx zzzz", "domain": "all", "min_score": 1.0}),
        raw_bodies,
    )
    assert refused["refusal"] is True


def test_ai_agents_bytes_unchanged(qa_staff, raw_bodies):
    client = qa_staff
    _assert_bytes_unchanged(client.post("/ai/rca", json={"error_message": "Gateway timeout on /payments"}), raw_bodies)
    _assert_bytes_unchanged(client.post("/ai/rca", json={}), raw_bodies)
    _assert_bytes_unchanged(
        client.post("/ai/rca/remediate", json={"defect_id": "DEF-001", "run_regression": False}), raw_bodies
    )
    _assert_bytes_unchanged(
        client.post("/ai/security/audit", json={"endpoint": "/bookings", "payload": {"name": "' OR 1=1 --"}}),
        raw_bodies,
    )
    _assert_bytes_unchanged(client.post("/ai/security/scan-suite", json={"mode": "gate"}), raw_bodies)
    custom = _assert_bytes_unchanged(
        client.post(
            "/ai/security/scan-suite", json={"mode": "attack", "suite": [{"name": 42, "payload": {"q": "<script>"}}]}
        ),
        raw_bodies,
    )
    # A client-supplied probe name keeps its JSON type.
    assert custom["details"][0]["probe_name"] == 42


# ---------------------------------------------------------------------------
# /quality-gate: models moved to app.schemas.quality_gate, bytes unchanged
# ---------------------------------------------------------------------------


def test_quality_gate_bytes_unchanged(client, raw_bodies):
    _assert_bytes_unchanged(client.get("/quality-gate/policies"), raw_bodies)
    with authenticated(client, "qa@qahub.io"):
        evaluated = _assert_bytes_unchanged(
            client.post("/quality-gate/evaluate", json={"total_tests": 10, "passed_tests": 10}), raw_bodies
        )
    _assert_bytes_unchanged(client.get("/quality-gate/runs", params={"limit": 3}), raw_bodies)
    _assert_bytes_unchanged(client.get(f"/quality-gate/runs/{evaluated['run_id']}"), raw_bodies)
    with authenticated(client, "release@qahub.io"):
        _assert_bytes_unchanged(
            client.post("/quality-gate/override", json={"override_reason": "Emergency hotfix approval"}), raw_bodies
        )


def test_quality_gate_models_keep_their_import_paths():
    from app.routers import quality_gate
    from app.schemas import quality_gate as schemas

    for name in ("QualityPolicySchema", "QualityGateResponse", "QualityGateOverrideResponse"):
        assert getattr(quality_gate, name) is getattr(schemas, name)


# ---------------------------------------------------------------------------
# Result fields: null means "not recorded" or "not measured"
# ---------------------------------------------------------------------------

NULLABLE_RESULT_FIELDS = [
    ("QaTestEvidence", "response_status"),
    ("QaTestEvidence", "response_validation"),
    ("AiRagQueryResponse", "truthful_refusal_score"),
]


@pytest.mark.parametrize("component,field", NULLABLE_RESULT_FIELDS)
def test_result_field_may_be_null_but_is_always_present(component, field):
    schema = _openapi()["components"]["schemas"][component]
    assert {"type": "null"} in schema["properties"][field]["anyOf"]
    assert "Null when not" in schema["properties"][field]["description"]
    assert field in schema["required"]


def test_duration_recorded_is_always_in_the_test_detail():
    schema = _openapi()["components"]["schemas"]["QaTestEvidence"]
    assert schema["properties"]["duration_recorded"]["type"] == "boolean"
    assert "duration_recorded" in schema["required"]


def test_answer_truncated_is_an_added_optional_field(qa_staff, isolated_rag):
    schema = _openapi()["components"]["schemas"]["AiRagQueryResponse"]
    assert schema["properties"]["answer_truncated"]["anyOf"] == [{"type": "boolean"}, {"type": "null"}]
    assert "answer_truncated" not in schema["required"], "an added field must not be required of older answers"
    response = qa_staff.post("/ai/rag/query", json={"question": "What is the baggage allowance?", "domain": "airline"})
    assert response.json()["answer_truncated"] is None, "the rule-based provider reports no output limit"


@pytest.mark.parametrize("path", ["/airports", "/airlines"])
def test_reference_lists_document_a_database_outage(path):
    response = _openapi()["paths"][path]["get"]["responses"]["503"]
    assert response["content"]["application/json"]["schema"] == {"$ref": "#/components/schemas/ErrorEnvelope"}


def test_evidence_with_nothing_recorded_is_a_valid_answer(client):
    listed = client.get("/qa/tests", params={"limit": 1}).json()["items"][0]
    stored = client.get(f"/qa/tests/{listed['test_id']}").json()
    not_recorded = {
        "execution_id": "",
        "duration_recorded": False,
        "http_method": None,
        "endpoint": None,
        "response_status": None,
        "response_validation": None,
        "assertions": [],
        "evidence_artifact": "",
        "sensitive_data_masked": False,
    }
    answer = QaTestEvidence.model_validate({**stored, **not_recorded}).model_dump()
    assert {key: answer[key] for key in not_recorded} == not_recorded


def test_rag_answer_without_an_expected_outcome_is_a_valid_answer(qa_staff, isolated_rag):
    response = qa_staff.post("/ai/rag/query", json={"question": "What is the baggage allowance?", "domain": "airline"})
    assert response.status_code == 200, response.text
    answer = AiRagQueryResponse.model_validate({**response.json(), "truthful_refusal_score": None})
    assert answer.model_dump()["truthful_refusal_score"] is None


def test_payload_checker_model_is_not_described_as_dast():
    description = _openapi()["components"]["schemas"]["AiSecurityScanReport"]["description"]
    assert "DAST" not in description
    assert "No HTTP request is sent" in description


# ---------------------------------------------------------------------------
# Helpers of the typed models
# ---------------------------------------------------------------------------


def test_number_keeps_integers_and_floats():
    adapter = TypeAdapter(Number)
    assert adapter.dump_json(adapter.validate_python(5)) == b"5"
    assert adapter.dump_json(adapter.validate_python(5.0)) == b"5.0"


def test_input_ordered_model_keeps_order_and_extra_keys():
    raw: Dict[str, Any] = {"by_layer": {"API": 1}, "zeta": [1], "total_capabilities": 3, "active_domain": "airline"}
    adapter = TypeAdapter(QaCatalogSummary)
    assert adapter.dump_json(adapter.validate_python(raw), exclude_unset=True) == _legacy_body(raw)

    class Plain(InputOrderedModel):
        a: int

    assert Plain(a=1).model_dump() == {"a": 1}
    assert Plain.model_validate({"b": 2, "a": 1}).model_dump() == {"b": 2, "a": 1}
