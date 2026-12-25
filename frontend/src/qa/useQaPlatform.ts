import type React from "react";
import { useCallback, useLayoutEffect, useRef, useState } from "react";
import {
  auditSecurityPayload,
  calculateRegressionImpact,
  evaluateQualityGate,
  executeTestRunner,
  fetchAIProviders,
  fetchDefects,
  fetchQACatalog,
  fetchQACatalogSummary,
  fetchQAEvidenceLatest,
  fetchQALayers,
  fetchQualityGateRuns,
  generateReleaseReport,
  isStaffAuthError,
  queryRAG,
  runRCA,
  runStressTest,
  selfHealSelector,
  staffSignInMessage,
  triggerOrchestratorRun,
} from "../api";
import type { CapabilityItem, CatalogSummary, EvidenceLatestResponse, OrchestratorReport } from "../api";
import type { LoadState } from "../displayCount";
import { useUrlQaSubTab } from "../navigation";
import type { QaSubTab } from "../navigation";
import type {
  AIProviderInfo,
  DefectSummary,
  LoadBenchmarkData,
  QALayerMeta,
  QualityGateResponse,
  RAGQueryResponse,
  RCAResponse,
  RegressionPlan,
  ReleaseReportResult,
  SecurityAuditResult,
  SelfHealRecommendation,
  TestRunnerResult,
} from "../types";
import { scoreText, suggestedLocator } from "./platform/qaPlatformFormat";

export type { QaSubTab } from "../navigation";

/**
 * A result together with the inputs that produced it. It is null while the
 * inputs on screen are different ones, so a verdict never stands next to
 * inputs it does not belong to, also when they change during the request.
 */
function useResultFor<T>(...inputs: Array<string | number>): [T | null, (result: T | null) => void] {
  const key = JSON.stringify(inputs);
  const [stored, setStored] = useState<{ key: string; result: T } | null>(null);
  return [stored?.key === key ? stored.result : null, (result) => setStored(result === null ? null : { key, result })];
}

/**
 * State of the QA Architecture & Quality Gates section with its own error and
 * success messages. Its data loads only when the section is first opened
 * (ensureLoaded), not on the first page load.
 */
export function useQaPlatform() {
  // QA Platform subtab (kept in the URL: ?tab=qa-platform&subtab=…) & capabilities
  const { subTab: qaSubTab, setSubTab: setQaSubTab, syncToUrl: syncQaSubTabToUrl } = useUrlQaSubTab();
  const [selectedExplorerRunId, setSelectedExplorerRunId] = useState<string | undefined>(undefined);
  const [defectsList, setDefectsList] = useState<DefectSummary[]>([]);
  const [defectsState, setDefectsState] = useState<LoadState>("loading");
  const [aiInfo, setAiInfo] = useState<AIProviderInfo | null>(null);
  const [aiInfoState, setAiInfoState] = useState<LoadState>("loading");

  // Test catalog and stored CI evidence state
  const [catalogSummary, setCatalogSummary] = useState<CatalogSummary | null>(null);
  const [catalogSummaryState, setCatalogSummaryState] = useState<LoadState>("loading");
  const [catalogItems, setCatalogItems] = useState<CapabilityItem[]>([]);
  const [catalogTotal, setCatalogTotal] = useState<number | null>(null);
  const [catalogPage, setCatalogPage] = useState<number>(1);
  const [catalogTotalPages, setCatalogTotalPages] = useState<number>(1);
  const [catalogDomainFilter, setCatalogDomainFilter] = useState<string>("all");
  const [catalogLayerFilter, setCatalogLayerFilter] = useState<string>("all");
  const [catalogPriorityFilter, setCatalogPriorityFilter] = useState<string>("all");
  const [catalogSearchFilter, setCatalogSearchFilter] = useState<string>("");
  const [catalogLoading, setCatalogLoading] = useState<boolean>(false);
  const [catalogFailed, setCatalogFailed] = useState<boolean>(false);
  const [latestEvidence, setLatestEvidence] = useState<EvidenceLatestResponse | null>(null);
  const [latestEvidenceState, setLatestEvidenceState] = useState<LoadState>("loading");
  const [orchestratorRunning, setOrchestratorRunning] = useState<boolean>(false);
  const [orchestratorReport, setOrchestratorReport] = useState<OrchestratorReport | null>(null);

  // RAG Assistant state
  const [ragQueryText, setRagQueryText] = useState("What does excess baggage cost?");
  const [ragResult, setRagResult] = useState<RAGQueryResponse | null>(null);
  const [ragLoading, setRagLoading] = useState(false);

  // RCA assistant state
  const [rcaLogInput, setRcaLogInput] = useState(
    "ERROR [payment_service] Transaction failed: 3DS_AUTH_FAILED for booking QAH-B92F. Gateway returned timeout code 504 on endpoint POST /payments."
  );
  const [rcaComponent, setRcaComponent] = useState("payments");
  const [rcaResult, setRcaResult] = useState<RCAResponse | null>(null);
  const [rcaLoading, setRcaLoading] = useState(false);

  // Payload pattern checker state
  const [securityEndpoint, setSecurityEndpoint] = useState("/bookings");
  const [securityPayloadInput, setSecurityPayloadInput] = useState(
    JSON.stringify({ passenger_name: "<script>alert('XSS')</script>", seats: 1 }, null, 2)
  );
  const [securityRole, setSecurityRole] = useState("passenger");
  const [securityAuditResult, setSecurityAuditResult] = useResultFor<SecurityAuditResult>(
    securityEndpoint,
    securityPayloadInput,
    securityRole
  );
  const [securityLoading, setSecurityLoading] = useState(false);

  // Quality Gate state
  const [gatePolicyName, setGatePolicyName] = useState("PRODUCTION_STRICT");
  // Filled from the catalog summary; stays 0 (which every policy blocks) when the API gives no count.
  const [gateTotalTests, setGateTotalTests] = useState(0);
  const [gateFailedTests, setGateFailedTests] = useState(0);
  const [gateCriticalDefects, setGateCriticalDefects] = useState(0);
  const [gateContractFailures, setGateContractFailures] = useState(0);
  const [gateRagScore, setGateRagScore] = useState(0.95);
  const [gateResult, setGateResult] = useResultFor<QualityGateResponse>(
    gatePolicyName,
    gateTotalTests,
    gateFailedTests,
    gateCriticalDefects,
    gateContractFailures,
    gateRagScore
  );
  const [gateLoading, setGateLoading] = useState(false);
  const [historicalRuns, setHistoricalRuns] = useState<QualityGateResponse[]>([]);
  const [historicalRunsState, setHistoricalRunsState] = useState<LoadState>("loading");

  // Test Runner & Regression Simulator state
  const [qaLayers, setQaLayers] = useState<QALayerMeta[]>([]);
  const [qaLayersState, setQaLayersState] = useState<LoadState>("loading");
  const [selectedLayer, setSelectedLayer] = useState<string>("all");
  const [prDiffPreset, setPrDiffPreset] = useState<string>("PAYMENTS_3DS");
  const [customDiffInput, setCustomDiffInput] = useState<string>(
    "backend/app/routers/payments.py\nbackend/app/models/payment.py\nfrontend/src/App.tsx"
  );
  const [regressionPlan, setRegressionPlan] = useState<RegressionPlan | null>(null);
  const [impactLoading, setImpactLoading] = useState<boolean>(false);
  const [testRunnerResult, setTestRunnerResult] = useResultFor<TestRunnerResult>(selectedLayer, gatePolicyName);
  const [testRunnerLoading, setTestRunnerLoading] = useState<boolean>(false);
  const [releaseReport, setReleaseReport] = useState<ReleaseReportResult | null>(null);
  const [reportLoading, setReportLoading] = useState<boolean>(false);

  // Locator suggestion state (the default selector names its button, so the rules can suggest a locator)
  const [healBrokenSelector, setHealBrokenSelector] = useState("//form/div[3]/button[contains(., 'Search')]");
  const [healDomSnippet, setHealDomSnippet] = useState(
    `<div class="search-form-container">\n  <form>\n    <div class="row"><input type="text" value="ATH" /></div>\n    <div class="actions">\n      <button type="submit" data-testid="search-flights-btn" class="btn btn-primary btn-lg">Search Flights</button>\n    </div>\n  </form>\n</div>`
  );
  const [healAction, setHealAction] = useState("click");
  const [healResult, setHealResult] = useResultFor<SelfHealRecommendation>(healBrokenSelector, healDomSnippet, healAction);
  const [healLoading, setHealLoading] = useState(false);

  // In-process benchmark state (the values are options of the card's selects)
  const [stressEndpoint, setStressEndpoint] = useState("/search/flights?origin=ATH&destination=SKG");
  const [stressConcurrency, setStressConcurrency] = useState(8);
  const [stressTotalRequests, setStressTotalRequests] = useState(40);
  const [stressResult, setStressResult] = useResultFor<LoadBenchmarkData>(stressEndpoint, stressConcurrency, stressTotalRequests);
  const [stressLoading, setStressLoading] = useState(false);

  // This section's own UI state
  const [error, setError] = useState<string | null>(null);
  // The message repeats a result of these actions, so it goes when their inputs change.
  const [successMsg, setSuccessMsg] = useResultFor<string>(
    selectedLayer,
    gatePolicyName,
    healBrokenSelector,
    healDomSnippet,
    healAction,
    stressEndpoint,
    stressConcurrency,
    stressTotalRequests
  );
  /** Every action starts without the last messages and without its own last result: an error must not leave it on screen. */
  const startAction = (clearResult: () => void) => {
    setError(null);
    setSuccessMsg(null);
    clearResult();
  };

  // Staff-only actions (roadmap P1-6): a 401/403 opens the QA engineer sign-in
  // prompt; after sign-in the refused action runs again.
  const [staffSignInPrompt, setStaffSignInPrompt] = useState<string | null>(null);
  const staffRetry = useRef<(() => Promise<void>) | null>(null);
  const requestStaffSignIn = (err: unknown, action: string, retry: () => Promise<void>): boolean => {
    if (!isStaffAuthError(err)) return false;
    staffRetry.current = retry;
    setSuccessMsg(null);
    setStaffSignInPrompt(staffSignInMessage(action, err.status));
    return true;
  };
  const handleStaffSignedIn = async () => {
    const retry = staffRetry.current;
    staffRetry.current = null;
    setStaffSignInPrompt(null);
    if (retry) await retry();
  };
  const cancelStaffSignIn = () => {
    staffRetry.current = null;
    setStaffSignInPrompt(null);
  };

  const loadDefects = useCallback(() => {
    setDefectsState("loading");
    fetchDefects()
      .then((data) => {
        setDefectsList(data);
        setDefectsState("ok");
      })
      .catch(() => setDefectsState("error"));
  }, []);

  // A failed load shows an error with a retry, never an empty history or the old rows.
  const loadHistoricalRuns = useCallback(
    () =>
      fetchQualityGateRuns()
        .then((runs) => {
          setHistoricalRuns(runs);
          setHistoricalRunsState("ok");
        })
        .catch(() => {
          setHistoricalRuns([]);
          setHistoricalRunsState("error");
        }),
    []
  );

  // A failed load, also a later refresh, reads "unavailable" instead of the old values.
  const loadCatalogSummary = useCallback(
    () =>
      fetchQACatalogSummary()
        .then((data) => {
          setCatalogSummary(data);
          setCatalogSummaryState("ok");
          return data;
        })
        .catch(() => {
          setCatalogSummary(null);
          setCatalogSummaryState("error");
          return null;
        }),
    []
  );
  const loadLatestEvidence = useCallback(
    () =>
      fetchQAEvidenceLatest()
        .then((data) => {
          setLatestEvidence(data);
          setLatestEvidenceState("ok");
        })
        .catch(() => {
          setLatestEvidence(null);
          setLatestEvidenceState("error");
        }),
    []
  );

  // QA data loads once, the first time the section opens.
  const loadStarted = useRef(false);
  const ensureLoaded = useCallback(() => {
    if (loadStarted.current) return;
    loadStarted.current = true;

    loadDefects();

    fetchAIProviders()
      .then((data) => {
        setAiInfo(data);
        setAiInfoState("ok");
      })
      .catch(() => setAiInfoState("error"));

    void loadHistoricalRuns();

    fetchQALayers()
      .then((data) => {
        setQaLayers(data.layers);
        setQaLayersState("ok");
      })
      .catch(() => setQaLayersState("error"));

    void loadCatalogSummary().then((data) => {
      if (data?.total_capabilities) {
        setGateTotalTests(data.total_capabilities);
        setCatalogTotal(data.total_capabilities);
      }
    });

    void loadLatestEvidence();
  }, [loadDefects, loadHistoricalRuns, loadCatalogSummary, loadLatestEvidence]);

  const loadCatalogData = async (
    page = 1,
    domain = catalogDomainFilter,
    layer = catalogLayerFilter,
    priority = catalogPriorityFilter,
    search = catalogSearchFilter
  ) => {
    setCatalogLoading(true);
    setCatalogFailed(false);
    try {
      const data = await fetchQACatalog({
        page,
        domain: domain !== "all" ? domain : undefined,
        layer: layer !== "all" ? layer : undefined,
        priority: priority !== "all" ? priority : undefined,
        search: search.trim() || undefined,
        limit: 25,
      });
      setCatalogItems(data.capabilities);
      setCatalogTotal(data.total);
      setCatalogPage(data.page);
      setCatalogTotalPages(data.total_pages);
    } catch {
      // An outage must not look like an empty catalog.
      setCatalogFailed(true);
    } finally {
      setCatalogLoading(false);
    }
  };

  const handleTriggerOrchestrator = async () => {
    setOrchestratorRunning(true);
    startAction(() => setOrchestratorReport(null));
    try {
      const report = await triggerOrchestratorRun({
        policy_name: "PRODUCTION_STRICT",
        include_ui: false,
      });
      setOrchestratorReport(report);
      setSuccessMsg(`Scripted pipeline finished: ${report.overall_status} (${report.executed_tests} tests in ${report.total_duration_sec}s).`);
      await Promise.all([loadCatalogSummary(), loadLatestEvidence()]);
    } catch (err: unknown) {
      if (requestStaffSignIn(err, "Running the scripted pipeline", handleTriggerOrchestrator)) return;
      setError(err instanceof Error ? err.message : "Scripted pipeline failed");
    } finally {
      setOrchestratorRunning(false);
    }
  };

  const handleCalculateImpact = async (presetOverride?: string) => {
    setImpactLoading(true);
    startAction(() => setRegressionPlan(null));
    try {
      const preset = presetOverride !== undefined ? presetOverride : prDiffPreset;
      let payload: { preset?: string; changed_files?: string[] } = { preset };
      if (!preset && customDiffInput.trim()) {
        payload = {
          changed_files: customDiffInput
            .split("\n")
            .map((s) => s.trim())
            .filter(Boolean),
        };
      }
      const plan = await calculateRegressionImpact(payload);
      setRegressionPlan(plan);
      setSuccessMsg(`Regression impact calculated: ${plan.selected_test_files.length} test suites impacted.`);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Impact calculation failed");
    } finally {
      setImpactLoading(false);
    }
  };

  const handleExecuteTestRunner = async () => {
    setTestRunnerLoading(true);
    startAction(() => {
      setTestRunnerResult(null);
      setReleaseReport(null);
    });
    try {
      const res = await executeTestRunner({
        layer: selectedLayer,
        policy_name: gatePolicyName,
        evaluate_quality_gate: true,
      });
      setTestRunnerResult(res);
      setSuccessMsg(`Simulated run complete: ${res.passed_tests}/${res.total_tests} example results passed.`);
      // Refresh historical runs
      void loadHistoricalRuns();
    } catch (err: unknown) {
      if (requestStaffSignIn(err, "Running the test runner", handleExecuteTestRunner)) return;
      setError(err instanceof Error ? err.message : "Simulated run failed");
    } finally {
      setTestRunnerLoading(false);
    }
  };

  const handleGenerateReleaseReport = async () => {
    if (!testRunnerResult) return;
    setReportLoading(true);
    startAction(() => setReleaseReport(null));
    try {
      const res = await generateReleaseReport({
        policy_name: gatePolicyName,
        total_tests: testRunnerResult.total_tests,
        passed_tests: testRunnerResult.passed_tests,
        failed_tests: testRunnerResult.failed_tests,
        critical_defects: gateCriticalDefects,
        contract_failures: gateContractFailures,
        rag_groundedness_score: gateRagScore,
      });
      setReleaseReport(res);
      setSuccessMsg(`Template release summary generated (Run ID: ${res.run_id})`);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Template release summary failed");
    } finally {
      setReportLoading(false);
    }
  };

  const handleRunSelfHeal = async (e?: React.FormEvent) => {
    if (e) e.preventDefault();
    setHealLoading(true);
    startAction(() => setHealResult(null));
    try {
      const resp = await selfHealSelector({
        broken_selector: healBrokenSelector,
        dom_snippet: healDomSnippet,
        target_action: healAction,
      });
      setHealResult(resp.recommendation);
      // Without a suggestion the card itself says "Needs review"; that is not a success message.
      if (suggestedLocator(resp.recommendation)) {
        setSuccessMsg(`Locator suggested (rule score ${scoreText(resp.recommendation.confidence_score)}). Review before use.`);
      }
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Locator suggestion failed");
    } finally {
      setHealLoading(false);
    }
  };

  const handleRunStressTest = async (e?: React.FormEvent) => {
    if (e) e.preventDefault();
    setStressLoading(true);
    startAction(() => setStressResult(null));
    try {
      const resp = await runStressTest({
        endpoint: stressEndpoint,
        concurrency: stressConcurrency,
        total_requests: stressTotalRequests,
      });
      setStressResult(resp);
      setSuccessMsg(`In-process benchmark finished: ${resp.requests_per_second.toFixed(1)} req/s.`);
    } catch (err: unknown) {
      if (requestStaffSignIn(err, "The in-process benchmark", () => handleRunStressTest())) return;
      setError(err instanceof Error ? err.message : "In-process benchmark failed");
    } finally {
      setStressLoading(false);
    }
  };

  const handleRunRAG = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!ragQueryText.trim()) return;
    setRagLoading(true);
    startAction(() => setRagResult(null));
    try {
      const res = await queryRAG(ragQueryText);
      setRagResult(res);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "RAG query failed");
    } finally {
      setRagLoading(false);
    }
  };

  const handleRunRCA = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!rcaLogInput.trim()) return;
    setRcaLoading(true);
    startAction(() => setRcaResult(null));
    try {
      const res = await runRCA(rcaLogInput, rcaComponent);
      setRcaResult(res);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "RCA assistant failed");
    } finally {
      setRcaLoading(false);
    }
  };

  const handleRunSecurityAudit = async (e?: React.FormEvent) => {
    if (e) e.preventDefault();
    setSecurityLoading(true);
    startAction(() => setSecurityAuditResult(null));
    try {
      let parsed: unknown;
      try {
        parsed = JSON.parse(securityPayloadInput);
      } catch {
        parsed = { raw_payload: securityPayloadInput };
      }
      const res = await auditSecurityPayload({
        endpoint: securityEndpoint,
        payload: parsed,
        role: securityRole,
      });
      setSecurityAuditResult(res);
    } catch (err: unknown) {
      if (requestStaffSignIn(err, "The payload pattern checker", () => handleRunSecurityAudit())) return;
      setError(err instanceof Error ? err.message : "Payload pattern check failed");
    } finally {
      setSecurityLoading(false);
    }
  };

  const handleEvaluateGate = async () => {
    setGateLoading(true);
    startAction(() => setGateResult(null));
    try {
      const res = await evaluateQualityGate({
        policy_name: gatePolicyName,
        total_tests: gateTotalTests,
        passed_tests: Math.max(0, gateTotalTests - gateFailedTests),
        failed_tests: gateFailedTests,
        critical_defects: gateCriticalDefects,
        contract_failures: gateContractFailures,
        rag_groundedness_score: gateRagScore,
      });
      setGateResult(res);
      setHistoricalRuns((prev) => [res, ...prev.filter((r) => r.run_id !== res.run_id)]);
    } catch (err: unknown) {
      if (requestStaffSignIn(err, "Quality gate evaluation", handleEvaluateGate)) return;
      setError(err instanceof Error ? err.message : "Quality gate evaluation failed");
    } finally {
      setGateLoading(false);
    }
  };

  const refreshHistoricalRuns = loadHistoricalRuns;

  // The Test Runner and Capability Catalog sub-tabs load their data when they
  // open, whether by a click, from the URL or with Back/Forward. The loaders
  // read this render's state; they are refreshed before any effect runs.
  const subTabLoaders = useRef<Partial<Record<QaSubTab, () => void>>>({});
  useLayoutEffect(() => {
    subTabLoaders.current = {
      runner: () => {
        if (!regressionPlan && !impactLoading) void handleCalculateImpact("PAYMENTS_3DS");
      },
      catalog: () => {
        if (catalogItems.length === 0 && !catalogLoading) void loadCatalogData(1);
      },
    };
  });
  const ensureSubTabData = useCallback((tab: QaSubTab) => {
    subTabLoaders.current[tab]?.();
  }, []);

  return {
    qaSubTab,
    setQaSubTab,
    syncQaSubTabToUrl,
    ensureSubTabData,
    selectedExplorerRunId,
    setSelectedExplorerRunId,
    defectsList,
    defectsState,
    retryDefects: loadDefects,
    aiInfo,
    aiInfoState,
    catalogSummary,
    catalogSummaryState,
    catalogItems,
    catalogTotal,
    catalogPage,
    catalogTotalPages,
    catalogDomainFilter,
    setCatalogDomainFilter,
    catalogLayerFilter,
    setCatalogLayerFilter,
    catalogPriorityFilter,
    setCatalogPriorityFilter,
    catalogSearchFilter,
    setCatalogSearchFilter,
    catalogLoading,
    catalogFailed,
    latestEvidence,
    latestEvidenceState,
    orchestratorRunning,
    orchestratorReport,
    ragQueryText,
    setRagQueryText,
    ragResult,
    ragLoading,
    rcaLogInput,
    setRcaLogInput,
    rcaComponent,
    setRcaComponent,
    rcaResult,
    rcaLoading,
    securityEndpoint,
    setSecurityEndpoint,
    securityPayloadInput,
    setSecurityPayloadInput,
    securityRole,
    setSecurityRole,
    securityAuditResult,
    securityLoading,
    gatePolicyName,
    setGatePolicyName,
    gateTotalTests,
    setGateTotalTests,
    gateFailedTests,
    setGateFailedTests,
    gateCriticalDefects,
    setGateCriticalDefects,
    gateContractFailures,
    setGateContractFailures,
    gateRagScore,
    setGateRagScore,
    gateResult,
    gateLoading,
    historicalRuns,
    historicalRunsState,
    refreshHistoricalRuns,
    qaLayers,
    qaLayersState,
    selectedLayer,
    setSelectedLayer,
    prDiffPreset,
    setPrDiffPreset,
    customDiffInput,
    setCustomDiffInput,
    regressionPlan,
    impactLoading,
    testRunnerResult,
    testRunnerLoading,
    releaseReport,
    reportLoading,
    healBrokenSelector,
    setHealBrokenSelector,
    healDomSnippet,
    setHealDomSnippet,
    healAction,
    setHealAction,
    healResult,
    healLoading,
    stressEndpoint,
    setStressEndpoint,
    stressConcurrency,
    setStressConcurrency,
    stressTotalRequests,
    setStressTotalRequests,
    stressResult,
    stressLoading,
    loadCatalogData,
    handleTriggerOrchestrator,
    handleCalculateImpact,
    handleExecuteTestRunner,
    handleGenerateReleaseReport,
    handleRunSelfHeal,
    handleRunStressTest,
    handleRunRAG,
    handleRunRCA,
    handleRunSecurityAudit,
    handleEvaluateGate,
    staffSignInPrompt,
    handleStaffSignedIn,
    cancelStaffSignIn,
    error,
    successMsg,
    ensureLoaded,
  };
}

export type QaPlatformState = ReturnType<typeof useQaPlatform>;
