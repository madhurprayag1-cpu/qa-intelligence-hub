import type {
  Airport,
  AncillarySelection,
  Booking,
  Flight,
  HealthStatus,
  PaymentMethod,
  PaymentResponse,
  ThreeDSStatus,
  HealthcarePatient,
  HealthcarePractitioner,
  HealthcareObservation,
  HealthcareAppointment,
  PediatricDosageRequest,
  PediatricDosageResponse,
  BankAccount,
  LedgerTransaction,
  KYCVerificationRequest,
  KYCVerificationResponse,
  FraudEvaluationRequest,
  FraudEvaluationResponse,
  ISO20022CreditTransfer,
  EcommerceProduct,
  CartItem,
  CartValidationResult,
  EcommerceOrder,
  RefundDisbursement,
  TelecomPlan,
  TelecomSubscriber,
  CallDetailRecord,
  RateCDRResponse,
  QaValueMetrics,
} from "./types";

// Exact message returned by backend/app/core/production_safety.py when the public
// demo blocks a state-changing request.
export const PUBLIC_DEMO_BLOCKED_DETAIL = "This operation is disabled in the public production demo.";
export const PUBLIC_DEMO_FRIENDLY_MESSAGE =
  "Read-only public demo: this step saves data, so it is switched off here. The full flow runs end to end in CI — see QA Architecture & Quality Gates → Test Explorer.";

export function friendlyApiError(detail: unknown): string | undefined {
  if (detail === PUBLIC_DEMO_BLOCKED_DETAIL) return PUBLIC_DEMO_FRIENDLY_MESSAGE;
  if (typeof detail === "string") return detail;
  // 422 bodies follow FastAPI's HTTPValidationError: detail is a list of {loc, msg, type}.
  if (Array.isArray(detail)) {
    const messages = detail
      .map((issue: { msg?: unknown }) => (typeof issue?.msg === "string" ? issue.msg : undefined))
      .filter((msg): msg is string => Boolean(msg));
    return messages.length ? messages.join("; ") : undefined;
  }
  return undefined;
}

function resolveApiBase(): string {
  const configured = import.meta.env.VITE_API_BASE_URL?.trim();
  if (configured) return configured.replace(/\/$/, "");

  // Production/preview: use the same-origin Vercel rewrite so browser requests
  // never fall back to a developer's localhost.
  if (typeof window !== "undefined") {
    const host = window.location.hostname;
    if (host !== "localhost" && host !== "127.0.0.1") {
      return window.location.origin;
    }

    // Local Vite dev server keeps the historical FastAPI port as its fallback.
    return "http://127.0.0.1:8000";
  }

  return "http://127.0.0.1:8000";
}

export const API_BASE = resolveApiBase();

let accessToken: string | null = null;

export type DemoUser = { id: number; email: string; name: string; role: string };

export async function login(email: string, password: string): Promise<DemoUser> {
  const response = await fetch(`${API_BASE}/auth/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password }),
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(friendlyApiError(data.detail) ?? "Login failed");
  accessToken = data.access_token;
  if (typeof window !== "undefined") {
    window.localStorage.setItem("qa_auth_token", data.access_token);
  }
  return data.user as DemoUser;
}

export async function getDemoSession(): Promise<{ access_token: string; user: DemoUser }> {
  const response = await fetch(`${API_BASE}/auth/demo-session`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(friendlyApiError(data.detail) ?? "Failed to acquire demo session");
  accessToken = data.access_token;
  if (typeof window !== "undefined") {
    window.localStorage.setItem("qa_auth_token", data.access_token);
  }
  return data;
}

export async function ensureAuthSession(): Promise<string> {
  const token = accessToken || (typeof window !== "undefined" ? window.localStorage.getItem("qa_auth_token") : null);
  if (token) {
    accessToken = token;
    return token;
  }
  const session = await getDemoSession();
  return session.access_token;
}

export function logout(): void {
  accessToken = null;
  if (typeof window !== "undefined") {
    window.localStorage.removeItem("qa_auth_token");
  }
}

function authenticatedHeaders(headers: HeadersInit = {}): Headers {
  const result = new Headers(headers);
  const token = accessToken || (typeof window !== "undefined" ? window.localStorage.getItem("qa_auth_token") : null);
  if (token) result.set("Authorization", `Bearer ${token}`);
  return result;
}

export async function fetchWithAuthRetry(url: string, init: RequestInit = {}): Promise<Response> {
  await ensureAuthSession();
  const headers = authenticatedHeaders(init.headers || {});
  let res = await fetch(url, { ...init, headers });
  if (res.status === 401) {
    await getDemoSession();
    const retryHeaders = authenticatedHeaders(init.headers || {});
    res = await fetch(url, { ...init, headers: retryHeaders });
  }
  return res;
}


// ============================================================================
// Typed request client: one place for auth, timeouts, cancellation and errors
// ============================================================================

/** Default time a request may take before it is cancelled. */
export const DEFAULT_REQUEST_TIMEOUT_MS = 15_000;

export type ApiErrorKind =
  /** The server answered with a non-2xx status. */
  | "http"
  /** No answer within the timeout. */
  | "timeout"
  /** The caller cancelled the request (unmount, newer request). */
  | "aborted"
  /** The request never reached the server (offline, DNS, CORS). */
  | "network"
  /** The server answered 2xx but the body was not valid JSON. */
  | "parse";

/** Every failure from request<T>() is an ApiError, so views can tell the cases apart. */
export class ApiError extends Error {
  readonly kind: ApiErrorKind;
  readonly status?: number;
  readonly detail?: unknown;

  constructor(kind: ApiErrorKind, message: string, options: { status?: number; detail?: unknown; cause?: unknown } = {}) {
    super(message, options.cause === undefined ? undefined : { cause: options.cause });
    this.name = "ApiError";
    this.kind = kind;
    this.status = options.status;
    this.detail = options.detail;
  }

  /** True when the session is missing or expired even after one refresh. */
  get isAuthError(): boolean {
    return this.kind === "http" && (this.status === 401 || this.status === 403);
  }
}

/** True when a request was cancelled on purpose; such errors should not be shown. */
export function isAbortError(err: unknown): boolean {
  if (err instanceof ApiError) return err.kind === "aborted";
  return err instanceof DOMException && err.name === "AbortError";
}

/** Plain-language text for any error a view catches. */
export function errorMessage(err: unknown, fallback: string): string {
  if (err instanceof Error && err.message) return err.message;
  return fallback;
}

export type AuthMode =
  /** Make sure a session exists first, send the token, refresh once on 401. */
  | "required"
  /** Send no token (public endpoints and static files). */
  | "none";

export interface RequestOptions extends Omit<RequestInit, "body" | "signal"> {
  /** JSON-serialisable body; sets Content-Type: application/json. */
  json?: unknown;
  auth?: AuthMode;
  /** Caller cancellation, e.g. from an AbortController owned by a view. */
  signal?: AbortSignal;
  timeoutMs?: number;
  /** Message for a failed response when the server sends no usable detail. */
  errorMessage?: string;
  /** Custom detail -> message mapping for endpoints with special error bodies. */
  formatDetail?: (detail: unknown) => string | undefined;
  /** Prefix for relative paths; defaults to API_BASE. */
  baseUrl?: string;
}

let sessionRefresh: Promise<string> | null = null;

/** Single-flight demo-session refresh so parallel 401s trigger one refresh. */
function refreshSession(): Promise<string> {
  if (!sessionRefresh) {
    sessionRefresh = getDemoSession()
      .then((session) => session.access_token)
      .finally(() => {
        sessionRefresh = null;
      });
  }
  return sessionRefresh;
}

async function ensureSessionOnce(): Promise<void> {
  const token = accessToken || (typeof window !== "undefined" ? window.localStorage.getItem("qa_auth_token") : null);
  if (token) {
    accessToken = token;
    return;
  }
  await refreshSession();
}

function combineSignals(signals: AbortSignal[]): AbortSignal {
  const anyFn = (AbortSignal as unknown as { any?: (s: AbortSignal[]) => AbortSignal }).any;
  if (typeof anyFn === "function") return anyFn.call(AbortSignal, signals);
  const controller = new AbortController();
  for (const signal of signals) {
    if (signal.aborted) {
      controller.abort(signal.reason);
      break;
    }
    signal.addEventListener("abort", () => controller.abort(signal.reason), { once: true });
  }
  return controller.signal;
}

function timeoutSignal(ms: number): AbortSignal {
  if (typeof AbortSignal.timeout === "function") return AbortSignal.timeout(ms);
  const controller = new AbortController();
  setTimeout(() => controller.abort(new DOMException("The operation timed out.", "TimeoutError")), ms);
  return controller.signal;
}

/**
 * The one way views talk to the API: typed JSON result, session refresh and a
 * single retry on 401, a timeout (AbortSignal.timeout), caller cancellation and
 * typed ApiError failures.
 */
export async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const {
    json,
    auth = "none",
    signal: callerSignal,
    timeoutMs = DEFAULT_REQUEST_TIMEOUT_MS,
    errorMessage: fallbackMessage,
    formatDetail,
    baseUrl,
    headers: initHeaders,
    ...init
  } = options;
  const url = /^https?:\/\//.test(path) ? path : `${baseUrl ?? API_BASE}${path}`;

  if (callerSignal?.aborted) throw new ApiError("aborted", "Request was cancelled.");

  const timer = timeoutSignal(timeoutMs);
  const signal = callerSignal ? combineSignals([callerSignal, timer]) : timer;

  const buildInit = (): RequestInit => {
    const headers = auth === "required" ? authenticatedHeaders(initHeaders || {}) : new Headers(initHeaders || {});
    if (json !== undefined && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
    return {
      ...init,
      headers,
      signal,
      ...(json !== undefined ? { body: JSON.stringify(json) } : {}),
    };
  };

  const send = async (): Promise<Response> => {
    try {
      return await fetch(url, buildInit());
    } catch (err) {
      if (callerSignal?.aborted) throw new ApiError("aborted", "Request was cancelled.", { cause: err });
      if (timer.aborted) {
        throw new ApiError(
          "timeout",
          `The server did not answer within ${Math.round(timeoutMs / 1000)} s. Please retry.`,
          { cause: err },
        );
      }
      throw new ApiError("network", "Could not reach the server. Check your connection and retry.", { cause: err });
    }
  };

  let res: Response;
  try {
    if (auth === "required") await ensureSessionOnce();
    res = await send();
    if (res.status === 401 && auth === "required") {
      await refreshSession();
      res = await send();
    }
  } catch (err) {
    if (err instanceof ApiError) throw err;
    // Session acquisition failed (getDemoSession throws a plain Error).
    throw new ApiError("http", errorMessage(err, "Could not start a session."), { status: 401, cause: err });
  }

  if (!res.ok) {
    const body = (await res.json().catch(() => ({}))) as { detail?: unknown } | null;
    const detail = body && typeof body === "object" ? body.detail : undefined;
    const message =
      (formatDetail ? formatDetail(detail) : friendlyApiError(detail)) ??
      fallbackMessage ??
      `Request failed (HTTP ${res.status})`;
    throw new ApiError("http", message, { status: res.status, detail });
  }

  if (res.status === 204) return undefined as T;
  try {
    return (await res.json()) as T;
  } catch (err) {
    throw new ApiError("parse", "The server sent a response that could not be read.", { status: res.status, cause: err });
  }
}

export async function fetchHealth(): Promise<HealthStatus> {
  const res = await fetch(`${API_BASE}/health`);
  if (!res.ok) throw new Error("Health check failed");
  return res.json();
}

export async function fetchAirports(): Promise<Airport[]> {
  const res = await fetch(`${API_BASE}/airports`);
  if (!res.ok) throw new Error("Failed to load airports");
  return res.json();
}

export async function searchFlights(
  origin: string,
  destination: string,
  travelDate?: string
): Promise<Flight[]> {
  let url = `${API_BASE}/search/flights?origin=${encodeURIComponent(
    origin
  )}&destination=${encodeURIComponent(destination)}`;
  if (travelDate) {
    url += `&travel_date=${encodeURIComponent(travelDate)}`;
  }
  const response = await fetch(url);
  if (!response.ok) {
    const errorData = await response.json().catch(() => ({}));
    throw new Error(friendlyApiError(errorData.detail) ?? "Flight search failed");
  }
  return response.json();
}

export async function createBooking(payload: {
  flight_id: number;
  passenger_name: string;
  passenger_email: string;
  seats: number;
  payment_method?: string;
  ancillaries?: AncillarySelection;
}): Promise<Booking> {
  const res = await fetchWithAuthRetry(`${API_BASE}/bookings`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(friendlyApiError(errorData.detail) ?? "Booking creation failed");
  }
  return res.json();
}

export async function getBookingById(bookingId: number): Promise<Booking> {
  const res = await fetchWithAuthRetry(`${API_BASE}/bookings/${bookingId}`);
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(friendlyApiError(errorData.detail) ?? "Booking not found");
  }
  return res.json();
}

export async function getBookingByReference(reference: string): Promise<Booking> {
  const res = await fetchWithAuthRetry(
    `${API_BASE}/bookings/reference/${encodeURIComponent(reference)}`
  );
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(friendlyApiError(errorData.detail) ?? "Booking reference not found");
  }
  return res.json();
}

export async function cancelBooking(bookingId: number): Promise<{
  booking_id: number;
  reference: string;
  previous_status: string;
  current_status: string;
  seats_released: number;
  refund_status: string;
  refund_amount: number;
}> {
  const res = await fetchWithAuthRetry(`${API_BASE}/bookings/${bookingId}/cancel`, {
    method: "POST",
  });
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(friendlyApiError(errorData.detail) ?? "Booking cancellation failed");
  }
  return res.json();
}

export async function processPayment(payload: {
  booking_id: number;
  method: PaymentMethod;
  three_ds_result?: ThreeDSStatus;
}): Promise<PaymentResponse> {
  const res = await fetchWithAuthRetry(`${API_BASE}/payments`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(friendlyApiError(errorData.detail) ?? "Payment processing failed");
  }
  return res.json();
}

export async function getPayment(bookingId: number): Promise<PaymentResponse> {
  const res = await fetchWithAuthRetry(`${API_BASE}/payments/${bookingId}`);
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(friendlyApiError(errorData.detail) ?? "Payment record not found");
  }
  return res.json();
}

export async function fetchDefects(): Promise<import("./types").DefectSummary[]> {
  const res = await fetch(`${API_BASE}/defects`);
  if (!res.ok) throw new Error("Failed to load defect catalog");
  return res.json();
}

export const QA_VALUE_SCHEMA_VERSION = 1;

// Static file published with the frontend build (frontend/public), not a
// backend endpoint, so it is resolved against Vite's BASE_URL, not API_BASE.
export async function fetchQaValueMetrics(options: ReadOptions = {}): Promise<QaValueMetrics> {
  let data: unknown;
  try {
    data = await request<unknown>("qa-value-metrics.json", {
      baseUrl: import.meta.env.BASE_URL,
      cache: "no-cache",
      signal: options.signal,
    });
  } catch (err) {
    if (err instanceof ApiError && err.kind === "http") {
      throw new ApiError("http", `Failed to load QA value metrics (HTTP ${err.status})`, { status: err.status });
    }
    if (err instanceof ApiError && err.kind === "parse") {
      // SPA hosts answer a missing static file with index.html (HTTP 200).
      throw new ApiError("parse", "QA value metrics file is missing or is not valid JSON", { status: err.status });
    }
    throw err;
  }
  const version = (data as { schema_version?: unknown } | null)?.schema_version;
  if (version !== QA_VALUE_SCHEMA_VERSION) {
    throw new Error(
      `Unsupported QA value metrics schema_version: expected ${QA_VALUE_SCHEMA_VERSION}, got ${String(version)}`,
    );
  }
  return data as QaValueMetrics;
}

export async function fetchAIProviders(): Promise<import("./types").AIProviderInfo> {
  const res = await fetch(`${API_BASE}/ai/providers`);
  if (!res.ok) throw new Error("Failed to fetch AI provider status");
  return res.json();
}

export async function queryRAG(
  query: string,
  documents?: string[]
): Promise<import("./types").RAGQueryResponse> {
  const res = await fetch(`${API_BASE}/ai/rag/query`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ question: query, query, documents }),
  });
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(friendlyApiError(errorData.detail) ?? "RAG query failed");
  }
  return res.json();
}

export async function runRCA(
  logs: string,
  component: string = "payments"
): Promise<import("./types").RCAResponse> {
  const res = await fetch(`${API_BASE}/ai/rca`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ error_message: logs, logs, component }),
  });
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(friendlyApiError(errorData.detail) ?? "RCA analysis failed");
  }
  return res.json();
}

export async function evaluateQualityGate(
  payload: Record<string, unknown>
): Promise<import("./types").QualityGateResponse> {
  const res = await fetch(`${API_BASE}/quality-gate/evaluate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(friendlyApiError(errorData.detail) ?? "Quality gate evaluation failed");
  }
  return res.json();
}

export async function fetchQualityGateRuns(
  limit: number = 10
): Promise<import("./types").QualityGateResponse[]> {
  const res = await fetch(`${API_BASE}/quality-gate/runs?limit=${limit}`);
  if (!res.ok) {
    return [];
  }
  return res.json();
}

export async function auditSecurityPayload(payload: {
  endpoint: string;
  payload: Record<string, unknown>;
  role?: string;
}): Promise<{
  run_id: string;
  status: string;
  report: {
    status: string;
    findings_count: number;
    findings: Array<{
      category: string;
      severity: string;
      description: string;
      location: string;
      remediation: string;
    }>;
    endpoint: string;
    pci_dss_compliant: boolean;
    sanitization_status: string;
  };
}> {
  const res = await fetch(`${API_BASE}/ai/security/audit`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(friendlyApiError(errorData.detail) ?? "Security audit failed");
  }
  return res.json();
}

export async function fetchQALayers(): Promise<{
  total_layers: number;
  total_tests: number;
  layers: Array<{
    id: string;
    name: string;
    path: string;
    test_count: number;
    description: string;
    layer_type: string;
  }>;
}> {
  const res = await fetch(`${API_BASE}/qa/layers`);
  if (!res.ok) throw new Error("Failed to load QA layers");
  return res.json();
}

export async function calculateRegressionImpact(payload: {
  changed_files?: string[];
  preset?: string;
}): Promise<{
  changed_files: string[];
  selected_test_files: string[];
  selected_tags: string[];
  pytest_command: string;
  playwright_command: string | null;
  reasoning: string[];
  test_count: number;
}> {
  const res = await fetch(`${API_BASE}/qa/regression/impact`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(friendlyApiError(errorData.detail) ?? "Regression impact calculation failed");
  }
  return res.json();
}

export async function executeTestRunner(payload: {
  layer?: string;
  tag?: string;
  files?: string[];
  policy_name?: string;
  evaluate_quality_gate?: boolean;
}): Promise<{
  total_tests: number;
  passed_tests: number;
  failed_tests: number;
  duration_ms: number;
  results: Array<{
    id: string;
    name: string;
    layer: string;
    status: string;
    duration_ms: number;
  }>;
  quality_gate?: {
    run_id: string;
    status: string;
    passed: boolean;
    policy_name: string;
    pass_rate: number;
    violations: string[];
  };
}> {
  const res = await fetch(`${API_BASE}/qa/test-runner/execute`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(friendlyApiError(errorData.detail) ?? "Test runner execution failed");
  }
  return res.json();
}

export async function generateReleaseReport(payload: Record<string, unknown>): Promise<{
  run_id: string;
  status: string;
  report_markdown: string;
  events: Array<{
    timestamp: string;
    event_type: string;
    description: string;
  }>;
}> {
  const res = await fetch(`${API_BASE}/qa/reporting/release-report`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(friendlyApiError(errorData.detail) ?? "Release report generation failed");
  }
  return res.json();
}

export async function selfHealSelector(payload: {
  broken_selector: string;
  dom_snippet: string;
  failure_message?: string;
  target_action?: string;
}): Promise<{
  run_id: string;
  status: string;
  recommendation: {
    original_selector: string;
    failure_message: string;
    healed_selector: string;
    selector_type: string;
    confidence_score: number;
    resilience_rating: string;
    diagnosis: string;
    justification: string;
    code_replacement: string;
    alternatives: string[];
  };
}> {
  const res = await fetch(`${API_BASE}/qa/self-heal/selector`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(friendlyApiError(errorData.detail) ?? "Self-healing selector failed");
  }
  return res.json();
}

export async function runStressTest(payload: {
  endpoint?: string;
  total_requests?: number;
  concurrency?: number;
}): Promise<{
  total_requests: number;
  successful_requests: number;
  failed_requests: number;
  duration_seconds: number;
  requests_per_second: number;
  p50_latency_ms: number;
  p90_latency_ms: number;
  p95_latency_ms: number;
  p99_latency_ms: number;
  min_latency_ms: number;
  max_latency_ms: number;
  avg_latency_ms: number;
  status_codes: Record<string, number>;
  error_summary: Record<string, number>;
}> {
  const res = await fetch(`${API_BASE}/qa/performance/stress-test`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(friendlyApiError(errorData.detail) ?? "Stress test benchmark failed");
  }
  return res.json();
}

export async function fetchAIProvidersStatus(): Promise<{
  active_provider: string;
  provider_abstraction_compliant: boolean;
  current_mode: string;
  providers: Record<
    string,
    {
      configured: boolean;
      role: string;
    }
  >;
}> {
  const res = await fetch(`${API_BASE}/qa/ai/providers/status`);
  if (!res.ok) throw new Error("Failed to load AI providers status");
  return res.json();
}

export interface CapabilityItem {
  id: string;
  domain: string;
  feature: string;
  layer: string;
  priority: string;
  test_type: string;
  description: string;
  preconditions: string;
  expected_result: string;
  automation_status: string;
  production_safe: boolean;
  evidence_requirement: string;
  source_test: string;
  current_status: string;
}

export interface CatalogResponse {
  total: number;
  page: number;
  limit: number;
  total_pages: number;
  capabilities: CapabilityItem[];
}

export interface CatalogSummary {
  total_capabilities: number;
  by_domain: Record<string, number>;
  by_layer: Record<string, number>;
  by_priority: Record<string, number>;
  active_domain: string;
}

export interface EvidenceRecord {
  test_id: string;
  domain: string;
  feature: string;
  layer: string;
  status: string;
  expected: string;
  actual: string;
  duration: number;
  environment: string;
  timestamp: string;
  agent: string;
  evidence: string;
  failure_reason?: string | null;
  defect_id?: string | null;
  commit_sha?: string | null;
}

export interface EvidenceLatestResponse {
  run_id: string;
  total_tests: number;
  passed_tests: number;
  failed_tests: number;
  skipped_tests: number;
  pass_rate: number;
  total_duration_sec: number;
  timestamp: string;
  environment: string;
  commit_sha: string;
  filtered_count: number;
  records: EvidenceRecord[];
}

export async function fetchQACatalog(params?: {
  domain?: string;
  layer?: string;
  priority?: string;
  search?: string;
  page?: number;
  limit?: number;
}): Promise<CatalogResponse> {
  const query = new URLSearchParams();
  if (params?.domain) query.set("domain", params.domain);
  if (params?.layer) query.set("layer", params.layer);
  if (params?.priority) query.set("priority", params.priority);
  if (params?.search) query.set("search", params.search);
  if (params?.page) query.set("page", String(params.page));
  if (params?.limit) query.set("limit", String(params.limit));

  const res = await fetch(`${API_BASE}/qa/catalog?${query.toString()}`);
  if (!res.ok) throw new Error("Failed to fetch capability catalog");
  return res.json();
}

export async function fetchQACatalogSummary(): Promise<CatalogSummary> {
  const res = await fetch(`${API_BASE}/qa/catalog/summary`);
  if (!res.ok) throw new Error("Failed to fetch capability catalog summary");
  return res.json();
}

export async function fetchQAEvidenceLatest(params?: {
  limit?: number;
  domain?: string;
  status?: string;
  layer?: string;
}): Promise<EvidenceLatestResponse> {
  const query = new URLSearchParams();
  if (params?.limit) query.set("limit", String(params.limit));
  if (params?.domain) query.set("domain", params.domain);
  if (params?.status) query.set("status", params.status);
  if (params?.layer) query.set("layer", params.layer);

  const res = await fetch(`${API_BASE}/qa/evidence/latest?${query.toString()}`);
  if (!res.ok) throw new Error("Failed to fetch latest QA evidence");
  return res.json();
}

export interface OrchestratorPhase {
  phase_name: string;
  status: string;
  duration_ms: number;
  details?: Record<string, unknown>;
}

export interface OrchestratorReport {
  run_id: string;
  overall_status: string;
  total_duration_sec: number;
  total_capabilities: number;
  executed_tests: number;
  passed_tests: number;
  failed_tests: number;
  security_status: string;
  quality_gate_status: string;
  defects_found: number;
  defects_fixed: number;
  phases: OrchestratorPhase[];
}

export async function triggerOrchestratorRun(payload: {
  policy_name?: string;
  filter_domain?: string;
  target_defect?: string;
  include_ui?: boolean;
}): Promise<OrchestratorReport> {
  const res = await fetch(`${API_BASE}/qa/orchestrator/run`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(friendlyApiError(err.detail) ?? "Failed to trigger orchestrator run");
  }
  return res.json();
}

// ============================================================================
// Phase 1B: Healthcare Clinical REST APIs
// ============================================================================

/** Optional cancellation for reads that a view may supersede or abandon. */
export type ReadOptions = { signal?: AbortSignal };

function defectHeaders(simulateDefect?: string, userRole?: string): Record<string, string> {
  const headers: Record<string, string> = {};
  if (simulateDefect) headers["X-Simulate-Defect"] = simulateDefect;
  if (userRole) headers["X-User-Role"] = userRole;
  return headers;
}

export function fetchHealthcarePatients(options: ReadOptions = {}): Promise<HealthcarePatient[]> {
  return request<HealthcarePatient[]>("/healthcare/patients", {
    auth: "required",
    signal: options.signal,
    errorMessage: "Failed to fetch healthcare patients",
  });
}

export function createHealthcarePatient(
  patientData: Record<string, unknown>,
  simulateDefect?: string
): Promise<HealthcarePatient> {
  return request<HealthcarePatient>("/healthcare/patients", {
    method: "POST",
    auth: "required",
    headers: defectHeaders(simulateDefect),
    json: patientData,
    errorMessage: "Failed to create patient",
  });
}

export function fetchHealthcarePractitioners(options: ReadOptions = {}): Promise<HealthcarePractitioner[]> {
  return request<HealthcarePractitioner[]>("/healthcare/practitioners", {
    signal: options.signal,
    errorMessage: "Failed to fetch practitioners",
  });
}

export function recordHealthcareObservation(
  observationData: Record<string, unknown>
): Promise<HealthcareObservation> {
  return request<HealthcareObservation>("/healthcare/observations", {
    method: "POST",
    auth: "required",
    json: observationData,
    errorMessage: "Failed to record observation",
  });
}

export function fetchHealthcareObservations(
  patientId?: string,
  options: ReadOptions = {}
): Promise<HealthcareObservation[]> {
  const query = patientId ? `?patient_id=${encodeURIComponent(patientId)}` : "";
  return request<HealthcareObservation[]>(`/healthcare/observations${query}`, {
    auth: "required",
    signal: options.signal,
    errorMessage: "Failed to fetch observations",
  });
}

export function scheduleHealthcareAppointment(
  appointmentData: Record<string, unknown>,
  simulateDefect?: string
): Promise<HealthcareAppointment> {
  return request<HealthcareAppointment>("/healthcare/appointments", {
    method: "POST",
    auth: "required",
    headers: defectHeaders(simulateDefect),
    json: appointmentData,
    errorMessage: "Failed to schedule appointment",
  });
}

export function fetchHealthcareAppointments(options: ReadOptions = {}): Promise<HealthcareAppointment[]> {
  return request<HealthcareAppointment[]>("/healthcare/appointments", {
    auth: "required",
    signal: options.signal,
    errorMessage: "Failed to fetch appointments",
  });
}

export function calculatePediatricDosage(
  payload: PediatricDosageRequest,
  simulateDefect?: string
): Promise<PediatricDosageResponse> {
  return request<PediatricDosageResponse>("/healthcare/dosage/calculate", {
    method: "POST",
    headers: defectHeaders(simulateDefect),
    json: payload,
    errorMessage: "Dosage calculation failed",
  });
}

// ============================================================================
// Phase 1B: FinTech & Digital Banking REST APIs
// ============================================================================

export function fetchFintechAccounts(options: ReadOptions = {}): Promise<BankAccount[]> {
  return request<BankAccount[]>("/fintech/accounts", {
    auth: "required",
    signal: options.signal,
    errorMessage: "Failed to fetch fintech accounts",
  });
}

export function createFintechAccount(account: BankAccount): Promise<BankAccount> {
  return request<BankAccount>("/fintech/accounts", {
    method: "POST",
    auth: "required",
    json: account,
    errorMessage: "Failed to create fintech account",
  });
}

export function fetchFintechTransactions(accountId: string, options: ReadOptions = {}): Promise<LedgerTransaction[]> {
  return request<LedgerTransaction[]>(`/fintech/transactions/${encodeURIComponent(accountId)}`, {
    auth: "required",
    signal: options.signal,
    errorMessage: "Failed to fetch account transactions",
  });
}

export function executeFintechTransfer(
  payload: {
    source_account_id: string;
    destination_account_id: string;
    amount: number;
  },
  simulateDefect?: string
): Promise<LedgerTransaction> {
  return request<LedgerTransaction>("/fintech/transfers", {
    method: "POST",
    auth: "required",
    headers: defectHeaders(simulateDefect),
    json: payload,
    errorMessage: "Transfer execution failed",
  });
}

export function submitFintechSwiftTransfer(
  payload: ISO20022CreditTransfer
): Promise<Record<string, unknown>> {
  return request<Record<string, unknown>>("/fintech/transfers/swift", {
    method: "POST",
    auth: "required",
    json: payload,
    errorMessage: "SWIFT transfer failed",
  });
}

function kycErrorMessage(detail: unknown): string | undefined {
  if (Array.isArray(detail)) {
    return detail
      .map((issue: { loc?: unknown[]; msg?: string }) =>
        `${Array.isArray(issue?.loc) ? issue.loc.join(".") : "KYC"}: ${issue?.msg ?? "Invalid value"}`
      )
      .join("; ");
  }
  return typeof detail === "string" ? detail : undefined;
}

export function verifyFintechKYC(
  payload: KYCVerificationRequest
): Promise<KYCVerificationResponse> {
  return request<KYCVerificationResponse>("/fintech/kyc/verify", {
    method: "POST",
    json: payload,
    formatDetail: kycErrorMessage,
    errorMessage: "KYC verification failed",
  });
}

export function evaluateFintechFraud(
  payload: FraudEvaluationRequest,
  simulateDefect?: string
): Promise<FraudEvaluationResponse> {
  return request<FraudEvaluationResponse>("/fintech/fraud/evaluate", {
    method: "POST",
    headers: defectHeaders(simulateDefect),
    json: payload,
    errorMessage: "Fraud evaluation failed",
  });
}

// ============================================================================
// Phase 1B: E-Commerce Retail REST APIs
// ============================================================================

export function fetchEcommerceProducts(
  category?: string,
  inStockOnly = false,
  options: ReadOptions = {}
): Promise<EcommerceProduct[]> {
  let path = `/ecommerce/products?in_stock_only=${inStockOnly}`;
  if (category) path += `&category=${encodeURIComponent(category)}`;
  return request<EcommerceProduct[]>(path, {
    signal: options.signal,
    errorMessage: "Failed to fetch products",
  });
}

export function validateEcommerceCart(
  payload: {
    items: CartItem[];
    shipping_tier?: string;
    promo_code?: string;
  },
  simulateDefect?: string
): Promise<CartValidationResult> {
  return request<CartValidationResult>("/ecommerce/cart/validate", {
    method: "POST",
    headers: defectHeaders(simulateDefect),
    json: payload,
    errorMessage: "Cart validation failed",
  });
}

function checkoutErrorMessage(detail: unknown): string | undefined {
  if (detail === PUBLIC_DEMO_BLOCKED_DETAIL) return PUBLIC_DEMO_FRIENDLY_MESSAGE;
  if (Array.isArray(detail)) {
    return detail
      .map((d: Record<string, unknown>) => (typeof d?.msg === "string" ? d.msg : JSON.stringify(d)))
      .join(", ");
  }
  if (detail && typeof detail === "object") return JSON.stringify(detail);
  return typeof detail === "string" ? detail : undefined;
}

export function processEcommerceCheckout(
  payload: {
    cart_id?: string;
    customer_id: string;
    customer_email: string;
    items: CartItem[];
    shipping_tier: string;
    shipping_address: Record<string, string>;
    payment_method?: string;
    promo_code?: string;
    client_asserted_total?: number;
  },
  simulateDefect?: string
): Promise<{
  order_id: string;
  status: string;
  total_amount: number;
  payment_authorized: boolean;
  defect_injected?: string;
}> {
  return request("/ecommerce/checkout", {
    method: "POST",
    auth: "required",
    headers: defectHeaders(simulateDefect),
    json: payload,
    formatDetail: checkoutErrorMessage,
    errorMessage: "Checkout failed",
  });
}

export function fetchEcommerceOrders(options: ReadOptions = {}): Promise<EcommerceOrder[]> {
  return request<EcommerceOrder[]>("/ecommerce/orders", {
    auth: "required",
    signal: options.signal,
    errorMessage: "Failed to fetch orders",
  });
}

export function updateEcommerceOrderStatus(
  orderId: string,
  status: string,
  simulateDefect?: string
): Promise<{ order_id: string; previous_status: string; new_status: string; state_desync_injected?: boolean }> {
  return request(`/ecommerce/orders/${encodeURIComponent(orderId)}/status`, {
    method: "PUT",
    auth: "required",
    headers: defectHeaders(simulateDefect),
    json: { status },
    errorMessage: "Failed to update order status",
  });
}

export function processEcommerceRefund(
  payload: {
    return_id: string;
    order_id: string;
    sku?: string;
    quantity?: number;
    reason?: string;
    amount: number;
  },
  simulateDefect?: string
): Promise<RefundDisbursement> {
  return request<RefundDisbursement>("/ecommerce/refunds", {
    method: "POST",
    auth: "required",
    headers: defectHeaders(simulateDefect),
    json: payload,
    errorMessage: "Refund processing failed",
  });
}

// ============================================================================
// Phase 1B: Telecom / 5G Mobile & BSS REST APIs
// ============================================================================

export function fetchTelecomPlans(options: ReadOptions = {}): Promise<TelecomPlan[]> {
  return request<TelecomPlan[]>("/telecom/plans", {
    signal: options.signal,
    errorMessage: "Failed to load telecom plans",
  });
}

export function createTelecomSubscriber(subscriber: TelecomSubscriber): Promise<TelecomSubscriber> {
  return request<TelecomSubscriber>("/telecom/subscribers", {
    method: "POST",
    auth: "required",
    json: subscriber,
    errorMessage: "Failed to provision subscriber",
  });
}

export function fetchTelecomSubscriber(
  msisdn: string,
  simulateDefect?: string,
  options: ReadOptions = {}
): Promise<TelecomSubscriber> {
  return request<TelecomSubscriber>(`/telecom/subscribers/${encodeURIComponent(msisdn)}`, {
    auth: "required",
    headers: defectHeaders(simulateDefect),
    signal: options.signal,
    errorMessage: `Failed to fetch subscriber ${msisdn}`,
  });
}

export function fetchTelecomSubscriberCDRs(msisdn: string, options: ReadOptions = {}): Promise<CallDetailRecord[]> {
  return request<CallDetailRecord[]>(`/telecom/subscribers/${encodeURIComponent(msisdn)}/cdrs`, {
    auth: "required",
    signal: options.signal,
    errorMessage: "Failed to fetch subscriber CDRs",
  });
}

export function updateTelecomSubscriberStatus(
  msisdn: string,
  targetStatus: string,
  simulateDefect?: string
): Promise<TelecomSubscriber> {
  return request<TelecomSubscriber>(`/telecom/subscribers/${encodeURIComponent(msisdn)}/status`, {
    method: "POST",
    auth: "required",
    headers: defectHeaders(simulateDefect),
    json: { target_status: targetStatus },
    errorMessage: "Failed to transition subscriber status",
  });
}

export function executeTelecomSimSwap(
  msisdn: string,
  payload: { new_iccid: string; new_imsi: string },
  simulateDefect?: string
): Promise<{
  status: string;
  new_iccid?: string;
  old_iccid_deactivated?: boolean;
  twin_sim_active?: boolean;
}> {
  return request(`/telecom/subscribers/${encodeURIComponent(msisdn)}/sim-swap`, {
    method: "POST",
    auth: "required",
    headers: defectHeaders(simulateDefect),
    json: payload,
    errorMessage: "SIM swap execution failed",
  });
}

export function rateTelecomCDR(
  cdr: CallDetailRecord,
  simulateDefect?: string
): Promise<RateCDRResponse> {
  return request<RateCDRResponse>("/telecom/cdr/rate", {
    method: "POST",
    auth: "required",
    headers: defectHeaders(simulateDefect),
    json: { cdr },
    errorMessage: "CDR rating failed",
  });
}
// ============================================================================
// OBJECTIVES 2 & 3: QA CAPABILITY, TEST EVIDENCE & RUN EXPLORER APIS
// ============================================================================

export interface QACapability {
  capability_id: string;
  name: string;
  domain: string;
  layer: string;
  feature?: string;
  priority: string;
  status: string;
  source_test?: string;
  description?: string;
  latest_run?: string;
  latest_execution_timestamp?: string;
  duration_ms?: number;
  evidence_available?: boolean;
}

export interface QAAssertionEvidence {
  name: string;
  expected: string;
  actual: string;
  status: "PASS" | "FAIL";
}

export interface QATestEvidence {
  test_name: string;
  capability_id: string;
  test_id: string;
  domain: string;
  layer: string;
  feature?: string;
  priority?: string;
  source_file: string;
  source_test_function: string;
  run_id: string;
  execution_id: string;
  start_time: string;
  end_time: string;
  duration_ms: number;
  duration_formatted: string;
  status: string;
  assertions: QAAssertionEvidence[];
  http_method: string;
  endpoint: string;
  request_summary: string;
  response_status: number;
  response_validation: string;
  expected_result: string;
  actual_result: string;
  defect_association: string;
  environment: string;
  commit_sha: string;
  evidence_artifact_ref: string;
  ui_evidence?: {
    browser?: string;
    viewport?: string;
    page?: string;
    action_sequence?: string[];
    assertion_sequence?: string[];
    screenshot_ref?: string;
  };
  security_evidence?: {
    probe?: string;
    expected_behavior?: string;
    actual_result?: string;
    vulnerability_status?: string;
  };
  database_evidence?: {
    target?: string;
    invariant?: string;
    expected?: string;
    actual?: string;
    result?: string;
  };
}

export interface QATestItem {
  capability_id: string;
  test_id: string;
  test_name: string;
  domain: string;
  layer: string;
  feature: string;
  priority: string;
  status: string;
  source_test: string;
  duration_ms: number;
  duration_formatted: string;
  run_id: string;
  execution_timestamp: string;
  evidence_available: boolean;
}

export interface QATestListResponse {
  total: number;
  passed: number;
  failed: number;
  skipped: number;
  blocked: number;
  items: QATestItem[];
  evidence_freshness?: {
    status: "CURRENT_REVISION" | "HISTORICAL_REVISION" | "UNKNOWN" | string;
    snapshot_commit_sha?: string | null;
    serving_commit_sha?: string | null;
    snapshot_timestamp?: string | null;
    message: string;
  };
}

export interface QARunSummary {
  run_id: string;
  transaction_id: string;
  execution_id: string;
  commit_sha: string;
  branch: string;
  environment: string;
  start_time: string;
  end_time: string;
  duration_seconds: number;
  duration_formatted: string;
  overall_status: string;
  total_capabilities: number;
  total_tests: number;
  passed: number;
  failed: number;
  skipped: number;
  blocked: number;
  pass_rate: number;
  domains_executed: string[];
  layers_executed: string[];
  quality_gate_result: string;
  evidence_status: string;
  domain_breakdown?: Record<string, { total: number; passed: number; failed: number }>;
  layer_breakdown?: Record<string, { total: number; passed: number; failed: number }>;
}


/** Keeps a stable, searchable prefix and appends the server's own detail. */
function withContext(context: string): (detail: unknown) => string | undefined {
  return (detail) => {
    const message = friendlyApiError(detail);
    return message ? `${context}: ${message}` : undefined;
  };
}

type QAListParams = {
  domain?: string;
  layer?: string;
  status?: string;
  search?: string;
  limit?: number;
  page?: number;
};

function qaListQuery(params?: QAListParams): string {
  const query = new URLSearchParams();
  if (params?.domain) query.set("domain", params.domain);
  if (params?.layer) query.set("layer", params.layer);
  if (params?.status) query.set("status", params.status);
  if (params?.search) query.set("search", params.search);
  if (params?.limit !== undefined) query.set("limit", String(params.limit));
  if (params?.page !== undefined) query.set("page", String(params.page));
  return query.toString();
}

export function fetchQACapabilityDetails(
  capabilityId: string,
  options: ReadOptions = {}
): Promise<QACapability & { execution_history?: Array<{ run_id: string; status: string; timestamp: string }> }> {
  return request(`/qa/capabilities/${encodeURIComponent(capabilityId)}`, {
    signal: options.signal,
    errorMessage: `Capability not found: ${capabilityId}`,
    formatDetail: withContext(`Capability not found: ${capabilityId}`),
  });
}

export function fetchQATests(params?: QAListParams, options: ReadOptions = {}): Promise<QATestListResponse> {
  return request<QATestListResponse>(`/qa/tests?${qaListQuery(params)}`, {
    signal: options.signal,
    errorMessage: "Failed to fetch QA tests",
    formatDetail: withContext("Failed to fetch QA tests"),
  });
}

export function fetchQATestDetails(testId: string, options: ReadOptions = {}): Promise<QATestEvidence> {
  return request<QATestEvidence>(`/qa/tests/${encodeURIComponent(testId)}`, {
    signal: options.signal,
    errorMessage: `Test evidence not found: ${testId}`,
    formatDetail: withContext(`Test evidence not found: ${testId}`),
  });
}

export function fetchQARuns(
  page: number = 1,
  limit: number = 20,
  options: ReadOptions = {}
): Promise<{ total: number; runs: QARunSummary[] }> {
  return request(`/qa/runs?page=${page}&limit=${limit}`, {
    signal: options.signal,
    errorMessage: "Failed to fetch QA runs",
    formatDetail: withContext("Failed to fetch QA runs"),
  });
}

export function fetchQARunDetails(runId: string, options: ReadOptions = {}): Promise<QARunSummary> {
  return request<QARunSummary>(`/qa/runs/${encodeURIComponent(runId)}`, {
    signal: options.signal,
    errorMessage: `Run not found: ${runId}`,
    formatDetail: withContext(`Run not found: ${runId}`),
  });
}

export function fetchQARunTests(
  runId: string,
  params?: QAListParams,
  options: ReadOptions = {}
): Promise<QATestListResponse> {
  return request<QATestListResponse>(`/qa/runs/${encodeURIComponent(runId)}/tests?${qaListQuery(params)}`, {
    signal: options.signal,
    errorMessage: "Failed to fetch run tests",
    formatDetail: withContext("Failed to fetch run tests"),
  });
}
