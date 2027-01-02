import { beforeEach, describe, expect, it } from "vitest";
import {
  API_BASE,
  ApiError,
  PUBLIC_DEMO_BLOCKED_DETAIL,
  PUBLIC_DEMO_FRIENDLY_MESSAGE,
  STAFF_SESSION_EXPIRED_MESSAGE,
  fetchWithAuthRetry,
  isAbortError,
  login,
  logout,
  request,
} from "./api";
import { jsonResponse, requestHeader, requestUrl, stubFetch, textResponse } from "./test/fetchMock";
import { at } from "./test/at";
import { recordNativeSyntheticEqual } from "./test/syntheticComparison";

const TOKEN_KEY = "qa_auth_token";

/** An unsigned, synthetic JWT-shaped token that carries only a role claim. */
function roleToken(role: string): string {
  return `h.${btoa(JSON.stringify({ role }))}.s`;
}
const EXPIRED_DEMO_TOKEN = roleToken("passenger");

beforeEach(() => {
  logout();
});

/** A fetch that never answers on its own and rejects when its signal aborts. */
function hangingFetch() {
  return stubFetch(
    (_url, init) =>
      new Promise<Response>((_resolve, reject) => {
        init?.signal?.addEventListener("abort", () => {
          const reason: unknown = init.signal?.reason;
          reject(reason instanceof Error ? reason : new DOMException("Aborted", "AbortError"));
        });
      }),
  );
}

async function rejection(promise: Promise<unknown>): Promise<ApiError> {
  try {
    await promise;
  } catch (err) {
    expect(err).toBeInstanceOf(ApiError);
    return err as ApiError;
  }
  throw new Error("expected the request to fail");
}

describe("request<T>()", () => {
  it("returns typed JSON from API_BASE + path and sends a JSON body", async () => {
    const fetchMock = stubFetch(() => jsonResponse({ id: 7 }));

    const result = await request<{ id: number }>("/things", { method: "POST", json: { a: 1 } });

    expect(result.id).toBe(7);
    const [url, init] = at(fetchMock.mock.calls, 0);
    expect(url).toBe(`${API_BASE}/things`);
    expect(init?.body).toBe(JSON.stringify({ a: 1 }));
    expect(requestHeader(init, "Content-Type")).toBe("application/json");
    expect(init?.signal).toBeInstanceOf(AbortSignal);
  });

  it("sends no Authorization header for public calls", async () => {
    window.localStorage.setItem(TOKEN_KEY, "tok");
    const fetchMock = stubFetch(() => jsonResponse([]));

    await request("/public");

    expect(requestHeader(at(fetchMock.mock.calls, 0)[1], "Authorization")).toBeNull();
  });

  it("times out with a typed timeout error", async (ctx) => {
    hangingFetch();

    const err = await rejection(request("/slow", { timeoutMs: 20 }));

    expect(err.kind).toBe("timeout");
    expect(err.message).toMatch(/did not answer/);
    recordNativeSyntheticEqual(ctx, isAbortError(err), false);
  });

  it("reports caller cancellation as an aborted error, not a timeout", async (ctx) => {
    hangingFetch();
    const controller = new AbortController();

    const pending = request("/slow", { signal: controller.signal, timeoutMs: 5_000 });
    controller.abort();
    const err = await rejection(pending);

    expect(err.kind).toBe("aborted");
    recordNativeSyntheticEqual(ctx, isAbortError(err), true);
  });

  it("does not call fetch when the signal is already aborted", async () => {
    const fetchMock = stubFetch(() => jsonResponse({}));
    const controller = new AbortController();
    controller.abort();

    const err = await rejection(request("/x", { signal: controller.signal }));

    expect(err.kind).toBe("aborted");
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("acquires a session first, then refreshes once and retries after a 401", async () => {
    window.localStorage.setItem(TOKEN_KEY, EXPIRED_DEMO_TOKEN);
    let domainCalls = 0;
    const fetchMock = stubFetch((url) => {
      if (url.endsWith("/auth/demo-session")) return jsonResponse({ access_token: "fresh-token", user: {} });
      domainCalls += 1;
      return domainCalls === 1 ? jsonResponse({ detail: "expired" }, 401) : jsonResponse(["ok"]);
    });

    await expect(request<string[]>("/fintech/accounts", { auth: "required" })).resolves.toEqual(["ok"]);

    const domainRequests = fetchMock.mock.calls.filter(([u]) => requestUrl(u).endsWith("/fintech/accounts"));
    expect(domainRequests).toHaveLength(2);
    expect(requestHeader(at(domainRequests, 0)[1], "Authorization")).toBe(`Bearer ${EXPIRED_DEMO_TOKEN}`);
    expect(requestHeader(at(domainRequests, 1)[1], "Authorization")).toBe("Bearer fresh-token");
    expect(window.localStorage.getItem(TOKEN_KEY)).toBe("fresh-token");
  });

  it("does not swap an expired staff session for a demo session: it asks to sign in again", async (ctx) => {
    const fetchMock = stubFetch((url) => {
      if (url.endsWith("/auth/login")) return jsonResponse({ access_token: "staff-token", user: { role: "qa_engineer" } });
      if (url.endsWith("/auth/demo-session")) return jsonResponse({ access_token: "demo-token", user: {} });
      return jsonResponse({ detail: "expired" }, 401);
    });
    await login("qa@qahub.io", "synthetic-password");

    const err = await rejection(request("/qa/gate", { auth: "required" }));

    recordNativeSyntheticEqual(ctx, err.status, 401);
    expect(err.message).toBe(STAFF_SESSION_EXPIRED_MESSAGE);
    expect(fetchMock.mock.calls.filter(([u]) => requestUrl(u).endsWith("/auth/demo-session"))).toHaveLength(0);
    expect(window.localStorage.getItem(TOKEN_KEY)).toBeNull();
    expect(window.localStorage.getItem("qa_auth_kind")).toBeNull();
  });

  it("does not swap an expired staff session on the fetchWithAuthRetry path either", async () => {
    const fetchMock = stubFetch((url) => {
      if (url.endsWith("/auth/login")) return jsonResponse({ access_token: "staff-token", user: { role: "qa_engineer" } });
      return jsonResponse({ detail: "expired" }, 401);
    });
    await login("qa@qahub.io", "synthetic-password");

    const err = await rejection(fetchWithAuthRetry(`${API_BASE}/bookings`));

    expect(err.message).toBe(STAFF_SESSION_EXPIRED_MESSAGE);
    expect(fetchMock.mock.calls.filter(([u]) => requestUrl(u).endsWith("/auth/demo-session"))).toHaveLength(0);
    expect(window.localStorage.getItem(TOKEN_KEY)).toBeNull();
  });

  it("still refreshes a demo session that the app started by itself", async () => {
    let calls = 0;
    stubFetch((url) => {
      if (url.endsWith("/auth/demo-session")) return jsonResponse({ access_token: `demo-${++calls}`, user: {} });
      return calls < 2 ? jsonResponse({ detail: "expired" }, 401) : jsonResponse(["ok"]);
    });

    await expect(request<string[]>("/fintech/accounts", { auth: "required" })).resolves.toEqual(["ok"]);
    expect(window.localStorage.getItem("qa_auth_kind")).toBe("demo");
  });

  it("ends every parallel request of an expired staff session, none becomes a demo session", async () => {
    const fetchMock = stubFetch((url) => {
      if (url.endsWith("/auth/login")) return jsonResponse({ access_token: "staff-token", user: { role: "qa_engineer" } });
      if (url.endsWith("/auth/demo-session")) return jsonResponse({ access_token: "demo-token", user: {} });
      return jsonResponse({ detail: "expired" }, 401);
    });
    await login("qa@qahub.io", "synthetic-password");

    const errors = await Promise.all([
      rejection(request("/a", { auth: "required" })),
      rejection(request("/b", { auth: "required" })),
      rejection(request("/c", { auth: "required" })),
    ]);

    for (const err of errors) expect(err.message).toBe(STAFF_SESSION_EXPIRED_MESSAGE);
    expect(fetchMock.mock.calls.filter(([u]) => requestUrl(u).endsWith("/auth/demo-session"))).toHaveLength(0);
    expect(window.localStorage.getItem(TOKEN_KEY)).toBeNull();
  });

  it("keeps a newer sign-in when an older staff request returns 401 later", async () => {
    let release: (() => void) | undefined;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    let logins = 0;
    stubFetch(async (url) => {
      if (url.endsWith("/auth/login")) return jsonResponse({ access_token: `staff-${++logins}`, user: { role: "qa_engineer" } });
      await gate;
      return jsonResponse({ detail: "expired" }, 401);
    });
    await login("qa@qahub.io", "synthetic-password");
    const older = rejection(request("/slow", { auth: "required" }));

    await login("qa@qahub.io", "synthetic-password");
    release?.();
    const err = await older;

    expect(err.message).toBe(STAFF_SESSION_EXPIRED_MESSAGE);
    expect(window.localStorage.getItem(TOKEN_KEY)).toBe("staff-2");
    expect(window.localStorage.getItem("qa_auth_kind")).toBe("staff");
  });

  it("treats a saved token with no marker as staff unless its own role is passenger", async () => {
    for (const token of [roleToken("qa_engineer"), "opaque-token"]) {
      window.localStorage.setItem(TOKEN_KEY, token);
      const fetchMock = stubFetch(() => jsonResponse({ detail: "expired" }, 401));

      const err = await rejection(request("/qa/gate", { auth: "required" }));

      expect(err.message).toBe(STAFF_SESSION_EXPIRED_MESSAGE);
      expect(fetchMock.mock.calls.filter(([u]) => requestUrl(u).endsWith("/auth/demo-session"))).toHaveLength(0);
      logout();
    }
  });

  it("shares one session refresh between parallel requests", async () => {
    const fetchMock = stubFetch((url) =>
      url.endsWith("/auth/demo-session") ? jsonResponse({ access_token: "shared", user: {} }) : jsonResponse([]),
    );

    await Promise.all([
      request("/a", { auth: "required" }),
      request("/b", { auth: "required" }),
      request("/c", { auth: "required" }),
    ]);

    expect(fetchMock.mock.calls.filter(([u]) => requestUrl(u).endsWith("/auth/demo-session"))).toHaveLength(1);
  });

  it("fails with a 401 ApiError when the retry is still unauthorised", async (ctx) => {
    window.localStorage.setItem(TOKEN_KEY, EXPIRED_DEMO_TOKEN);
    stubFetch((url) =>
      url.endsWith("/auth/demo-session")
        ? jsonResponse({ access_token: "fresh-token", user: {} })
        : jsonResponse({ detail: "Not authenticated" }, 401),
    );

    const err = await rejection(request("/fintech/accounts", { auth: "required" }));

    expect(err.kind).toBe("http");
    recordNativeSyntheticEqual(ctx, err.status, 401);
    recordNativeSyntheticEqual(ctx, err.isAuthError, true);
    expect(err.message).toBe("Not authenticated");
  });

  it("maps HTTP errors: backend detail, the public-demo block, then the fallback message", async () => {
    stubFetch(() => jsonResponse({ detail: "Flight is full" }, 409));
    const withDetail = await rejection(request("/x", { errorMessage: "Booking failed" }));
    expect(withDetail).toMatchObject({ kind: "http", status: 409, detail: "Flight is full", message: "Flight is full" });

    stubFetch(() => jsonResponse({ detail: PUBLIC_DEMO_BLOCKED_DETAIL }, 403));
    expect((await rejection(request("/x"))).message).toBe(PUBLIC_DEMO_FRIENDLY_MESSAGE);

    stubFetch(() => textResponse("<html>Bad gateway</html>", 502));
    expect((await rejection(request("/x", { errorMessage: "Booking failed" }))).message).toBe("Booking failed");

    stubFetch(() => jsonResponse({}, 500));
    expect((await rejection(request("/x"))).message).toBe("Request failed (HTTP 500)");
  });

  it("maps a network failure and an unreadable success body", async () => {
    stubFetch(() => Promise.reject(new TypeError("Failed to fetch")));
    const network = await rejection(request("/x"));
    expect(network.kind).toBe("network");
    expect(network.message).toMatch(/Could not reach the server/);

    stubFetch(() => textResponse("<!doctype html>"));
    expect((await rejection(request("/x"))).kind).toBe("parse");
  });

  it("returns undefined for 204 No Content", async () => {
    stubFetch(() => new Response(null, { status: 204 }));

    await expect(request<void>("/x", { method: "DELETE" })).resolves.toBeUndefined();
  });
});

describe("QA read endpoints use the shared client", () => {
  it("fetchQALayers sends a timeout signal and turns a network failure into a typed error", async () => {
    const { fetchQALayers } = await import("./api");
    let signal: AbortSignal | null | undefined;
    stubFetch((_url, init) => {
      signal = init?.signal;
      return Promise.reject(new TypeError("Failed to fetch"));
    });
    const err = await rejection(fetchQALayers());
    expect(err.kind).toBe("network");
    expect(signal).toBeInstanceOf(AbortSignal);
  });
});
