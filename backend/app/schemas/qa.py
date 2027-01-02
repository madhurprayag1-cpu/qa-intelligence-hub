"""Response models for the QA platform router (``/qa``), roadmap P2-11.

Each model describes exactly what a route returns today: the same keys, in the
same order, with the same values. Typing a route must not change a single
byte a client receives (see tests/contract/test_typed_responses_qa_ai_gate.py).

Rules that keep the bytes unchanged:

* A value that may be an integer or a float (counts read from evidence files,
  scores, durations) is typed ``Number`` (``int | float``): a plain ``float``
  field would turn ``5`` into ``5.0``.
* Keys a route leaves out in some answers are optional fields, and the route
  sets ``response_model_exclude_unset=True`` so a missing key stays missing
  instead of becoming ``null``.
* Two routes merge a catalog record's own keys into their answer
  (``GET /qa/catalog/summary`` and ``GET /qa/capabilities/{capability_id}``).
  Their models keep extra keys and the order the route built
  (``InputOrderedModel``).
* Records read from evidence files or JSON columns stay ``Dict[str, Any]``:
  their keys are data, not API. Catalog records, test assertions and the
  self-healing verdict are typed because code writes them with fixed keys
  (qa-engine/catalog_manager.py, core/evidence_explorer.py, ai-engine/agents.py).

Result fields never stand in for a value nobody stored. In the evidence models
null means "not recorded". A field that cannot become null without breaking
clients says in its description which plain value means "not recorded" ("" for
text, false for a flag, an empty list for assertions).

``Page[T]`` (schemas/common.py) is not used: the paginated QA lists answer
``{total, page, limit, total_pages, <items key>}`` today and wrapping them
would break the React client.
"""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional, Tuple, Union

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, model_serializer, model_validator

# An integer or a float, kept as it came (a float field would turn 5 into 5.0).
Number = Union[int, float]

AnyRecord = Dict[str, Any]


class InputOrderedModel(BaseModel):
    """An open model that serialises its keys in the order the route built them.

    Pydantic writes declared fields first and extra keys last. Routes that
    merge a record's own keys (``{**record, "added": ...}``) need the record's
    order kept, so this model remembers the input order and restores it.
    """

    model_config = ConfigDict(extra="allow")
    _key_order: Tuple[str, ...] = PrivateAttr(default=())

    @model_validator(mode="wrap")
    @classmethod
    def _remember_key_order(cls, data: Any, handler: Any) -> Any:
        model = handler(data)
        if isinstance(data, dict):
            model._key_order = tuple(data)
        return model

    @model_serializer(mode="wrap")
    def _restore_key_order(self, handler: Any) -> Any:
        out = handler(self)
        if not self._key_order or not isinstance(out, dict):
            return out
        ordered = {key: out[key] for key in self._key_order if key in out}
        ordered.update((key, value) for key, value in out.items() if key not in ordered)
        return ordered


# ---------------------------------------------------------------------------
# Test pyramid, regression impact, simulated runner
# ---------------------------------------------------------------------------


class QaTestLayer(BaseModel):
    id: str
    name: str
    path: str
    test_count: int = Field(
        description="With include_all: catalog entries of this layer, 0 when no catalog is deployed. "
        "Without it: example results the simulated runner generates, not a count of real tests."
    )
    description: str
    layer_type: str


class QaLayersResponse(BaseModel):
    """GET /qa/layers. ``total_capabilities`` is present only with ``include_all=true`` and a deployed catalog."""

    total_layers: int
    total_tests: int = Field(description="Sum of test_count, see there. Not the test count of a CI run.")
    total_capabilities: Optional[int] = Field(default=None, description="Only in the catalog view (include_all=true).")
    layers: List[QaTestLayer]


class QaRegressionImpactResponse(BaseModel):
    """POST /qa/regression/impact: the minimal test set for the changed files."""

    changed_files: List[str]
    selected_test_files: List[str]
    selected_tags: List[str]
    pytest_command: str
    playwright_command: Optional[str]
    reasoning: List[str]
    test_count: int


class TestItemResult(BaseModel):
    __test__ = False  # not a pytest test class

    id: str
    name: str
    layer: str
    status: str
    duration_ms: float


class TestRunnerExecuteResponse(BaseModel):
    __test__ = False  # not a pytest test class

    mode: Literal["simulated"] = Field(
        default="simulated",
        description="Always 'simulated': no test is executed and every result is generated.",
    )
    persisted: bool = Field(
        default=False,
        description="Always false: simulated runs are never saved to quality-gate history.",
    )
    total_tests: int
    passed_tests: int
    failed_tests: int
    duration_ms: float
    results: List[TestItemResult]
    quality_gate: Optional[Dict[str, Any]] = None


# ---------------------------------------------------------------------------
# Agents (requirements, release report, self-healing)
# ---------------------------------------------------------------------------


class QaAgentEvent(BaseModel):
    timestamp: str
    event_type: str
    description: str


class QaAcceptanceCriterion(BaseModel):
    id: str
    description: str


class QaTestScenario(BaseModel):
    scenario_id: str
    type: str
    objective: str
    required_layers: List[str]


# Routing previews are bounded planning inputs, not authorized commands.
RoutingDomain = Literal["airline", "healthcare", "fintech", "ecommerce", "telecom"]


class QaDomainSuggestionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    requirement: str = Field(min_length=1, max_length=5000)


class QaDomainLockRequest(QaDomainSuggestionRequest):
    suggestion_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    primary_domain: RoutingDomain
    secondary_domains: List[RoutingDomain] = Field(max_length=4)
    override: bool


class QaDomainCandidate(BaseModel):
    domain_id: RoutingDomain
    score: int
    evidence: List[str]
    component_ids: List[str]
    test_ids: List[str]


class QaDomainSuggestion(BaseModel):
    policy_version: str
    requirement_digest: str
    status: Literal["suggested", "ambiguous", "unknown"]
    primary_domain: Optional[RoutingDomain]
    secondary_domains: List[RoutingDomain]
    candidates: List[QaDomainCandidate]
    digest: str


class QaRoutingDecision(BaseModel):
    """A deterministic receipt of planning intent, never an authorization."""

    policy_version: str
    requirement_digest: str
    primary_domain: RoutingDomain
    secondary_domains: List[RoutingDomain]
    decision_type: Literal["confirmed", "override"]
    suggestion_digest: str
    digest: str
    component_ids: List[str]
    test_ids: List[str]


class QaRequirementAnalysis(BaseModel):
    """POST /qa/requirements/analyze: the saved traceability record plus the agent run."""

    requirement_id: str
    requirement: str
    domain: str
    impacted_components: Optional[List[str]] = Field(description="Null when the request named none.")
    acceptance_criteria: List[QaAcceptanceCriterion]
    test_scenarios: List[QaTestScenario]
    traceability_status: str
    run_id: str
    agent_id: str
    source_sha: Optional[str]
    persisted: bool
    events: List[QaAgentEvent]


class QaRequirementTrace(BaseModel):
    """GET /qa/requirements/{requirement_id}. List items are stored JSON, returned as saved."""

    requirement_id: str
    requirement: str
    domain: str
    impacted_components: List[str]
    acceptance_criteria: List[AnyRecord]
    test_scenarios: List[AnyRecord]
    engineering_plan: Optional[AnyRecord]
    status: str
    source_sha: Optional[str]
    created_at: Optional[str]
    updated_at: Optional[str]


class QaPlanPhase(BaseModel):
    step: int
    name: str
    status: str


class QaTraceabilityChain(BaseModel):
    requirement_id: str
    acceptance_criteria_count: int
    test_scenario_count: int
    implementation_sha: Optional[str]


class QaEngineeringPlan(BaseModel):
    """POST /qa/requirements/{requirement_id}/engineering-plan."""

    requirement_id: str
    components: List[str]
    phases: List[QaPlanPhase]
    risk_flags: List[str]
    human_approval_boundaries: List[str]
    traceability_chain: QaTraceabilityChain
    status: str


class QaRequirementTestPlan(BaseModel):
    """GET /qa/requirements/{requirement_id}/test-plan."""

    requirement_id: str
    total_scenarios: int
    scenarios: List[AnyRecord]
    required_layers: List[str]
    mandatory_gate: str
    pass_rule: str


class QaReleaseReport(BaseModel):
    """POST /qa/reporting/release-report: an advisory summary, never a release approval."""

    run_id: str
    status: str
    report_markdown: Optional[str]
    events: List[QaAgentEvent]


class QaSelfHealRecommendation(BaseModel):
    """The UIHealingAgent's verdict (ai-engine/agents.py ``heal_selector``), keys in its order."""

    status: str = Field(description="VERIFIED, NEEDS_REVIEW, AMBIGUOUS_MATCH or HEALING_FAILED.")
    verified: bool
    match_count: int
    original_selector: str
    failure_message: str
    healed_selector: Optional[str] = Field(
        description="None unless exactly one element carries the name in the broken selector."
    )
    selector_type: str
    confidence_score: Number
    resilience_rating: str
    diagnosis: str
    justification: str
    code_replacement: str
    alternatives: List[str]
    candidates: List[str]


class QaSelfHealResponse(BaseModel):
    """POST /qa/self-heal/selector."""

    run_id: str
    status: str
    recommendation: QaSelfHealRecommendation = Field(description="The UIHealingAgent's verdict and candidate locators.")


# ---------------------------------------------------------------------------
# Production observations and incidents
# ---------------------------------------------------------------------------


class QaObservationRecorded(BaseModel):
    """POST /qa/production/observations."""

    observation_id: str
    incident_id: Optional[str]
    incident_created: bool
    serving_sha: Optional[str]
    status: str


class QaIncidentSummary(BaseModel):
    incident_id: str
    severity: str
    status: str
    summary: str
    root_cause: Optional[str]
    corrective_action: Optional[str]
    source_sha: Optional[str]
    created_at: Optional[str]
    resolved_at: Optional[str]


class QaIncidentList(BaseModel):
    """GET /qa/production/incidents."""

    total: int
    incidents: List[QaIncidentSummary]


class QaIncident(BaseModel):
    """GET /qa/production/incidents/{incident_id}."""

    incident_id: str
    severity: str
    status: str
    summary: str
    root_cause: Optional[str]
    corrective_action: Optional[str]
    evidence: Optional[AnyRecord]
    source_sha: Optional[str]
    created_at: Optional[str]
    resolved_at: Optional[str]


class QaIncidentResolution(BaseModel):
    """POST /qa/production/incidents/{incident_id}/resolve."""

    incident_id: str
    status: str
    resolved_at: str


# ---------------------------------------------------------------------------
# Runtime: load test, metrics, AI provider status, domain, serving revision
# ---------------------------------------------------------------------------


class QaLoadTestResult(BaseModel):
    """POST /qa/performance/stress-test. ``status_codes`` maps an HTTP status to its count."""

    total_requests: int
    successful_requests: int
    failed_requests: int
    duration_seconds: float
    requests_per_second: float
    p50_latency_ms: float
    p90_latency_ms: float
    p95_latency_ms: float
    p99_latency_ms: float
    min_latency_ms: float
    max_latency_ms: float
    avg_latency_ms: float
    status_codes: Dict[int, int]
    error_summary: Dict[str, int]


class QaRuntimeMetrics(BaseModel):
    """GET /qa/runtime/metrics: counters of this one process instance."""

    scope: str
    started_at: str
    total_requests: int
    error_requests_5xx: int
    error_rate: float
    latency_sample_size: int
    avg_latency_ms: float
    p95_latency_ms: float


class QaProviderConfig(BaseModel):
    configured: bool = Field(description="Whether the key is set. No part of the key is ever returned.")
    role: str


class QaProviderConfigs(BaseModel):
    gemini: QaProviderConfig
    claude: QaProviderConfig
    openai: QaProviderConfig
    mock: QaProviderConfig


class QaAiProvidersStatus(BaseModel):
    """GET /qa/ai/providers/status."""

    active_provider: str
    provider_abstraction_compliant: bool
    current_mode: str
    providers: QaProviderConfigs


class QaDomainPack(BaseModel):
    domain_id: str
    name: str
    version: str
    description: str
    capabilities: List[str]
    rag_sources: List[str]
    defect_count: int
    metadata: AnyRecord


class QaDomainStatus(BaseModel):
    """GET /qa/domain."""

    active_domain: str
    default_domain: str
    registered_domains: List[str]
    runtime_override_active: bool = Field(
        description="Always false: the process-wide runtime switch was removed (roadmap P3-7)."
    )
    active_domain_pack: Optional[QaDomainPack]
    domains: List[QaDomainPack]


class QaServingRevision(BaseModel):
    """GET /qa/release/serving-revision: deployment identity for release verification."""

    status: str
    application_version: str
    environment: str
    serving_sha: Optional[str] = Field(
        description="Validated deployed commit SHA, the same value as GET /health `revision`; "
        '"unknown" when unset or not a commit SHA.'
    )
    vercel_environment: Optional[str]
    vercel_url: Optional[str] = Field(
        deprecated=True,
        description="Deprecated: always null. The per-deployment URL is no longer exposed; "
        "the field stays for compatibility and will be removed in a future major version.",
    )
    vercel_region: Optional[str]


class QaLoopPhase(BaseModel):
    phase_name: str
    status: str
    duration_ms: Number
    details: AnyRecord


class QaOrchestratorRun(BaseModel):
    """POST /qa/orchestrator/run."""

    run_id: str
    overall_status: str
    total_duration_sec: Number
    total_capabilities: int
    executed_tests: int
    passed_tests: int
    failed_tests: int
    security_status: str
    quality_gate_status: str
    defects_found: int
    defects_fixed: int
    phases: List[QaLoopPhase]


# ---------------------------------------------------------------------------
# Capability catalog
# ---------------------------------------------------------------------------


class QaCapabilityRecord(BaseModel):
    """One record of tests/catalog/master_catalog.json, as stored.

    The keys, in this order, are those of ``CapabilityItem`` in
    qa-engine/catalog_manager.py, which writes the file. A key a newer catalog
    adds is kept (after these). Not an InputOrderedModel: its custom
    serializer would hide the fields from the OpenAPI contract.
    """

    model_config = ConfigDict(extra="allow")

    id: str
    domain: str
    feature: str
    layer: str
    priority: str
    test_type: str
    description: str
    preconditions: str
    expected_result: str
    automation_status: str
    production_safe: bool
    evidence_requirement: str
    source_test: str
    current_status: str


class QaCatalogPage(BaseModel):
    """GET /qa/catalog and /qa/capabilities: one page of catalog records."""

    total: int
    page: int
    limit: int
    total_pages: int
    capabilities: List[QaCapabilityRecord] = Field(
        description="Records of tests/catalog/master_catalog.json, as stored."
    )


class QaCatalogSummary(InputOrderedModel):
    """GET /qa/catalog/summary: the catalog's own summary keys plus the active domain."""

    total_capabilities: int
    by_domain: Optional[Dict[str, int]] = None
    by_layer: Optional[Dict[str, int]] = None
    by_priority: Optional[Dict[str, int]] = None
    active_domain: str


# ---------------------------------------------------------------------------
# Execution evidence explorer
# ---------------------------------------------------------------------------


class QaLatestEvidence(BaseModel):
    """GET /qa/evidence/latest.

    Without an evidence file the answer is a placeholder with only run_id,
    the three counts, pass_rate, records and message; otherwise message is absent.
    """

    run_id: Optional[str]
    total_tests: Optional[int]
    passed_tests: Optional[int]
    failed_tests: Optional[int]
    skipped_tests: Optional[int] = None
    pass_rate: Optional[Number]
    total_duration_sec: Optional[Number] = None
    timestamp: Optional[str] = None
    environment: Optional[str] = None
    commit_sha: Optional[str] = None
    filtered_count: Optional[int] = None
    records: List[AnyRecord]
    message: Optional[str] = None


class QaEvidenceFreshness(BaseModel):
    status: str = Field(
        description="CURRENT_REVISION, RECENT_REVISION (another commit, recorded within 7 days), HISTORICAL_REVISION or UNKNOWN."
    )
    snapshot_commit_sha: Optional[str]
    serving_commit_sha: Optional[str]
    snapshot_timestamp: Optional[str]
    message: str
    source: Optional[str] = Field(
        default=None, description="published_for_revision (results saved for the serving commit) or stored."
    )
    snapshot_age_days: Optional[float] = Field(default=None, description="Days since the snapshot was recorded.")


class QaStoredCaseProof(BaseModel):
    """Stored evidence summary; not an independent semantic release receipt."""

    runner_event_backed: bool
    evidence_gap: bool
    semantic_status: Literal["verified", "partial", "unavailable"]
    verification: Literal["VERIFIED_PASS", "PASS_UNVERIFIED", "FAIL", "FLAKY", "NOT_RECORDED"]


class QaStoredProofCoverage(BaseModel):
    """All records in the exact selected run, independent of list filters."""

    total_records: int
    stored_pass: int
    stored_fail: int
    stored_other: int
    runner_event_backed: int
    runner_evidence_unavailable: int
    explicit_evidence_gaps: int
    semantic_verified: int
    semantic_partial: int
    semantic_unavailable: int
    verified_pass: int
    pass_unverified: int


class QaTestTrend(BaseModel):
    """Direction over the newest retained runs. Skipped, flaky, gap and unrecorded runs are never counted as passes."""

    model_config = ConfigDict(extra="forbid", strict=True)
    direction: Literal["UP", "RIGHT", "DOWN"] = Field(
        description="UP: all recorded runs passed. DOWN: all failed. RIGHT: mixed."
    )
    label: str
    runs_recorded: int
    runs_requested: int
    passed: int
    failed: int
    other: int


class QaTestSummary(BaseModel):
    test_id: Optional[str]
    capability_id: str = Field(description="The catalog record's id, else CAP-<DOMAIN>-<FEATURE>.")
    test_name: Optional[str]
    domain: Optional[str]
    layer: Optional[str]
    feature: Optional[str]
    priority: Optional[str]
    status: str
    duration_sec: Number
    duration_ms: float
    run_id: str
    timestamp: Optional[str]
    source_test: Optional[str]
    evidence_available: bool
    proof: Optional[QaStoredCaseProof] = None
    trend: Optional[QaTestTrend] = Field(
        default=None, description="Null when no pass or fail is retained for this test."
    )


class QaTestPage(BaseModel):
    """GET /qa/tests and /qa/runs/{run_id}/tests. ``items`` and ``tests`` hold the same page."""

    run_id: str
    evidence_freshness: QaEvidenceFreshness
    total: int
    passed: int
    failed: int
    passed_count: int
    failed_count: int
    skipped: int
    blocked: int
    page: int
    limit: int
    total_pages: int
    items: List[QaTestSummary]
    tests: List[QaTestSummary]
    proof_coverage: Optional[QaStoredProofCoverage] = None


class QaAssertion(BaseModel):
    """One recorded expected-vs-actual check of a test."""

    assertion_index: int
    name: str
    expected: str
    actual: str
    status: str = Field(description="PASS or FAIL.")


class QaRecordedSource(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    path: str
    line: Optional[int] = None


class QaProofItem(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    kind: str
    description: str
    path: Optional[str] = None
    line: Optional[int] = None
    expected: Optional[str] = None
    actual: Optional[str] = None
    comparison: Optional[Literal["typed_equality", "native_http_status_equality"]] = None
    passed: Optional[bool] = None


class QaEvidenceAttempt(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    retry: int
    status: str
    duration_ms: Optional[float] = None


class QaRecordedAssertion(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    path: Optional[str]
    line: Optional[int]
    expected: str
    actual: str


class QaRecordedResult(BaseModel):
    """Expected and actual exactly as stored for one run. Null means not recorded."""

    model_config = ConfigDict(extra="forbid", strict=True)
    expected: Optional[str]
    actual: Optional[str]
    assertion: Optional[QaRecordedAssertion]


class QaHistoryRunSide(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    run_id: str
    failure_reason: Optional[str]
    result: Optional[QaRecordedResult]


class QaHistoryCommit(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    sha: str
    subject: str
    pr: Optional[int]


class QaTransitionExplanation(BaseModel):
    """Why a test may have gone from FAIL to PASS, from recorded data only. The cause is never stated as proven."""

    model_config = ConfigDict(extra="forbid", strict=True)
    likely_cause: str
    same_revision: bool
    test_file_changed: Optional[bool] = Field(description="Null when not recorded or the file list was truncated.")
    commit_count: Optional[int]
    commits: List[QaHistoryCommit]
    failed_run: QaHistoryRunSide
    passed_run: QaHistoryRunSide


class QaHistoryTrace(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    run_url: str
    artifact_name: str = Field(
        description="CI artifact that holds this layer's reports and traces, while GitHub retains it."
    )
    per_test_link: bool = Field(description="Always false: no per-test trace link is stored.")


class QaTestHistoryItem(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    run_id: str
    timestamp: str
    commit_sha: Optional[str]
    run_url: Optional[str]
    run_attempt: Optional[int]
    detail_available: bool
    flaky: bool
    evidence_gap: bool
    test_id: Optional[str]
    status: str
    attempts: Optional[List[QaEvidenceAttempt]]
    failure_reason: Optional[str]
    transition_from_run_id: Optional[str] = None
    compare_url: Optional[str] = None
    explanation: Optional[QaTransitionExplanation] = None
    trace: Optional[QaHistoryTrace] = None
    recorded_result: Optional[QaRecordedResult] = None


class QaTestHistorySummary(BaseModel):
    """Counts over the scanned window only. Runs where the test was not recorded are never counted as passes."""

    model_config = ConfigDict(extra="forbid", strict=True)
    passed: int
    failed: int
    flaky: int = Field(description="Runs stored as FLAKY or flagged flaky, without an evidence gap.")
    retried: int = Field(description="Runs whose stored attempts show a retry (more than one attempt).")
    evidence_gap: int
    not_recorded: int
    other: int
    fail_to_pass: int = Field(description="Adjacent run pairs where an older FAIL is followed by a newer PASS.")


class QaTestHistory(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    test_id: str
    requested_runs: Literal[10, 20, 30, 50]
    retained_runs: int
    matched_runs: int
    scanned_runs: int
    unreadable_files: int
    selection_complete: bool
    history_complete: bool
    summary: QaTestHistorySummary
    items: List[QaTestHistoryItem]


class QaTestEvidence(BaseModel):
    """GET /qa/tests/{test_id}: one test's stored evidence. Null means the value was not recorded."""

    capability_id: str
    test_id: Optional[str]
    test_name: Optional[str]
    domain: str
    layer: str
    feature: Optional[str]
    priority: Optional[str]
    status: str
    source_file: str
    source_function: str = Field(description="Test function part of the test id. Empty when the id names only a file.")
    run_id: str
    execution_id: str = Field(
        deprecated=True,
        description="Deprecated: evidence snapshots hold no execution id per test. Empty means not recorded; use run_id.",
    )
    duration_sec: Number = Field(description="0 also when no duration was recorded: check duration_recorded.")
    duration_ms: float = Field(description="0 also when no duration was recorded: check duration_recorded.")
    duration_recorded: bool = Field(description="Whether the stored record holds a duration. Tells 0 from missing.")
    timestamp: Optional[str]
    environment: Optional[str]
    commit_sha: Optional[str]
    http_method: Optional[str] = Field(description="HTTP method the test recorded. Null when not recorded.")
    endpoint: Optional[str] = Field(description="Endpoint the test recorded. Null when not recorded.")
    response_status: Optional[int] = Field(
        description="HTTP status the test recorded. Null when not recorded; never derived from the test result."
    )
    response_validation: Optional[str] = Field(
        description="Schema validation result the test recorded. Null when not recorded."
    )
    assertions: List[QaAssertion] = Field(
        description="Checks recorded for this test. Empty when none were recorded, which is not a failure."
    )
    preconditions: Optional[str]
    expected_result: Optional[str]
    actual_result: Optional[str]
    defect_association: Optional[str]
    failure_reason: Optional[str]
    evidence_artifact: str = Field(description="The record's stored evidence reference. Empty when not recorded.")
    sensitive_data_masked: bool = Field(
        deprecated=True,
        description="Deprecated: true only when a masking check was recorded for this test. "
        "False means not recorded; it does not mean that data was exposed.",
    )
    verification: Optional[str] = None

    stable_test_id: Optional[str] = None
    recorded_source: Optional[QaRecordedSource] = None
    evidence_level: Optional[str] = None
    semantic_proof_status: Optional[str] = None
    proof_items: Optional[List[QaProofItem]] = None
    attempts: Optional[List[QaEvidenceAttempt]] = None
    evidence_report_sha256: Optional[str] = None
    evidence_events_sha256: Optional[str] = None


class QaCapabilityDetail(InputOrderedModel):
    """GET /qa/capabilities/{capability_id}: the catalog record's own keys, then these."""

    capability_id: str
    name: str
    status: str
    capability: AnyRecord
    latest_execution: Optional[QaTestEvidence]


class QaPassFailCount(BaseModel):
    total: int
    passed: int
    failed: int


class QaRunQualityGate(BaseModel):
    """A quality gate decision stored with the run."""

    policy: str = Field(description="Empty when no gate decision was recorded.")
    passed: bool = Field(description="False also when status is NOT_RECORDED: check status first.")
    status: str = Field(description="PASSED, REJECTED or NOT_RECORDED.")
    audit_mode: str = Field(
        deprecated=True, description="Deprecated: a fixed label, not a result. Empty when not recorded."
    )


class QaRunSummary(BaseModel):
    """GET /qa/runs/{run_id} and each item of GET /qa/runs."""

    run_id: str
    transaction_id: str = Field(
        deprecated=True,
        description="Deprecated: evidence snapshots hold no transaction id. Empty means not recorded; use run_id.",
    )
    execution_id: str = Field(
        deprecated=True,
        description="Deprecated: evidence snapshots hold no execution id. Empty means not recorded; use run_id.",
    )
    status: str
    overall_status: str
    environment: Optional[str]
    commit_sha: Optional[str]
    branch: str = Field(description="Branch the run recorded. Empty when not recorded.")
    timestamp: str = Field(description="Time stored in the snapshot. Empty when not recorded.")
    start_time: str = Field(description="Start time the run recorded. Empty when not recorded.")
    end_time: str = Field(description="End time the run recorded. Empty when not recorded.")
    duration_sec: float
    duration_seconds: float
    duration_formatted: str = Field(description="Empty when the run recorded no duration.")
    total_capabilities: int = Field(description="Size of the catalog served now, not a count from this run.")
    total_tests: int
    passed: int
    failed: int
    skipped: int
    blocked: int
    passed_tests: int
    failed_tests: int
    skipped_tests: int
    pass_rate: Number
    domains: Dict[str, QaPassFailCount]
    domain_breakdown: Dict[str, QaPassFailCount]
    domains_executed: List[str]
    layers: Dict[str, QaPassFailCount]
    layer_breakdown: Dict[str, QaPassFailCount]
    layers_executed: List[str]
    quality_gate: QaRunQualityGate
    quality_gate_result: str = Field(description="The recorded gate decision, or NOT_RECORDED.")
    evidence_status: str = Field(description="Whether the run's records could be read. Not a verification claim.")
    evidence_available: bool
    proof_coverage: Optional[QaStoredProofCoverage] = None


class QaRunPage(BaseModel):
    """GET /qa/runs."""

    total: int
    page: int
    limit: int
    total_pages: int
    runs: List[QaRunSummary]
