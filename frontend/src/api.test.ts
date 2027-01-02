import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  API_BASE,
  PUBLIC_DEMO_BLOCKED_DETAIL,
  PUBLIC_DEMO_FRIENDLY_MESSAGE,
  ApiError,
  auditSecurityPayload,
  createBooking,
  createHealthcarePatient,
  evaluateQualityGate,
  executeTestRunner,
  isStaffAuthError,
  runStressTest,
  staffSignInMessage,
  triggerOrchestratorRun,
  fetchAirports,
  fetchDefects,
  fetchHealth,
  fetchQACatalog,
  fetchQATestDetails,
  fetchQaValueMetrics,
  fetchQualityGateRuns,
  fetchWithAuthRetry,
  friendlyApiError,
  login,
  processPayment,
  logout,
  searchFlights,
} from "./api";
import type { ApiResponse } from "./apiContract";
import { jsonResponse, requestHeader, requestJsonBody, requestUrl, stubFetch, textResponse } from "./test/fetchMock";
import { at } from "./test/at";
import { recordNativeSyntheticEqual } from "./test/syntheticComparison";

const TOKEN_KEY = "qa_auth_token";
const EXPIRED_DEMO_TOKEN = `h.${btoa(JSON.stringify({ role: "passenger" }))}.s`;

beforeEach(() => {
  // api.ts keeps the access token in module state; start every test signed out.
  logout();
});

describe("friendlyApiError", () => {
  it("maps the public-demo block to the friendly read-only message", () => {
    expect(friendlyApiError(PUBLIC_DEMO_BLOCKED_DETAIL)).toBe(PUBLIC_DEMO_FRIENDLY_MESSAGE);
  });

  it("passes other string details through unchanged", () => {
    expect(friendlyApiError("Flight is full")).toBe("Flight is full");
  });

  it("joins FastAPI 422 validation messages", () => {
    const detail = [
      { loc: ["body", "seats"], msg: "Input should be greater than 0", type: "greater_than" },
      { loc: ["body", "email"], msg: "value is not a valid email address", type: "value_error" },
    ];
    expect(friendlyApiError(detail)).toBe(
      "Input should be greater than 0; value is not a valid email address",
    );
  });

  it("returns undefined when there is no usable message", () => {
    expect(friendlyApiError([{ loc: ["body"] }])).toBeUndefined();
    expect(friendlyApiError(undefined)).toBeUndefined();
    expect(friendlyApiError({ code: 500 })).toBeUndefined();
  });
});

describe("public JSON reads", () => {
  const cases = [
    { path: "/health", call: fetchHealth, message: "Health check failed", payload: { status: "healthy", service: "api", version: "1.0.0" } },
    { path: "/airports", call: fetchAirports, message: "Failed to load airports", payload: [] },
    { path: "/defects", call: fetchDefects, message: "Failed to load defect catalog", payload: {} },
  ];

  it.each(cases)("$path returns parsed JSON with a one-argument fetch", async ({ path, call, payload }) => {
    const fetchMock = stubFetch(() => jsonResponse(payload));
    await expect(call()).resolves.toEqual(payload);
    expect(fetchMock.mock.calls).toEqual([[`${API_BASE}${path}`]]);
  });

  it.each(cases)("$path rejects non-OK responses without reading the body", async ({ path, call, message }) => {
    const response = jsonResponse({ detail: "upstream failure" }, 503);
    const json = vi.spyOn(response, "json");
    const fetchMock = stubFetch(() => response);
    const error: unknown = await call().catch((reason: unknown) => reason);
    if (!(error instanceof Error)) throw new Error("Expected an Error rejection");
    expect(Object.getPrototypeOf(error)).toBe(Error.prototype);
    expect(error).toHaveProperty("message", message);
    expect(error).not.toHaveProperty("cause");
    expect(json).not.toHaveBeenCalled();
    expect(fetchMock.mock.calls).toEqual([[`${API_BASE}${path}`]]);
  });

  it.each(cases)("$path propagates fetch rejections without retrying", async ({ path, call }) => {
    const error = new TypeError("fetch rejected");
    const fetchMock = stubFetch(() => Promise.reject(error));
    await expect(call()).rejects.toBe(error);
    expect(fetchMock.mock.calls).toEqual([[`${API_BASE}${path}`]]);
  });

  it.each(cases)("$path propagates JSON parse rejections without retrying", async ({ path, call }) => {
    const error = new SyntaxError("invalid JSON");
    const response = textResponse("not JSON");
    const json = vi.spyOn(response, "json").mockRejectedValueOnce(error);
    const fetchMock = stubFetch(() => response);
    await expect(call()).rejects.toBe(error);
    expect(json).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls).toEqual([[`${API_BASE}${path}`]]);
  });
});

describe("searchFlights", () => {
  it("URL-encodes the route and adds the travel date when given", async () => {
    const fetchMock = stubFetch(() => jsonResponse([]));

    await searchFlights("ATH", "S&G", "2027-01-15");

    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/search/flights?origin=ATH&destination=S%26G&travel_date=2027-01-15`,
    );
  });

  it("omits the travel date when not given", async () => {
    const fetchMock = stubFetch(() => jsonResponse([]));

    await searchFlights("ATH", "SKG");

    expect(at(fetchMock.mock.calls, 0)[0]).toBe(`${API_BASE}/search/flights?origin=ATH&destination=SKG`);
  });

  it("surfaces the backend error detail", async () => {
    stubFetch(() => jsonResponse({ detail: "Origin and destination must differ" }, 400));

    await expect(searchFlights("ATH", "ATH")).rejects.toThrow("Origin and destination must differ");
  });

  it("falls back to a generic message when the error body is not JSON", async () => {
    stubFetch(() => textResponse("<html>Bad gateway</html>", 502));

    await expect(searchFlights("ATH", "SKG")).rejects.toThrow("Flight search failed");
  });
});

describe("login", () => {
  it("posts the credentials and stores the returned token", async () => {
    const user = { id: 1, email: "qa@example.com", name: "QA", role: "tester" };
    const token = { access_token: "tok-123", token_type: "bearer", user } satisfies ApiResponse<"/auth/login", "post">;
    const fetchMock = stubFetch(() => jsonResponse(token));

    await expect(login("qa@example.com", "secret")).resolves.toEqual(user);

    const [url, init] = at(fetchMock.mock.calls, 0);
    expect(url).toBe(`${API_BASE}/auth/login`);
    expect(init?.method).toBe("POST");
    expect(requestJsonBody(init)).toEqual({ email: "qa@example.com", password: "secret" });
    expect(window.localStorage.getItem(TOKEN_KEY)).toBe("tok-123");
  });

  it("rejects with the friendly demo message and stores no token", async () => {
    stubFetch(() => jsonResponse({ detail: PUBLIC_DEMO_BLOCKED_DETAIL }, 403));

    await expect(login("qa@example.com", "secret")).rejects.toThrow(PUBLIC_DEMO_FRIENDLY_MESSAGE);
    expect(window.localStorage.getItem(TOKEN_KEY)).toBeNull();
  });

  it("uses a generic message when the error body has no detail", async () => {
    stubFetch(() => jsonResponse({}, 401));

    await expect(login("qa@example.com", "wrong")).rejects.toThrow("Login failed");
  });
});

describe("routes turned off in production (403, was 503)", () => {
  // The server's own reason is shown, never a "sign in" prompt: signing in cannot turn them on.
  it.each([
    ["login", () => login("qa@example.com", "secret"), "Demo authentication is disabled in production"],
    [
      "createBooking",
      () => createBooking({ flight_id: 1, passenger_name: "A", passenger_email: "a@example.com", seats: 1 }),
      "Booking is disabled until production authentication is configured",
    ],
    [
      "processPayment",
      () => processPayment({ booking_id: 1, method: "CASH" }),
      "Payments are disabled until production authentication is configured",
    ],
  ])("%s shows the server's reason", async (_name, call, detail) => {
    window.localStorage.setItem(TOKEN_KEY, "tok-existing");
    stubFetch(() => jsonResponse({ detail }, 403));

    const error = await call().then(() => undefined, (err: unknown) => err);
    expect(error).toBeInstanceOf(Error);
    expect((error as Error).message).toBe(detail);
    expect((error as Error).message).not.toMatch(/sign in/i);
  });
});

describe("fetchWithAuthRetry", () => {
  const url = `${API_BASE}/bookings/7`;

  it("sends the stored token as a bearer header", async (ctx) => {
    window.localStorage.setItem(TOKEN_KEY, "stored-token");
    const fetchMock = stubFetch(() => jsonResponse({ id: 7 }));

    const res = await fetchWithAuthRetry(url);

    recordNativeSyntheticEqual(ctx, res.status, 200);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(requestHeader(at(fetchMock.mock.calls, 0)[1], "Authorization")).toBe("Bearer stored-token");
  });

  it("acquires a demo session first when no token exists", async () => {
    const fetchMock = stubFetch((requestUrl) =>
      requestUrl.endsWith("/auth/demo-session")
        ? jsonResponse({ access_token: "demo-token", user: {} })
        : jsonResponse({ id: 7 }),
    );

    await fetchWithAuthRetry(url);

    expect(fetchMock.mock.calls.map(([u]) => u)).toEqual([`${API_BASE}/auth/demo-session`, url]);
    expect(requestHeader(at(fetchMock.mock.calls, 1)[1], "Authorization")).toBe("Bearer demo-token");
  });

  it("refreshes the demo session and retries once after a 401", async (ctx) => {
    window.localStorage.setItem(TOKEN_KEY, EXPIRED_DEMO_TOKEN);
    let bookingCalls = 0;
    const fetchMock = stubFetch((requestUrl) => {
      if (requestUrl.endsWith("/auth/demo-session")) {
        return jsonResponse({ access_token: "fresh-token", user: {} });
      }
      bookingCalls += 1;
      return bookingCalls === 1 ? jsonResponse({ detail: "expired" }, 401) : jsonResponse({ id: 7 });
    });

    const res = await fetchWithAuthRetry(url, { headers: { Accept: "application/json" } });

    recordNativeSyntheticEqual(ctx, res.status, 200);
    const bookingRequests = fetchMock.mock.calls.filter(([u]) => u === url);
    expect(bookingRequests).toHaveLength(2);
    expect(requestHeader(at(bookingRequests, 0)[1], "Authorization")).toBe(`Bearer ${EXPIRED_DEMO_TOKEN}`);
    expect(requestHeader(at(bookingRequests, 1)[1], "Authorization")).toBe("Bearer fresh-token");
    expect(requestHeader(at(bookingRequests, 1)[1], "Accept")).toBe("application/json");
    expect(window.localStorage.getItem(TOKEN_KEY)).toBe("fresh-token");
  });
});

describe("fetchQaValueMetrics", () => {
  const metrics = {
    schema_version: 1,
    generated_at: "2026-12-01T08:30:00Z",
    repository: "owner/repo",
    window_days: 30,
    source: { ci_run_id: null, ci_run_url: null, revision: null },
    sections: [],
  };

  it("loads the static metrics file without using the HTTP cache", async () => {
    const fetchMock = stubFetch(() => jsonResponse(metrics));

    await expect(fetchQaValueMetrics()).resolves.toEqual(metrics);

    const [url, init] = at(fetchMock.mock.calls, 0);
    expect(url).toBe(`${import.meta.env.BASE_URL}qa-value-metrics.json`);
    expect(init?.cache).toBe("no-cache");
  });

  it("reports the HTTP status when the file cannot be fetched", async () => {
    stubFetch(() => jsonResponse({}, 404));

    await expect(fetchQaValueMetrics()).rejects.toThrow("Failed to load QA value metrics (HTTP 404)");
  });

  it("rejects an SPA index.html fallback that is not JSON", async () => {
    stubFetch(() => textResponse("<!doctype html><html></html>"));

    await expect(fetchQaValueMetrics()).rejects.toThrow("QA value metrics file is missing or is not valid JSON");
  });

  it("rejects an unsupported schema version", async () => {
    stubFetch(() => jsonResponse({ ...metrics, schema_version: 2 }));

    await expect(fetchQaValueMetrics()).rejects.toThrow(
      "Unsupported QA value metrics schema_version: expected 1, got 2",
    );
  });
});

describe("fetchQualityGateRuns", () => {
  it("requests the given limit", async () => {
    const runs = [
      {
        run_id: "r1",
        passed: true,
        status: "PASSED",
        policy_name: "PRODUCTION_STRICT",
        pass_rate: 100,
        failure_rate: 0,
        total: 10,
        passed_tests: 10,
        failed_tests: 0,
        skipped: 0,
        violations: [],
        signals: {},
        evaluated_at: "2026-12-14T09:00:00Z",
      },
    ] satisfies ApiResponse<"/quality-gate/runs", "get">;
    const fetchMock = stubFetch(() => jsonResponse(runs));

    await expect(fetchQualityGateRuns(5)).resolves.toEqual(runs);
    expect(fetchMock).toHaveBeenCalledWith(`${API_BASE}/quality-gate/runs?limit=5`, expect.anything());
  });

  it("throws on an HTTP error instead of reporting an empty history", async () => {
    stubFetch(() => jsonResponse({}, 500));

    await expect(fetchQualityGateRuns()).rejects.toThrow("Failed to load quality gate history");
  });
});

describe("fetchQACatalog", () => {
  it("sends only the filters that are set", async () => {
    const fetchMock = stubFetch(() =>
      jsonResponse({ total: 0, page: 2, limit: 25, total_pages: 0, capabilities: [] }),
    );

    await fetchQACatalog({ domain: "airline", search: "3ds payment", page: 2, limit: 25 });

    const [requestedUrl] = at(fetchMock.mock.calls, 0);
    const [path, query] = requestUrl(requestedUrl).split("?");
    expect(path).toBe(`${API_BASE}/qa/catalog`);
    expect(Object.fromEntries(new URLSearchParams(query))).toEqual({
      domain: "airline",
      search: "3ds payment",
      page: "2",
      limit: "25",
    });
  });
});

describe("fetchQATestDetails", () => {
  it("asks for the given run, or for the latest one", async () => {
    const fetchMock = stubFetch(() => jsonResponse({}));
    await fetchQATestDetails("a::b", { runId: "RUN 1" });
    await fetchQATestDetails("a::b");
    expect(fetchMock.mock.calls.map(([url]) => requestUrl(url))).toEqual([
      `${API_BASE}/qa/tests/a%3A%3Ab?run_id=RUN%201`,
      `${API_BASE}/qa/tests/a%3A%3Ab`,
    ]);
  });

  it("keeps the status and the reason of a failure, and an abort stays an abort", async () => {
    stubFetch(() => jsonResponse({ detail: "down" }, 503));
    await expect(fetchQATestDetails("t")).rejects.toMatchObject({ kind: "http", status: 503, detail: "down" });

    const cancelled = AbortSignal.abort();
    await expect(fetchQATestDetails("t", { signal: cancelled })).rejects.toMatchObject({ kind: "aborted" });
  });
});

describe("createHealthcarePatient", () => {
  it("sends the auth token, JSON content type and defect-simulation header", async () => {
    window.localStorage.setItem(TOKEN_KEY, "clinician-token");
    const fetchMock = stubFetch(() => jsonResponse({ id: "p-1" }, 201));

    await createHealthcarePatient({ name: "Test Patient" }, "HC-DEF-001");

    const [url, init] = at(fetchMock.mock.calls, 0);
    expect(url).toBe(`${API_BASE}/healthcare/patients`);
    expect(init?.method).toBe("POST");
    expect(requestHeader(init, "Authorization")).toBe("Bearer clinician-token");
    expect(requestHeader(init, "Content-Type")).toBe("application/json");
    expect(requestHeader(init, "X-Simulate-Defect")).toBe("HC-DEF-001");
  });

  it("surfaces validation errors from the backend", async () => {
    stubFetch(() => jsonResponse({ detail: [{ msg: "birth_date is required" }] }, 422));

    await expect(createHealthcarePatient({})).rejects.toThrow("birth_date is required");
  });
});

describe("staff-only QA actions (roadmap P1-6)", () => {
  const staffCalls: Array<[string, () => Promise<unknown>]> = [
    ["/quality-gate/evaluate", () => evaluateQualityGate({ policy_name: "PRODUCTION_STRICT" })],
    ["/ai/security/audit", () => auditSecurityPayload({ endpoint: "/bookings", payload: {} })],
    ["/qa/test-runner/execute", () => executeTestRunner({ layer: "api" })],
    ["/qa/performance/stress-test", () => runStressTest({ endpoint: "/health" })],
    ["/qa/orchestrator/run", () => triggerOrchestratorRun({ include_ui: false })],
  ];

  it.each(staffCalls)("%s sends the session bearer token", async (path, call) => {
    window.localStorage.setItem(TOKEN_KEY, "staff-token");
    const fetchMock = stubFetch(() => jsonResponse({}));

    await call();

    const [url, init] = at(fetchMock.mock.calls, fetchMock.mock.calls.length - 1);
    expect(requestUrl(url)).toBe(`${API_BASE}${path}`);
    expect(requestHeader(init, "Authorization")).toBe("Bearer staff-token");
  });

  it.each(staffCalls)("%s turns a 403 into an ApiError that asks for a staff sign-in", async (_path, call) => {
    window.localStorage.setItem(TOKEN_KEY, "passenger-token");
    stubFetch(() => jsonResponse({ detail: "Forbidden: Insufficient privileges." }, 403));

    const err: unknown = await call().catch((e: unknown) => e);

    expect(err).toBeInstanceOf(ApiError);
    expect(isStaffAuthError(err)).toBe(true);
  });

  it("does not ask for a sign-in for the read-only public demo block or other failures", (ctx) => {
    recordNativeSyntheticEqual(ctx, isStaffAuthError(new ApiError("http", "x", { status: 403, detail: PUBLIC_DEMO_BLOCKED_DETAIL })), false);
    recordNativeSyntheticEqual(ctx, isStaffAuthError(new ApiError("http", "x", { status: 500 })), false);
    recordNativeSyntheticEqual(ctx, isStaffAuthError(new ApiError("timeout", "x")), false);
    recordNativeSyntheticEqual(ctx, isStaffAuthError(new Error("plain")), false);
    recordNativeSyntheticEqual(ctx, isStaffAuthError(new ApiError("http", "x", { status: 401 })), true);
  });

  it("explains 401 and 403 in plain words", () => {
    expect(staffSignInMessage("Quality gate evaluation", 401)).toContain("needs a signed-in QA engineer");
    expect(staffSignInMessage("Quality gate evaluation", 403)).toContain("passenger");
  });
});
