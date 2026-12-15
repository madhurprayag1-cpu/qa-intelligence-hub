// Hand-written shapes from types.ts are used only where the backend's OpenAPI
// contract does not type the body yet (ApiResponseOr falls back to them), or
// where views still hold them; those are listed in ContractChecks at the end of
// this file. Everything else comes from the generated contract
// (apiContract.ts), so a backend rename breaks `npm run build`.
import type {
  AIProviderInfo,
  Airport,
  BankAccount as BankAccountInput,
  Booking,
  CartValidationResult,
  Flight,
  FraudEvaluationResponse,
  HealthStatus,
  HealthcareAppointment,
  HealthcareObservation,
  HealthcarePatient,
  HealthcarePractitioner,
  ISO20022CreditTransfer,
  LedgerTransaction,
  QaValueMetrics,
  QualityGateResponse,
  RAGQueryResponse,
  RCAResponse,
  RefundDisbursement,
  TelecomSubscriber,
} from "./types";
import type {
  ApiRequestBody,
  ApiRequestBodyOr,
  ApiResponse,
  ApiResponseOr,
  ApiSchema,
  AssertContract,
  ContractMismatch,
  WithDefaults,
} from "./apiContract";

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

/**
 * Reads a successful JSON body. The type is the caller's statement of the
 * backend contract (generated from OpenAPI), not a runtime check.
 */
async function readJson<T>(res: Response): Promise<T> {
  return (await res.json()) as T;
}

/** FastAPI's `detail` from an error body, or undefined when there is none. */
async function errorDetail(res: Response): Promise<unknown> {
  const body: unknown = await res.json().catch(() => undefined);
  return typeof body === "object" && body !== null && "detail" in body ? body.detail : undefined;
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

/** The signed-in user, as /auth/login and /auth/demo-session return it. */
export type DemoUser = ApiSchema<"User">;

type TokenResponse = ApiResponse<"/auth/demo-session", "post">;
type LoginResponse = ApiResponse<"/auth/login", "post">;

export async function login(email: string, password: string): Promise<DemoUser> {
  const response = await fetch(`${API_BASE}/auth/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password }),
  });
  if (!response.ok) throw new Error(friendlyApiError(await errorDetail(response)) ?? "Login failed");
  const data = await readJson<LoginResponse>(response);
  accessToken = data.access_token;
  if (typeof window !== "undefined") {
    window.localStorage.setItem("qa_auth_token", data.access_token);
  }
  return data.user;
}

export async function getDemoSession(): Promise<TokenResponse> {
  const response = await fetch(`${API_BASE}/auth/demo-session`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
  });
  if (!response.ok) throw new Error(friendlyApiError(await errorDetail(response)) ?? "Failed to acquire demo session");
  const data = await readJson<TokenResponse>(response);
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

/** Email of the seeded demo QA engineer; the sign-in form pre-fills it (never a password). */
export const DEMO_QA_ENGINEER_EMAIL = "qa@qahub.io";

/**
 * True when a staff-only action (roadmap P1-6) was refused because the session
 * is missing or lacks the role: 401, or 403 other than the read-only public
 * demo block, which no sign-in can lift.
 */
export function isStaffAuthError(err: unknown): err is ApiError {
  if (!(err instanceof ApiError) || err.kind !== "http") return false;
  if (err.status === 401) return true;
  return err.status === 403 && err.detail !== PUBLIC_DEMO_BLOCKED_DETAIL;
}

/** Plain-language reason shown when a staff action is refused for the current session. */
export function staffSignInMessage(action: string, status: number | undefined): string {
  return status === 401
    ? `${action} needs a signed-in QA engineer. Sign in to continue.`
    : `${action} is a QA staff action. The demo session is a passenger, so the server refused it (403). Sign in as a QA engineer to run it.`;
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
    const detail = await errorDetail(res);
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

// /health has no response_model yet: hand-written fallback.
export async function fetchHealth(): Promise<ApiResponseOr<"/health", "get", HealthStatus>> {
  const res = await fetch(`${API_BASE}/health`);
  if (!res.ok) throw new Error("Health check failed");
  return readJson(res);
}

// /airports has no response_model yet: hand-written fallback.
export async function fetchAirports(): Promise<ApiResponseOr<"/airports", "get", Airport[]>> {
  const res = await fetch(`${API_BASE}/airports`);
  if (!res.ok) throw new Error("Failed to load airports");
  return readJson(res);
}

export async function searchFlights(
  origin: string,
  destination: string,
  travelDate?: string
  // /search/flights has no response_model yet: hand-written fallback.
): Promise<ApiResponseOr<"/search/flights", "get", Flight[]>> {
  let url = `${API_BASE}/search/flights?origin=${encodeURIComponent(
    origin
  )}&destination=${encodeURIComponent(destination)}`;
  if (travelDate) {
    url += `&travel_date=${encodeURIComponent(travelDate)}`;
  }
  const response = await fetch(url);
  if (!response.ok) {
    throw new Error(friendlyApiError(await errorDetail(response)) ?? "Flight search failed");
  }
  return readJson(response);
}

export async function createBooking(
  payload: WithDefaults<ApiRequestBody<"/bookings", "post">, "payment_method">
  // Booking (types.ts) is checked against BookingResponse in ContractChecks.
): Promise<Booking> {
  const res = await fetchWithAuthRetry(`${API_BASE}/bookings`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    throw new Error(friendlyApiError(await errorDetail(res)) ?? "Booking creation failed");
  }
  return readJson(res);
}

// GET /bookings/{booking_id} has no response_model yet: hand-written fallback.
export async function getBookingById(bookingId: number): Promise<ApiResponseOr<"/bookings/{booking_id}", "get", Booking>> {
  const res = await fetchWithAuthRetry(`${API_BASE}/bookings/${bookingId}`);
  if (!res.ok) {
    throw new Error(friendlyApiError(await errorDetail(res)) ?? "Booking not found");
  }
  return readJson(res);
}

export async function getBookingByReference(
  reference: string
  // Booking (types.ts) is checked against BookingResponse in ContractChecks.
): Promise<Booking> {
  const res = await fetchWithAuthRetry(
    `${API_BASE}/bookings/reference/${encodeURIComponent(reference)}`
  );
  if (!res.ok) {
    throw new Error(friendlyApiError(await errorDetail(res)) ?? "Booking reference not found");
  }
  return readJson(res);
}

export async function cancelBooking(
  bookingId: number
): Promise<ApiResponse<"/bookings/{booking_id}/cancel", "post">> {
  const res = await fetchWithAuthRetry(`${API_BASE}/bookings/${bookingId}/cancel`, {
    method: "POST",
  });
  if (!res.ok) {
    throw new Error(friendlyApiError(await errorDetail(res)) ?? "Booking cancellation failed");
  }
  return readJson(res);
}

export async function processPayment(
  payload: WithDefaults<ApiRequestBody<"/payments", "post">, "three_ds_result">
): Promise<ApiResponse<"/payments", "post">> {
  const res = await fetchWithAuthRetry(`${API_BASE}/payments`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    throw new Error(friendlyApiError(await errorDetail(res)) ?? "Payment processing failed");
  }
  return readJson(res);
}

export async function getPayment(bookingId: number): Promise<ApiResponse<"/payments/{booking_id}", "get">> {
  const res = await fetchWithAuthRetry(`${API_BASE}/payments/${bookingId}`);
  if (!res.ok) {
    throw new Error(friendlyApiError(await errorDetail(res)) ?? "Payment record not found");
  }
  return readJson(res);
}

export async function fetchDefects(): Promise<ApiResponse<"/defects", "get">> {
  const res = await fetch(`${API_BASE}/defects`);
  if (!res.ok) throw new Error("Failed to load defect catalog");
  return readJson(res);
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

// /ai/providers has no response_model yet: hand-written fallback.
export async function fetchAIProviders(): Promise<ApiResponseOr<"/ai/providers", "get", AIProviderInfo>> {
  const res = await fetch(`${API_BASE}/ai/providers`);
  if (!res.ok) throw new Error("Failed to fetch AI provider status");
  return readJson(res);
}

export async function queryRAG(
  query: string
  // /ai/rag/query has no response_model yet: hand-written fallback.
): Promise<ApiResponseOr<"/ai/rag/query", "post", RAGQueryResponse>> {
  // Exactly RAGQueryRequest: no fields the backend does not define.
  const body: WithDefaults<ApiRequestBody<"/ai/rag/query", "post">, "k" | "min_score"> = { question: query, query };
  const res = await fetch(`${API_BASE}/ai/rag/query`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    throw new Error(friendlyApiError(await errorDetail(res)) ?? "RAG query failed");
  }
  return readJson(res);
}

export async function runRCA(
  logs: string,
  component: string = "payments"
  // /ai/rca has no response_model yet: hand-written fallback.
): Promise<ApiResponseOr<"/ai/rca", "post", RCAResponse>> {
  const body = { error_message: logs, logs, component } satisfies ApiRequestBody<"/ai/rca", "post">;
  const res = await fetch(`${API_BASE}/ai/rca`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    throw new Error(friendlyApiError(await errorDetail(res)) ?? "RCA analysis failed");
  }
  return readJson(res);
}

export function evaluateQualityGate(
  payload: Partial<ApiRequestBody<"/quality-gate/evaluate", "post">>
  // QualityGateResponse (types.ts) is checked against the contract in ContractChecks.
): Promise<QualityGateResponse> {
  // Staff-only route (roadmap P1-6): sends the session token; a 401/403 is an
  // ApiError that the view turns into the QA engineer sign-in prompt.
  return request("/quality-gate/evaluate", {
    method: "POST",
    auth: "required",
    json: payload,
    errorMessage: "Quality gate evaluation failed",
  });
}

export async function fetchQualityGateRuns(
  limit: number = 10
  // QualityGateResponse (types.ts) is checked against the contract in ContractChecks.
): Promise<QualityGateResponse[]> {
  const res = await fetch(`${API_BASE}/quality-gate/runs?limit=${limit}`);
  if (!res.ok) {
    return [];
  }
  return readJson(res);
}

// /ai/security/audit has no response_model yet: hand-written fallback.
export type SecurityAuditResponse = {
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
};

export function auditSecurityPayload(
  payload: WithDefaults<ApiRequestBody<"/ai/security/audit", "post">, "method" | "role">
): Promise<ApiResponseOr<"/ai/security/audit", "post", SecurityAuditResponse>> {
  // Staff-only route (roadmap P1-6): sends the session token; a 401/403 is an
  // ApiError that the view turns into the QA engineer sign-in prompt.
  return request("/ai/security/audit", {
    method: "POST",
    auth: "required",
    json: payload,
    errorMessage: "Security audit failed",
  });
}

// /qa/layers has no response_model yet: hand-written fallback.
export type QALayersResponse = {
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
};

export async function fetchQALayers(): Promise<ApiResponseOr<"/qa/layers", "get", QALayersResponse>> {
  const res = await fetch(`${API_BASE}/qa/layers`);
  if (!res.ok) throw new Error("Failed to load QA layers");
  return readJson(res);
}

// /qa/regression/impact has no response_model yet: hand-written fallback.
export type RegressionImpactResponse = {
  changed_files: string[];
  selected_test_files: string[];
  selected_tags: string[];
  pytest_command: string;
  playwright_command: string | null;
  reasoning: string[];
  test_count: number;
};

export async function calculateRegressionImpact(
  payload: ApiRequestBody<"/qa/regression/impact", "post">
): Promise<ApiResponseOr<"/qa/regression/impact", "post", RegressionImpactResponse>> {
  const res = await fetch(`${API_BASE}/qa/regression/impact`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    throw new Error(friendlyApiError(await errorDetail(res)) ?? "Regression impact calculation failed");
  }
  return readJson(res);
}

/** quality_gate is a free-form object in the contract; this is the shape the UI reads. */
export type TestRunnerQualityGate = {
  run_id: string;
  status: string;
  passed: boolean;
  policy_name: string;
  pass_rate: number;
  violations: string[];
};

export type TestRunnerResponse = Omit<ApiResponse<"/qa/test-runner/execute", "post">, "quality_gate"> & {
  quality_gate?: TestRunnerQualityGate;
};

export function executeTestRunner(
  payload: WithDefaults<ApiRequestBody<"/qa/test-runner/execute", "post">, "evaluate_quality_gate" | "policy_name">
): Promise<TestRunnerResponse> {
  // Staff-only route (roadmap P1-6): sends the session token; a 401/403 is an
  // ApiError that the view turns into the QA engineer sign-in prompt.
  return request("/qa/test-runner/execute", {
    method: "POST",
    auth: "required",
    json: payload,
    errorMessage: "Test runner execution failed",
  });
}

// /qa/reporting/release-report has no response_model yet: hand-written fallback.
export type ReleaseReportResponse = {
  run_id: string;
  status: string;
  report_markdown: string;
  events: Array<{
    timestamp: string;
    event_type: string;
    description: string;
  }>;
};

export async function generateReleaseReport(
  payload: Partial<ApiRequestBody<"/qa/reporting/release-report", "post">>
): Promise<ApiResponseOr<"/qa/reporting/release-report", "post", ReleaseReportResponse>> {
  const res = await fetch(`${API_BASE}/qa/reporting/release-report`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    throw new Error(friendlyApiError(await errorDetail(res)) ?? "Release report generation failed");
  }
  return readJson(res);
}

// /qa/self-heal/selector has no response_model yet: hand-written fallback.
export type SelfHealSelectorResponse = {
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
};

export async function selfHealSelector(
  payload: WithDefaults<ApiRequestBody<"/qa/self-heal/selector", "post">, "failure_message" | "target_action">
): Promise<ApiResponseOr<"/qa/self-heal/selector", "post", SelfHealSelectorResponse>> {
  const res = await fetch(`${API_BASE}/qa/self-heal/selector`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    throw new Error(friendlyApiError(await errorDetail(res)) ?? "Self-healing selector failed");
  }
  return readJson(res);
}

// /qa/performance/stress-test has no response_model yet: hand-written fallback.
export type StressTestResponse = {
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
};

export function runStressTest(
  payload: Partial<ApiRequestBody<"/qa/performance/stress-test", "post">>
): Promise<ApiResponseOr<"/qa/performance/stress-test", "post", StressTestResponse>> {
  // Staff-only route (roadmap P1-6): sends the session token; a 401/403 is an
  // ApiError that the view turns into the QA engineer sign-in prompt.
  return request("/qa/performance/stress-test", {
    method: "POST",
    auth: "required",
    json: payload,
    errorMessage: "Stress test benchmark failed",
  });
}

// /qa/ai/providers/status has no response_model yet: hand-written fallback.
export type AIProvidersStatusResponse = {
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
};

export async function fetchAIProvidersStatus(): Promise<
  ApiResponseOr<"/qa/ai/providers/status", "get", AIProvidersStatusResponse>
> {
  const res = await fetch(`${API_BASE}/qa/ai/providers/status`);
  if (!res.ok) throw new Error("Failed to load AI providers status");
  return readJson(res);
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
  // The /qa/* explorer routes have no response_model yet: hand-written fallbacks.
}): Promise<ApiResponseOr<"/qa/catalog", "get", CatalogResponse>> {
  const query = new URLSearchParams();
  if (params?.domain) query.set("domain", params.domain);
  if (params?.layer) query.set("layer", params.layer);
  if (params?.priority) query.set("priority", params.priority);
  if (params?.search) query.set("search", params.search);
  if (params?.page) query.set("page", String(params.page));
  if (params?.limit) query.set("limit", String(params.limit));

  const res = await fetch(`${API_BASE}/qa/catalog?${query.toString()}`);
  if (!res.ok) throw new Error("Failed to fetch capability catalog");
  return readJson(res);
}

export async function fetchQACatalogSummary(): Promise<ApiResponseOr<"/qa/catalog/summary", "get", CatalogSummary>> {
  const res = await fetch(`${API_BASE}/qa/catalog/summary`);
  if (!res.ok) throw new Error("Failed to fetch capability catalog summary");
  return readJson(res);
}

export async function fetchQAEvidenceLatest(params?: {
  limit?: number;
  domain?: string;
  status?: string;
  layer?: string;
}): Promise<ApiResponseOr<"/qa/evidence/latest", "get", EvidenceLatestResponse>> {
  const query = new URLSearchParams();
  if (params?.limit) query.set("limit", String(params.limit));
  if (params?.domain) query.set("domain", params.domain);
  if (params?.status) query.set("status", params.status);
  if (params?.layer) query.set("layer", params.layer);

  const res = await fetch(`${API_BASE}/qa/evidence/latest?${query.toString()}`);
  if (!res.ok) throw new Error("Failed to fetch latest QA evidence");
  return readJson(res);
}

/** Latest committed live-LLM evaluation (GET /qa/llm-eval/latest); state "no_results" until one is committed. */
export type LlmEvalLatest = ApiResponse<"/qa/llm-eval/latest", "get">;

export function fetchLlmEvalLatest(options: { signal?: AbortSignal } = {}): Promise<LlmEvalLatest> {
  return request<LlmEvalLatest>("/qa/llm-eval/latest", {
    signal: options.signal,
    errorMessage: "Failed to load the live LLM evaluation results",
  });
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

export function triggerOrchestratorRun(
  payload: Partial<ApiRequestBody<"/qa/orchestrator/run", "post">>
): Promise<ApiResponseOr<"/qa/orchestrator/run", "post", OrchestratorReport>> {
  // Staff-only route (roadmap P1-6): sends the session token; a 401/403 is an
  // ApiError that the view turns into the QA engineer sign-in prompt.
  return request("/qa/orchestrator/run", {
    method: "POST",
    auth: "required",
    json: payload,
    errorMessage: "Failed to trigger orchestrator run",
  });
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

// Healthcare patients, practitioners, observations and appointments have no
// response_model yet: hand-written fallbacks until the backend types them.
type HealthcarePatients = ApiResponseOr<"/healthcare/patients", "get", HealthcarePatient[]>;
type CreatedHealthcarePatient = ApiResponseOr<"/healthcare/patients", "post", HealthcarePatient>;
type HealthcarePractitioners = ApiResponseOr<"/healthcare/practitioners", "get", HealthcarePractitioner[]>;
type HealthcareObservations = ApiResponseOr<"/healthcare/observations", "get", HealthcareObservation[]>;
type RecordedHealthcareObservation = ApiResponseOr<"/healthcare/observations", "post", HealthcareObservation>;
type HealthcareAppointments = ApiResponseOr<"/healthcare/appointments", "get", HealthcareAppointment[]>;
type ScheduledHealthcareAppointment = ApiResponseOr<"/healthcare/appointments", "post", HealthcareAppointment>;

export function fetchHealthcarePatients(options: ReadOptions = {}): Promise<HealthcarePatients> {
  return request<HealthcarePatients>("/healthcare/patients", {
    auth: "required",
    signal: options.signal,
    errorMessage: "Failed to fetch healthcare patients",
  });
}

export function createHealthcarePatient(
  patientData: ApiRequestBodyOr<"/healthcare/patients", "post", Record<string, unknown>>,
  simulateDefect?: string
): Promise<CreatedHealthcarePatient> {
  return request<CreatedHealthcarePatient>("/healthcare/patients", {
    method: "POST",
    auth: "required",
    headers: defectHeaders(simulateDefect),
    json: patientData,
    errorMessage: "Failed to create patient",
  });
}

export function fetchHealthcarePractitioners(options: ReadOptions = {}): Promise<HealthcarePractitioners> {
  return request<HealthcarePractitioners>("/healthcare/practitioners", {
    signal: options.signal,
    errorMessage: "Failed to fetch practitioners",
  });
}

export function recordHealthcareObservation(
  observationData: ApiRequestBodyOr<"/healthcare/observations", "post", Record<string, unknown>>
): Promise<RecordedHealthcareObservation> {
  return request<RecordedHealthcareObservation>("/healthcare/observations", {
    method: "POST",
    auth: "required",
    json: observationData,
    errorMessage: "Failed to record observation",
  });
}

export function fetchHealthcareObservations(
  patientId?: string,
  options: ReadOptions = {}
): Promise<HealthcareObservations> {
  const query = patientId ? `?patient_id=${encodeURIComponent(patientId)}` : "";
  return request<HealthcareObservations>(`/healthcare/observations${query}`, {
    auth: "required",
    signal: options.signal,
    errorMessage: "Failed to fetch observations",
  });
}

export function scheduleHealthcareAppointment(
  appointmentData: ApiRequestBodyOr<"/healthcare/appointments", "post", Record<string, unknown>>,
  simulateDefect?: string
): Promise<ScheduledHealthcareAppointment> {
  return request<ScheduledHealthcareAppointment>("/healthcare/appointments", {
    method: "POST",
    auth: "required",
    headers: defectHeaders(simulateDefect),
    json: appointmentData,
    errorMessage: "Failed to schedule appointment",
  });
}

export function fetchHealthcareAppointments(options: ReadOptions = {}): Promise<HealthcareAppointments> {
  return request<HealthcareAppointments>("/healthcare/appointments", {
    auth: "required",
    signal: options.signal,
    errorMessage: "Failed to fetch appointments",
  });
}

export function calculatePediatricDosage(
  payload: ApiRequestBody<"/healthcare/dosage/calculate", "post">,
  simulateDefect?: string
): Promise<ApiResponse<"/healthcare/dosage/calculate", "post">> {
  return request<ApiResponse<"/healthcare/dosage/calculate", "post">>("/healthcare/dosage/calculate", {
    method: "POST",
    headers: defectHeaders(simulateDefect),
    json: payload,
    errorMessage: "Dosage calculation failed",
  });
}

// ============================================================================
// Phase 1B: FinTech & Digital Banking REST APIs
// ============================================================================

type BankAccount = ApiSchema<"BankAccount">;

export function fetchFintechAccounts(options: ReadOptions = {}): Promise<BankAccount[]> {
  return request<BankAccount[]>("/fintech/accounts", {
    auth: "required",
    signal: options.signal,
    errorMessage: "Failed to fetch fintech accounts",
  });
}

export function createFintechAccount(
  // The form builds BankAccount from types.ts (plain strings for the enums);
  // it is checked against the contract in ContractChecks.
  account: BankAccountInput
): Promise<BankAccount> {
  return request<BankAccount>("/fintech/accounts", {
    method: "POST",
    auth: "required",
    json: account,
    errorMessage: "Failed to create fintech account",
  });
}

// Ledger transactions and transfers have no response_model yet: hand-written fallbacks.
type LedgerTransactions = ApiResponseOr<"/fintech/transactions/{account_id}", "get", LedgerTransaction[]>;
type TransferResult = ApiResponseOr<"/fintech/transfers", "post", LedgerTransaction>;

export function fetchFintechTransactions(accountId: string, options: ReadOptions = {}): Promise<LedgerTransactions> {
  return request<LedgerTransactions>(`/fintech/transactions/${encodeURIComponent(accountId)}`, {
    auth: "required",
    signal: options.signal,
    errorMessage: "Failed to fetch account transactions",
  });
}

export function executeFintechTransfer(
  payload: ApiRequestBody<"/fintech/transfers", "post"> & {
    source_account_id: string;
    destination_account_id: string;
    amount: number;
  },
  simulateDefect?: string
): Promise<TransferResult> {
  return request<TransferResult>("/fintech/transfers", {
    method: "POST",
    auth: "required",
    headers: defectHeaders(simulateDefect),
    json: payload,
    errorMessage: "Transfer execution failed",
  });
}

export function submitFintechSwiftTransfer(
  // The generated request body: names and agent BICs are required (a payload
  // without them is a 422). ISO20022CreditTransfer stays in ContractChecks.
  payload: WithDefaults<ApiRequestBody<"/fintech/transfers/swift", "post">, "instructed_currency" | "purpose_code" | "remittance_info">
  // /fintech/transfers/swift answers a free-form object.
): Promise<ApiResponseOr<"/fintech/transfers/swift", "post", Record<string, unknown>>> {
  return request("/fintech/transfers/swift", {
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
  payload: WithDefaults<ApiRequestBody<"/fintech/kyc/verify", "post">, "country_code" | "pep_check_required">
): Promise<ApiResponse<"/fintech/kyc/verify", "post">> {
  return request<ApiResponse<"/fintech/kyc/verify", "post">>("/fintech/kyc/verify", {
    method: "POST",
    json: payload,
    formatDetail: kycErrorMessage,
    errorMessage: "KYC verification failed",
  });
}

export function evaluateFintechFraud(
  payload: WithDefaults<ApiRequestBody<"/fintech/fraud/evaluate", "post">, "currency" | "device_fingerprint">,
  simulateDefect?: string
  // FraudEvaluationResponse (types.ts) is checked against the contract in ContractChecks.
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
): Promise<ApiResponse<"/ecommerce/products", "get">> {
  let path = `/ecommerce/products?in_stock_only=${inStockOnly}`;
  if (category) path += `&category=${encodeURIComponent(category)}`;
  return request<ApiResponse<"/ecommerce/products", "get">>(path, {
    signal: options.signal,
    errorMessage: "Failed to fetch products",
  });
}

/**
 * One cart line, exactly the backend's CartItem schema. The product name
 * travels as `product_name`; there is no separate `name` field.
 */
export type CartLine = ApiSchema<"CartItem">;

export function validateEcommerceCart(
  payload: {
    items: CartLine[];
    shipping_tier?: string;
    promo_code?: string;
  },
  simulateDefect?: string
  // /ecommerce/cart/validate takes and answers free-form objects: hand-written types.
): Promise<ApiResponseOr<"/ecommerce/cart/validate", "post", CartValidationResult>> {
  return request("/ecommerce/cart/validate", {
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

/** Checked against CheckoutRequest in ContractChecks. */
export type CheckoutPayload = {
  cart_id?: string;
  customer_id: string;
  customer_email: string;
  items: CartLine[];
  shipping_tier: string;
  shipping_address: Record<string, string>;
  payment_method?: string;
  promo_code?: string;
  client_asserted_total?: number;
};

export type CheckoutResponse = {
  order_id: string;
  status: string;
  total_amount: number;
  payment_authorized: boolean;
  defect_injected?: string;
};

export function processEcommerceCheckout(
  payload: CheckoutPayload,
  simulateDefect?: string
  // /ecommerce/checkout answers a free-form object: hand-written fallback.
): Promise<ApiResponseOr<"/ecommerce/checkout", "post", CheckoutResponse>> {
  return request("/ecommerce/checkout", {
    method: "POST",
    auth: "required",
    headers: defectHeaders(simulateDefect),
    json: payload,
    formatDetail: checkoutErrorMessage,
    errorMessage: "Checkout failed",
  });
}

/** One row of GET /ecommerce/orders, exactly the backend's EcommerceOrderSummary schema. */
export type EcommerceOrder = ApiSchema<"EcommerceOrderSummary">;
type EcommerceOrders = ApiResponse<"/ecommerce/orders", "get">;
// Order status and refunds keep hand-written fallbacks for ApiResponseOr.
type OrderStatusChange = { order_id: string; previous_status: string; new_status: string; state_desync_injected?: boolean };
type RefundResult = ApiResponseOr<"/ecommerce/refunds", "post", RefundDisbursement>;

export function fetchEcommerceOrders(options: ReadOptions = {}): Promise<EcommerceOrders> {
  return request<EcommerceOrders>("/ecommerce/orders", {
    auth: "required",
    signal: options.signal,
    errorMessage: "Failed to fetch orders",
  });
}

export function updateEcommerceOrderStatus(
  orderId: string,
  status: string,
  simulateDefect?: string
): Promise<ApiResponseOr<"/ecommerce/orders/{order_id}/status", "put", OrderStatusChange>> {
  const body: ApiRequestBody<"/ecommerce/orders/{order_id}/status", "put"> = { status };
  return request(`/ecommerce/orders/${encodeURIComponent(orderId)}/status`, {
    method: "PUT",
    auth: "required",
    headers: defectHeaders(simulateDefect),
    json: body,
    errorMessage: "Failed to update order status",
  });
}

export function processEcommerceRefund(
  payload: WithDefaults<ApiRequestBody<"/ecommerce/refunds", "post">, "quantity" | "reason" | "sku">,
  simulateDefect?: string
): Promise<RefundResult> {
  return request<RefundResult>("/ecommerce/refunds", {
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

export function fetchTelecomPlans(options: ReadOptions = {}): Promise<ApiResponse<"/telecom/plans", "get">> {
  return request<ApiResponse<"/telecom/plans", "get">>("/telecom/plans", {
    signal: options.signal,
    errorMessage: "Failed to load telecom plans",
  });
}

type Subscriber = ApiSchema<"Subscriber">;

export function createTelecomSubscriber(
  // The form builds TelecomSubscriber (types.ts); checked in ContractChecks.
  subscriber: TelecomSubscriber
): Promise<ApiResponse<"/telecom/subscribers", "post">> {
  return request<Subscriber>("/telecom/subscribers", {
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
  // GET /telecom/subscribers/{msisdn} answers a free-form object: hand-written fallback.
): Promise<ApiResponseOr<"/telecom/subscribers/{msisdn}", "get", TelecomSubscriber>> {
  return request(`/telecom/subscribers/${encodeURIComponent(msisdn)}`, {
    auth: "required",
    headers: defectHeaders(simulateDefect),
    signal: options.signal,
    errorMessage: `Failed to fetch subscriber ${msisdn}`,
  });
}

/**
 * One row of a subscriber's CDR history, as the backend answers it
 * (CDRHistoryItem). It has no rating zone or billed flag: the UI must not
 * show those for history rows.
 */
export type CdrHistoryItem = ApiSchema<"CDRHistoryItem">;

export function fetchTelecomSubscriberCDRs(
  msisdn: string,
  options: ReadOptions = {}
): Promise<ApiResponse<"/telecom/subscribers/{msisdn}/cdrs", "get">> {
  return request<ApiResponse<"/telecom/subscribers/{msisdn}/cdrs", "get">>(`/telecom/subscribers/${encodeURIComponent(msisdn)}/cdrs`, {
    auth: "required",
    signal: options.signal,
    errorMessage: "Failed to fetch subscriber CDRs",
  });
}

/** Checked against StatusTransitionRequest in ContractChecks. */
type StatusTransitionBody = { target_status: string };

export function updateTelecomSubscriberStatus(
  msisdn: string,
  targetStatus: string,
  simulateDefect?: string
): Promise<ApiResponse<"/telecom/subscribers/{msisdn}/status", "post">> {
  const body: StatusTransitionBody = { target_status: targetStatus };
  return request<Subscriber>(`/telecom/subscribers/${encodeURIComponent(msisdn)}/status`, {
    method: "POST",
    auth: "required",
    headers: defectHeaders(simulateDefect),
    json: body,
    errorMessage: "Failed to transition subscriber status",
  });
}

type SimSwapResult = {
  status: string;
  new_iccid?: string;
  old_iccid_deactivated?: boolean;
  twin_sim_active?: boolean;
};

export function executeTelecomSimSwap(
  msisdn: string,
  payload: ApiRequestBody<"/telecom/subscribers/{msisdn}/sim-swap", "post">,
  simulateDefect?: string
  // The SIM swap answers a free-form object: hand-written fallback.
): Promise<ApiResponseOr<"/telecom/subscribers/{msisdn}/sim-swap", "post", SimSwapResult>> {
  return request(`/telecom/subscribers/${encodeURIComponent(msisdn)}/sim-swap`, {
    method: "POST",
    auth: "required",
    headers: defectHeaders(simulateDefect),
    json: payload,
    errorMessage: "SIM swap execution failed",
  });
}

/**
 * A CDR to rate: the backend's CallDetailRecord (call_type and zone are its
 * enums; the record time is `start_time`, not `created_at`). Fields with a
 * server-side default may be left out.
 */
export type CdrToRate = WithDefaults<
  ApiSchema<"CallDetailRecord">,
  "billed" | "bytes_transferred" | "duration_seconds" | "rated_amount" | "zone"
>;

export function rateTelecomCDR(
  cdr: CdrToRate,
  simulateDefect?: string
): Promise<ApiResponse<"/telecom/cdr/rate", "post">> {
  // RateCDRRequest with the record's server-defaulted fields optional.
  const body: Omit<ApiRequestBody<"/telecom/cdr/rate", "post">, "cdr"> & { cdr: CdrToRate } = { cdr };
  return request<ApiResponse<"/telecom/cdr/rate", "post">>("/telecom/cdr/rate", {
    method: "POST",
    auth: "required",
    headers: defectHeaders(simulateDefect),
    json: body,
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
    /** "CURRENT_REVISION", "HISTORICAL_REVISION", "UNKNOWN" or a newer value. */
    status: string;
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
): Promise<
  ApiResponseOr<
    "/qa/capabilities/{capability_id}",
    "get",
    QACapability & { execution_history?: Array<{ run_id: string; status: string; timestamp: string }> }
  >
> {
  return request(`/qa/capabilities/${encodeURIComponent(capabilityId)}`, {
    signal: options.signal,
    errorMessage: `Capability not found: ${capabilityId}`,
    formatDetail: withContext(`Capability not found: ${capabilityId}`),
  });
}

// The /qa/* explorer routes have no response_model yet: hand-written fallbacks.
type QATests = ApiResponseOr<"/qa/tests", "get", QATestListResponse>;
type QATestDetails = ApiResponseOr<"/qa/tests/{test_id}", "get", QATestEvidence>;
type QARuns = ApiResponseOr<"/qa/runs", "get", { total: number; runs: QARunSummary[] }>;
type QARunDetails = ApiResponseOr<"/qa/runs/{run_id}", "get", QARunSummary>;
type QARunTests = ApiResponseOr<"/qa/runs/{run_id}/tests", "get", QATestListResponse>;

export function fetchQATests(params?: QAListParams, options: ReadOptions = {}): Promise<QATests> {
  return request<QATests>(`/qa/tests?${qaListQuery(params)}`, {
    signal: options.signal,
    errorMessage: "Failed to fetch QA tests",
    formatDetail: withContext("Failed to fetch QA tests"),
  });
}

export function fetchQATestDetails(testId: string, options: ReadOptions = {}): Promise<QATestDetails> {
  return request<QATestDetails>(`/qa/tests/${encodeURIComponent(testId)}`, {
    signal: options.signal,
    errorMessage: `Test evidence not found: ${testId}`,
    formatDetail: withContext(`Test evidence not found: ${testId}`),
  });
}

export function fetchQARuns(
  page: number = 1,
  limit: number = 20,
  options: ReadOptions = {}
): Promise<QARuns> {
  return request<QARuns>(`/qa/runs?page=${page}&limit=${limit}`, {
    signal: options.signal,
    errorMessage: "Failed to fetch QA runs",
    formatDetail: withContext("Failed to fetch QA runs"),
  });
}

export function fetchQARunDetails(runId: string, options: ReadOptions = {}): Promise<QARunDetails> {
  return request<QARunDetails>(`/qa/runs/${encodeURIComponent(runId)}`, {
    signal: options.signal,
    errorMessage: `Run not found: ${runId}`,
    formatDetail: withContext(`Run not found: ${runId}`),
  });
}

export function fetchQARunTests(
  runId: string,
  params?: QAListParams,
  options: ReadOptions = {}
): Promise<QARunTests> {
  return request<QARunTests>(`/qa/runs/${encodeURIComponent(runId)}/tests?${qaListQuery(params)}`, {
    signal: options.signal,
    errorMessage: "Failed to fetch run tests",
    formatDetail: withContext("Failed to fetch run tests"),
  });
}

// ============================================================================
// Contract checks for hand-written types kept at the api.ts boundary
// ============================================================================
//
// These views still hold their state in types.ts shapes, which differ from the
// generated contract only in harmless ways (plain strings for enums, optional
// vs defaulted fields, undefined vs null). Each line below fails `tsc -b` if a
// hand-written type uses a field the backend renamed or removed, or a field
// whose type cannot match. Third argument: fields the UI knowingly has that
// the contract lacks, with the reason.
export type ContractChecks = [
  AssertContract<ContractMismatch<Booking, ApiSchema<"BookingResponse">>>,
  AssertContract<ContractMismatch<QualityGateResponse, ApiSchema<"QualityGateResponse">>>,
  AssertContract<ContractMismatch<TestRunnerQualityGate, ApiSchema<"QualityGateResponse">>>,
  AssertContract<ContractMismatch<BankAccountInput, ApiSchema<"BankAccount">>>,
  AssertContract<ContractMismatch<ISO20022CreditTransfer, ApiSchema<"ISO20022CreditTransfer">>>,
  AssertContract<ContractMismatch<FraudEvaluationResponse, ApiSchema<"FraudEvaluationResponse">>>,
  AssertContract<ContractMismatch<CheckoutPayload, ApiSchema<"CheckoutRequest">>>,
  // `_diagnostic_trace` only appears in simulated-defect answers, not in the contract.
  AssertContract<ContractMismatch<TelecomSubscriber, ApiSchema<"Subscriber">, "_diagnostic_trace">>,
  AssertContract<ContractMismatch<StatusTransitionBody, ApiSchema<"StatusTransitionRequest">>>,
];
