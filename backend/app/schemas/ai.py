"""Response models for the AI engine router (``/ai``), roadmap P2-11.

They describe exactly what the routes return today; typing must not change a
byte a client receives (tests/contract/test_typed_responses_qa_ai_gate.py).
Scores and latencies are ``Number`` (``int | float``) so an integer stays an
integer. Values a client sends and the route echoes back (a scan probe's name
and endpoint, a document's ``source`` metadata) stay ``Any``: a client may
send any JSON value there today.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from app.schemas.qa import Number

AnyRecord = Dict[str, Any]


class AiProvidersResponse(BaseModel):
    """GET /ai/providers."""

    provider: str
    default_model: str
    mock_active: bool
    active_provider: str
    supported_providers: List[str]


class AiMetricResult(BaseModel):
    """POST /ai/evaluate/groundedness."""

    metric: str
    score: Number
    passed: bool
    reason: str


class AiKnowledgeIngested(BaseModel):
    """POST /ai/rag/knowledge."""

    status: str
    document_id: str
    domain: str
    chunks_count: int
    total_indexed_chunks: int


class AiKnowledgeStats(BaseModel):
    """GET /ai/rag/knowledge."""

    total_chunks: int
    active_domain: str
    registered_domains: List[str]


class AiCitation(BaseModel):
    chunk_id: str
    source: Any = Field(description="The chunk's source metadata (a client-supplied value), else its document_id.")
    score: Number
    document_id: str


class AiRagGuardrails(BaseModel):
    question_flags: List[str]
    blocked_chunk_ids: List[str]


class AiRagEvaluation(BaseModel):
    answer_relevance: Number
    groundedness: Number
    grounded: bool
    context_relevance: Number
    citation_accuracy: Number
    truthful_refusal: Number = Field(
        deprecated=True,
        description="Deprecated: not a measurement. Always 1.0 for a live question, which has no expected outcome "
        "to compare with. Use truthful_refusal_score.",
    )


class AiRagQueryResponse(BaseModel):
    """POST /ai/rag/query: the grounded answer, its citations and evaluation scores."""

    question: str
    answer: str
    domain: Optional[str]
    citations: List[AiCitation]
    evidence: List[AnyRecord]
    context_text: str
    similarity_scores: List[Number]
    groundedness_score: Number
    context_relevance_score: Number
    citation_accuracy_score: Number
    truthful_refusal_score: Optional[Number] = Field(
        description="Whether refusing or answering was the expected outcome (1.0 yes, 0.0 no). "
        "Null when not measured: a live question has no expected outcome to compare with."
    )
    confidence: str
    model: str
    provider: str
    latency_ms: Number
    refusal: bool
    guardrails: AiRagGuardrails
    evaluation: AiRagEvaluation
    answer_truncated: Optional[bool] = Field(
        default=None,
        description="True when the AI provider stopped the answer at its output limit, false when it reported "
        "a normal end. Null when not known, for example for the rule-based provider.",
    )


class AiAgentEvent(BaseModel):
    type: str
    description: str
    time: str


class AiRcaResponse(BaseModel):
    """POST /ai/rca."""

    run_id: str
    agent_id: str
    status: str
    summary: str
    root_cause: str
    severity: str
    affected_component: str
    recommended_fix: str
    output: Optional[str]
    provider: str
    events: List[AiAgentEvent]


class AiRemediationPatch(BaseModel):
    target_file: str
    description: str
    original_snippet: str
    patched_snippet: str
    explanation: str
    diff: str
    affected_endpoints: List[str]


class AiRegressionPlanSummary(BaseModel):
    changed_files: List[str]
    selected_test_files: List[str]
    selected_tags: List[str]
    pytest_command: str


class AiRemediationResponse(BaseModel):
    """POST /ai/rca/remediate: check of a stored example patch. The patch is never applied."""

    defect_id: str
    defect_name: str
    status: str = Field(
        description=(
            "VERIFIED_SUCCESS: the patch text passed its check, the selected regression tests passed on the code "
            "as it is, and the quality gate passed. The patch was not applied, so this does not prove that it works. "
            "NOT_VERIFIED: no tests ran (not asked for, or another run is in progress), or the gate lacks a "
            "measurement. PLAN_ONLY: serverless, nothing runs. "
            "REJECTED_REGRESSION_FAILURE: a test or the gate failed. REMEDIATION_FAILED: the patch text failed its "
            "check. UNKNOWN_DEFECT: no stored patch for this ID."
        )
    )
    diagnosis: str = Field(
        description=(
            "DEFECT_RESOLVED_<id> only with status VERIFIED_SUCCESS, DEFECT_NOT_VERIFIED_<id> when only the patch "
            "text passed its check, else UNRESOLVED_DEFECT."
        )
    )
    severity: str
    defect_resolved: bool = Field(
        description=(
            "True only with status VERIFIED_SUCCESS: the regression tests ran and passed on the code as it is. "
            "The patch itself is never applied or tested."
        )
    )
    regression_passed: bool
    quality_gate_passed: bool
    patch: AiRemediationPatch
    regression_plan: AiRegressionPlanSummary
    tests_executed: int
    tests_passed: int
    tests_failed: int
    resolution_details: str
    execution_time_ms: Number
    violations: List[str]


class AiSecurityAuditResponse(BaseModel):
    """POST /ai/security/audit."""

    run_id: str
    agent_id: str
    status: str
    report: AnyRecord = Field(description="The SecurityTestingAgent's audit report.")
    events: List[AiAgentEvent]


class AiSecurityProbeResult(BaseModel):
    probe_name: Any = Field(description="The probe's name as sent, else 'Scan <endpoint>'.")
    endpoint: Any = Field(description="The probe's endpoint as sent, else '/api'.")
    status: Any
    findings_count: int
    pci_dss_compliant: Any
    findings: List[AnyRecord]


class AiSecurityScanReport(BaseModel):
    """POST /ai/security/scan-suite: payload pattern check results and findings. No HTTP request is sent."""

    status: str
    total_scans: int
    passed_scans: int
    failed_scans: int
    vulnerabilities_count: int
    critical_vulnerabilities: int
    pci_dss_violations: int
    owasp_violations: int
    compliance_rate: Number
    findings: List[AnyRecord]
    details: List[AiSecurityProbeResult]
    scanned_at: str
    scan_mode: str
