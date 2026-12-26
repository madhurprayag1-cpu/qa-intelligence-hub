import json
import logging
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from app.core.auth import require_roles
from app.core.errors import unprocessable
from app.core.rate_limit import enforce_ai_budget
from app.schemas.ai import (
    AiKnowledgeIngested,
    AiKnowledgeStats,
    AiMetricResult,
    AiProvidersResponse,
    AiRagQueryResponse,
    AiRcaResponse,
    AiRemediationResponse,
    AiSecurityAuditResponse,
    AiSecurityScanReport,
)
from app.schemas.common import ErrorDetail
from pydantic import BaseModel, Field, field_validator

# Ensure ai-engine and qa-engine directories are resolvable
_REPO_ROOT = Path(__file__).resolve().parent.parent.parent.parent
for _d in ["ai-engine", "qa-engine"]:
    _p = str(_REPO_ROOT / _d)
    if _p not in sys.path:
        sys.path.insert(0, _p)

from app.core.ai_provider import ProviderUnavailableError, get_ai_provider
from agents import DefectRCAAgent, SecurityTestingAgent
from domain_registry import domain_registry, UnsupportedDomainError
from evaluation import (
    answer_relevance,
    citation_accuracy,
    context_relevance,
    groundedness,
)
from rag import RAGPipeline

# Ensure domain packs are registered
import domains.airline.domain_pack  # noqa: F401  (imported to register the pack)
import domains.healthcare.domain_pack  # noqa: F401  (imported to register the pack)
import domains.fintech.domain_pack  # noqa: F401  (imported to register the pack)

logger = logging.getLogger("qahub.ai")

# A live AI provider that could not answer (core/ai_provider.py already applied its
# timeouts, bounded retries and total deadline). Transient causes (timeout, transport
# error, 429, 5xx) answer 503 with Retry-After; anything a retry will not fix (bad
# key, other 4xx, malformed answer, answer cut to nothing) answers 502. The body never carries the key, the
# URL, the prompt or the upstream body.
AI_PROVIDER_RETRY_AFTER_SECONDS = 5
AI_PROVIDER_BUSY_DETAIL = "The AI provider is temporarily unavailable. Retry later."
AI_PROVIDER_FAILED_DETAIL = "The AI provider could not answer this request."


# The root cause route applies fixed rules and calls no provider, whatever AI_PROVIDER says.
RULE_BASED_PROVIDER = "rule-based (no model)"


def _provider_unavailable(exc: ProviderUnavailableError) -> HTTPException:
    # Only the error's own fields are logged: provider, reason code, status, attempts.
    logger.warning(
        "AI provider unavailable",
        extra={
            "provider": exc.provider,
            "reason": exc.reason,
            "upstream_status": exc.status_code,
            "attempts": exc.attempts,
        },
    )
    if exc.retryable:
        return HTTPException(
            status_code=503,
            detail=AI_PROVIDER_BUSY_DETAIL,
            headers={"Retry-After": str(AI_PROVIDER_RETRY_AFTER_SECONDS)},
        )
    return HTTPException(status_code=502, detail=AI_PROVIDER_FAILED_DETAIL)


# Documented error answers of POST /ai/rag/query (all {"detail": "..."}).
_RAG_QUERY_ERRORS: dict[int | str, dict[str, Any]] = {
    400: {"model": ErrorDetail, "description": "Unknown domain."},
    502: {"model": ErrorDetail, "description": AI_PROVIDER_FAILED_DETAIL},
    503: {"model": ErrorDetail, "description": AI_PROVIDER_BUSY_DETAIL + " Sent with Retry-After."},
}

# All /ai/* routes share one per-client budget (GET and POST): the production-safety
# middleware only throttles POSTs, per path, so a client could otherwise spread calls
# over several AI paths or poll the GET routes without limit. The budget (20/min per
# client IP by default, RATE_LIMIT_AI_PER_MINUTE) is counted in the shared Postgres
# store of app/core/rate_limit.py, so it holds across serverless instances; if that
# store is unavailable it falls back to the in-process store with the same limit.
# Throttles every /ai/* request per client in Preview and Production.
enforce_ai_rate_limit = enforce_ai_budget


router = APIRouter(prefix="/ai", tags=["ai-engine"], dependencies=[Depends(enforce_ai_rate_limit)])

# Roadmap P1-6: routes that change the shared RAG index or run remediation /
# security scans need QA staff (admin always passes), so a deploy without the
# production edge middleware is not open.
QA_STAFF = Depends(require_roles(["qa_engineer"]))

# OWASP LLM06:2026 (LLM10:2025, unbounded consumption): cap every free-text input that reaches the
# chunker, embedder or model. Values are sized well above real use.
MAX_QUESTION_CHARS = 2_000
MAX_DOCUMENT_CHARS = 100_000
MAX_LOG_CHARS = 20_000
MAX_ID_CHARS = 200
# Free-form JSON inputs (metadata, agent context, audit payloads, scan-suite probes)
# are capped by their serialised size and item count.
MAX_JSON_CHARS = 20_000
MAX_JSON_KEYS = 50
MAX_SUITE_PROBES = 50


def _cap_json_size(value: Any, field_name: str) -> Any:
    if value is None:
        return value
    try:
        size = len(json.dumps(value, default=str))
    except (TypeError, ValueError):
        raise ValueError(f"{field_name} must be JSON serialisable") from None
    if size > MAX_JSON_CHARS:
        raise ValueError(f"{field_name} must be at most {MAX_JSON_CHARS} characters when serialised")
    return value


# In-memory shared RAG pipeline bootstrapped dynamically from registered domain packs
_rag_pipeline = RAGPipeline()
_rag_pipeline.bootstrap_registered_domains(domain_registry)


class GroundednessRequest(BaseModel):
    answer: str = Field(min_length=1, max_length=MAX_LOG_CHARS)
    context: str = Field(min_length=1, max_length=MAX_DOCUMENT_CHARS)


class RAGQueryRequest(BaseModel):
    question: str | None = Field(default=None, max_length=MAX_QUESTION_CHARS)
    query: str | None = Field(default=None, max_length=MAX_QUESTION_CHARS)
    k: int = Field(default=3, ge=1, le=10)
    domain: Optional[str] = Field(
        default=None,
        max_length=MAX_ID_CHARS,
        description=(
            "Domain for this request only ('all' searches every domain). "
            "Omitted: the instance's active domain, as before."
        ),
    )
    min_score: float = Field(default=0.0, ge=0.0, le=1.0)

    @property
    def effective_question(self) -> str:
        q = self.question or self.query
        if not q or len(q.strip()) < 3:
            raise unprocessable(
                "Either 'question' or 'query' must be provided with at least 3 characters",
                loc=("body", "question"),
            )
        return q.strip()


class IngestKnowledgeRequest(BaseModel):
    document_id: str = Field(min_length=2, max_length=MAX_ID_CHARS, description="Unique synthetic document ID")
    text: str = Field(min_length=5, max_length=MAX_DOCUMENT_CHARS, description="Synthetic document knowledge body")
    domain: Optional[str] = Field(
        default=None, max_length=MAX_ID_CHARS, description="Target domain, defaults to active domain"
    )
    metadata: Optional[Dict[str, Any]] = Field(
        default=None, max_length=MAX_JSON_KEYS, description="Optional document metadata"
    )

    @field_validator("metadata")
    @classmethod
    def _metadata_size(cls, value):
        return _cap_json_size(value, "metadata")


class RCARequest(BaseModel):
    error_message: str | None = Field(default=None, max_length=MAX_LOG_CHARS)
    logs: str | None = Field(default=None, max_length=MAX_LOG_CHARS)
    component: str | None = Field(default=None, max_length=MAX_ID_CHARS)
    status_code: int | None = None
    endpoint: str | None = Field(default=None, max_length=MAX_ID_CHARS)
    failure_code: str | None = Field(default=None, max_length=MAX_ID_CHARS)

    @property
    def effective_message(self) -> str:
        msg = self.error_message or self.logs
        if not msg:
            return "Unknown error trace"
        return msg


@router.get("/providers", response_model=AiProvidersResponse)
async def list_providers():
    p = get_ai_provider()
    m_name = getattr(p, "model_name", "MockAIProvider")
    return {
        "provider": m_name,
        "default_model": m_name,
        "mock_active": getattr(p, "is_mock", True),
        "active_provider": m_name,
        "supported_providers": ["mock", "gemini", "claude", "openai"],
    }


@router.post("/evaluate/groundedness", response_model=AiMetricResult)
async def check_groundedness(payload: GroundednessRequest):
    result = groundedness(payload.answer, payload.context)
    return {
        "metric": result.metric,
        "score": result.score,
        "passed": result.passed,
        "reason": result.reason,
    }


@router.post(
    "/rag/knowledge",
    response_model=AiKnowledgeIngested,
    responses={400: {"model": ErrorDetail}},
    dependencies=[QA_STAFF],
)
async def ingest_synthetic_knowledge(payload: IngestKnowledgeRequest):
    """
    Ingest synthetic QA knowledge dynamically into the RAG pipeline.
    Adheres to AGENTS.md Section 10: Ingestion Plane decoupled from Query Plane.
    """
    try:
        if payload.domain:
            effective_domain = domain_registry.validate_domain(payload.domain)
        else:
            effective_domain = domain_registry.get_active_domain_id()
    except UnsupportedDomainError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    chunks = _rag_pipeline.ingest_document(
        document_id=payload.document_id,
        text=payload.text,
        metadata=payload.metadata,
        domain=effective_domain,
    )
    return {
        "status": "INGESTED",
        "document_id": payload.document_id,
        "domain": effective_domain,
        "chunks_count": len(chunks),
        "total_indexed_chunks": _rag_pipeline.index.count(),
    }


@router.get("/rag/knowledge", response_model=AiKnowledgeStats, responses={400: {"model": ErrorDetail}})
async def list_rag_knowledge(
    domain: Optional[str] = Query(
        default=None,
        max_length=MAX_ID_CHARS,
        description=(
            "Domain for this request only: active_domain then names it (400 if unknown). "
            "Omitted: the instance's active domain, as before."
        ),
    ),
):
    """Returns metadata and statistics on indexed knowledge sources and registered domains."""
    try:
        effective_domain = domain_registry.validate_domain(domain) if domain else domain_registry.get_active_domain_id()
    except UnsupportedDomainError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {
        "total_chunks": _rag_pipeline.index.count(),
        "active_domain": effective_domain,
        "registered_domains": domain_registry.list_domain_ids(),
    }


@router.post("/rag/query", response_model=AiRagQueryResponse, responses=_RAG_QUERY_ERRORS)
async def execute_rag_query(payload: RAGQueryRequest):
    try:
        q = payload.effective_question
        if payload.domain and payload.domain.lower() == "all":
            effective_domain = None
        elif payload.domain:
            effective_domain = domain_registry.validate_domain(payload.domain)
        else:
            effective_domain = domain_registry.get_active_domain_id()

        query_result = await _rag_pipeline.query(q, k=payload.k, domain=effective_domain, min_score=payload.min_score)
        ans_relevance = answer_relevance(q, query_result.answer)
        grounded = (
            groundedness(query_result.answer, query_result.context_text)
            if query_result.context_text
            else groundedness("refusal", "refusal")
        )
        ctx_relevance = (
            context_relevance(q, query_result.context_text)
            if query_result.context_text
            else context_relevance("refusal", "refusal")
        )

        structured_citations = [
            {
                "chunk_id": chunk.chunk_id,
                "source": chunk.metadata.get("source", chunk.document_id),
                "score": score,
                "document_id": chunk.document_id,
            }
            for chunk, score in zip(query_result.retrieved_chunks, query_result.similarity_scores)
        ]

        citation_eval = citation_accuracy(structured_citations, query_result.retrieved_chunks)

        return {
            "question": query_result.question,
            "answer": query_result.answer,
            "domain": query_result.domain,
            "citations": structured_citations,
            "evidence": query_result.evidence,
            "context_text": query_result.context_text,
            "similarity_scores": query_result.similarity_scores,
            "groundedness_score": grounded.score if not query_result.refusal else 1.0,
            "context_relevance_score": ctx_relevance.score if not query_result.refusal else 1.0,
            "citation_accuracy_score": citation_eval.score,
            # Not measured: a live question has no expected outcome. "refusal" says what happened.
            "truthful_refusal_score": None,
            "confidence": query_result.confidence,
            "model": query_result.model,
            "provider": query_result.provider,
            "latency_ms": query_result.latency_ms,
            "refusal": query_result.refusal,
            "guardrails": {
                "question_flags": query_result.question_flags,
                "blocked_chunk_ids": query_result.blocked_chunk_ids,
            },
            "evaluation": {
                "answer_relevance": ans_relevance.score if not query_result.refusal else 1.0,
                "groundedness": grounded.score if not query_result.refusal else 1.0,
                "grounded": grounded.passed if not query_result.refusal else True,
                "context_relevance": ctx_relevance.score if not query_result.refusal else 1.0,
                "citation_accuracy": citation_eval.score,
                "truthful_refusal": 1.0,  # deprecated constant, not a measurement
            },
            "answer_truncated": query_result.answer_truncated,
        }
    except UnsupportedDomainError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except HTTPException:
        raise
    except ProviderUnavailableError as exc:
        raise _provider_unavailable(exc) from None
    except Exception:
        # OWASP LLM02:2026 (LLM02:2025): log the cause server-side, never echo internals to callers.
        logger.exception("RAG query failed")
        raise HTTPException(status_code=500, detail="RAG query failed. See server logs.")


@router.post("/rca", response_model=AiRcaResponse)
async def diagnose_failure(payload: RCARequest):
    rca_agent = DefectRCAAgent()
    effective_component = payload.endpoint or payload.component or "payments"
    context = {
        "error_msg": payload.effective_message,
        "status_code": payload.status_code,
        "endpoint": effective_component,
        "failure_code": payload.failure_code,
    }
    run = await rca_agent.execute(
        task=f"Diagnose failure on {effective_component}",
        context=context,
    )

    last_event = next(
        (e for e in reversed(run.events) if e.event_type == "RCA_DIAGNOSED"),
        None,
    )
    meta = last_event.metadata if last_event and last_event.metadata else {}
    diagnosis = meta.get(
        "diagnosis", "GATEWAY_TIMEOUT" if "timeout" in payload.effective_message.lower() else "SYSTEM_ANOMALY"
    )
    severity = meta.get("severity", "HIGH" if "timeout" in payload.effective_message.lower() else "MEDIUM")

    return {
        "run_id": run.run_id,
        "agent_id": run.agent_id,
        "status": run.status,
        "summary": diagnosis,
        "root_cause": f"Detected {diagnosis} in execution flow for {effective_component}.",
        "severity": severity,
        "affected_component": effective_component,
        "recommended_fix": (
            "Verify upstream gateway connectivity, timeout thresholds, and idempotent retry policies."
            if "timeout" in diagnosis.lower() or "timeout" in payload.effective_message.lower()
            else "Inspect entity lock state, database constraints, and service payload."
        ),
        "output": run.output,
        "provider": RULE_BASED_PROVIDER,
        "events": [{"type": e.event_type, "description": e.description, "time": e.timestamp} for e in run.events],
    }


class RemediateDefectRequest(BaseModel):
    defect_id: str = Field(default="DEF-001", max_length=MAX_ID_CHARS)
    run_regression: bool = True
    policy_name: str = Field(default="PRODUCTION_STRICT", max_length=MAX_ID_CHARS)
    context: Optional[Dict[str, Any]] = Field(default=None, max_length=MAX_JSON_KEYS)

    @field_validator("context")
    @classmethod
    def _context_size(cls, value):
        return _cap_json_size(value, "context")


# Plain def: remediation runs regression pytest subprocesses for seconds, which
# on the event loop stalled every other request (found by the API fuzz gate).
# On serverless (Vercel) it never starts pytest: execute_remediation_workflow
# answers the same typed body with status PLAN_ONLY and nothing executed
# (roadmap P2-12; see qa-engine/remediation.py is_serverless_runtime).
# POST /ai/rca above never starts tests; this staff route asks for them, one run
# at a time, and they use their own temporary database, not the API's.
@router.post("/rca/remediate", response_model=AiRemediationResponse, dependencies=[QA_STAFF])
def remediate_defect_endpoint(payload: RemediateDefectRequest):
    rca_agent = DefectRCAAgent()
    res = rca_agent.remediate(
        defect_id=payload.defect_id,
        context=payload.context,
        run_regression=payload.run_regression,
        policy_name=payload.policy_name,
    )
    return {
        "defect_id": res.defect_id,
        "defect_name": res.defect_name,
        "status": res.status,
        "diagnosis": res.diagnosis,
        "severity": res.severity,
        "defect_resolved": res.defect_resolved,
        "regression_passed": res.regression_passed,
        "quality_gate_passed": res.quality_gate_passed,
        "patch": {
            "target_file": res.patch.target_file,
            "description": res.patch.description,
            "original_snippet": res.patch.original_snippet,
            "patched_snippet": res.patch.patched_snippet,
            "explanation": res.patch.explanation,
            "diff": res.patch.diff,
            "affected_endpoints": res.patch.affected_endpoints,
        },
        "regression_plan": {
            "changed_files": res.regression_plan.changed_files,
            "selected_test_files": res.regression_plan.selected_test_files,
            "selected_tags": res.regression_plan.selected_tags,
            "pytest_command": res.regression_plan.pytest_command,
        },
        "tests_executed": res.tests_executed,
        "tests_passed": res.tests_passed,
        "tests_failed": res.tests_failed,
        "resolution_details": res.resolution_details,
        "execution_time_ms": res.execution_time_ms,
        "violations": res.violations,
    }


class SecurityAuditRequest(BaseModel):
    endpoint: str = Field(default="/api", max_length=MAX_ID_CHARS)
    method: str = Field(default="POST", max_length=16)
    payload: Any = None
    role: str = Field(default="passenger", max_length=MAX_ID_CHARS)
    user_email: str | None = Field(default=None, max_length=320)
    target_email: str | None = Field(default=None, max_length=320)

    @field_validator("payload")
    @classmethod
    def _payload_size(cls, value):
        return _cap_json_size(value, "payload")


@router.post("/security/audit", response_model=AiSecurityAuditResponse, dependencies=[QA_STAFF])
async def audit_endpoint_security(payload: SecurityAuditRequest):
    """
    Check one request payload for known injection, authorization and card data patterns.
    No HTTP request is sent, so this is not DAST; the DAST scan is the separate ZAP workflow.
    """
    agent = SecurityTestingAgent()
    context = {
        "endpoint": payload.endpoint,
        "method": payload.method,
        "payload": payload.payload or {},
        "role": payload.role,
        "user_email": payload.user_email,
        "target_email": payload.target_email,
    }
    run = await agent.execute(f"Audit endpoint {payload.endpoint}", context)
    report = json.loads(run.output or "{}")
    return {
        "run_id": run.run_id,
        "agent_id": run.agent_id,
        "status": run.status,
        "report": report,
        "events": [{"type": e.event_type, "description": e.description, "time": e.timestamp} for e in run.events],
    }


class SecurityScanSuiteRequest(BaseModel):
    mode: str = Field(default="gate", max_length=16)
    suite: Optional[List[Dict[str, Any]]] = Field(default=None, max_length=MAX_SUITE_PROBES)

    @field_validator("suite")
    @classmethod
    def _suite_size(cls, value):
        return _cap_json_size(value, "suite")


@router.post("/security/scan-suite", response_model=AiSecurityScanReport, dependencies=[QA_STAFF])
async def run_security_scan_suite(req: SecurityScanSuiteRequest):
    """
    Run the payload pattern checker over a list of probe cases.
    No HTTP request is sent, so this is not DAST. Returns counts, compliance rate and findings.
    """
    agent = SecurityTestingAgent()
    if req.suite:
        report = await agent.scan_suite(req.suite)
    else:
        from security_scanner import ATTACK_VERIFICATION_SUITE, BASELINE_GATE_SUITE

        probes = ATTACK_VERIFICATION_SUITE if req.mode == "attack" else BASELINE_GATE_SUITE
        report = await agent.scan_suite(probes)

    report["scan_mode"] = req.mode
    return report
