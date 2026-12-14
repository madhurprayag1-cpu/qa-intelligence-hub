import { expect, Locator, Page, Request, Route } from "@playwright/test";

/**
 * Network fault injection for real-app journeys (gap review S11).
 *
 * Every helper intercepts only the matching API call with page.route; the
 * rest of the journey runs against the real frontend, backend and database.
 * Each helper returns a handle whose heal() removes the fault, so a test can
 * prove the UI recovers when the user retries.
 */

/** The JSON error body the real backend sends for a 500 (backend/app/core/errors.py). */
export const SERVER_ERROR_DETAIL = "An unexpected error occurred. Quote the request ID when reporting it.";

// The SPA (localhost:5173) calls the API cross-origin (127.0.0.1:8000), so a
// synthetic response must carry CORS headers or the browser rejects it.
const CORS_HEADERS = { "access-control-allow-origin": "*" };

export type Fault =
  /** The backend's own JSON error shape with this status. */
  | { kind: "json-error"; status: number; detail?: string }
  /** A gateway page (non-JSON body), as a proxy or load balancer sends. */
  | { kind: "gateway-error"; status: 502 | 503 | 504 }
  /** The connection fails: no HTTP response at all. */
  | { kind: "network-down" };

export interface FaultHandle {
  /** How many requests the fault has answered so far. */
  hits(): number;
  /** Remove the fault: later requests reach the real backend. */
  heal(): Promise<void>;
}

export interface HeldRequests {
  /** Resolves when the first matching request reaches the network layer. */
  arrived: Promise<void>;
  /** Let every held and later request continue to the real backend. */
  release(): void;
  heal(): Promise<void>;
}

type UrlMatcher = string | RegExp;

function matchesMethod(request: Request, method?: string): boolean {
  return !method || request.method().toUpperCase() === method.toUpperCase();
}

async function answer(route: Route, fault: Fault): Promise<void> {
  if (fault.kind === "network-down") {
    await route.abort("failed");
    return;
  }
  if (fault.kind === "gateway-error") {
    await route.fulfill({
      status: fault.status,
      headers: CORS_HEADERS,
      contentType: "text/html",
      body: `<html><body><h1>${fault.status} Gateway Error</h1></body></html>`,
    });
    return;
  }
  await route.fulfill({
    status: fault.status,
    headers: CORS_HEADERS,
    contentType: "application/json",
    body: JSON.stringify({
      detail: fault.detail ?? SERVER_ERROR_DETAIL,
      error_code: fault.status === 503 ? "SERVICE_UNAVAILABLE" : "INTERNAL_SERVER_ERROR",
      request_id: "req_fault_injection",
    }),
  });
}

/** Answer every matching request with `fault` until heal() is called. */
export async function injectFault(
  page: Page,
  url: UrlMatcher,
  fault: Fault,
  options: { method?: string } = {},
): Promise<FaultHandle> {
  let hits = 0;
  const handler = async (route: Route) => {
    if (!matchesMethod(route.request(), options.method)) {
      await route.fallback();
      return;
    }
    hits += 1;
    await answer(route, fault);
  };
  await page.route(url, handler);
  return {
    hits: () => hits,
    heal: () => page.unroute(url, handler),
  };
}

/**
 * Hold matching requests (a slow backend) until release() is called. The
 * test controls the delay, so it can assert the loading state without a
 * fixed sleep, then let the real response through.
 */
export async function holdRequests(
  page: Page,
  url: UrlMatcher,
  options: { method?: string } = {},
): Promise<HeldRequests> {
  let markArrived!: () => void;
  let release!: () => void;
  const arrived = new Promise<void>((resolve) => (markArrived = resolve));
  const released = new Promise<void>((resolve) => (release = resolve));
  const handler = async (route: Route) => {
    if (!matchesMethod(route.request(), options.method)) {
      await route.fallback();
      return;
    }
    markArrived();
    await released;
    await route.continue();
  };
  await page.route(url, handler);
  return { arrived, release, heal: () => page.unroute(url, handler) };
}

/** Let React commit the state update that follows a settled fetch. */
export async function settleUi(page: Page): Promise<void> {
  await page.evaluate(
    () => new Promise<void>((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))),
  );
}

/**
 * A list that failed to load when the view opened (known gaps DV-KG-01..03).
 *
 * Two states are accepted, because the frontend fix may merge before or after
 * this spec: today the view shows no error and an empty list; with the views'
 * load-error panel (frontend PR #188) it shows `loadErrorTestId` with a Retry
 * button (`<loadErrorTestId>-retry`). The caller still asserts the empty list.
 *
 * Returns the Retry button when the panel is shown, otherwise null (the only
 * recovery is reloading the page). Call it after the faulted response settled.
 */
export async function failedListLoad(page: Page, loadErrorTestId: string): Promise<Locator | null> {
  const panel = page.getByTestId(loadErrorTestId);
  // Give the panel a short window to render; absent after it means today's state.
  await panel.waitFor({ state: "visible", timeout: 2000 }).catch(() => undefined);
  if ((await panel.count()) === 0) return null;
  await expect(panel).toBeVisible();
  const retry = page.getByTestId(`${loadErrorTestId}-retry`);
  await expect(retry).toBeVisible();
  return retry;
}
