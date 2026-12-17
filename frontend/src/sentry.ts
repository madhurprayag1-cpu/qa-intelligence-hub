import type { ErrorEvent } from "@sentry/react";

// Frontend error monitoring (task S-FE-SENTRY). Off unless the build sets
// VITE_SENTRY_DSN, which is the default in dev, CI and preview. Like
// WebAnalytics.tsx, the package is loaded lazily, so a build with Sentry off
// never downloads it and the main bundle does not grow.

type SentryModule = typeof import("@sentry/react");

type SentryEnv = Pick<ImportMetaEnv, "MODE" | "VITE_SENTRY_DSN" | "VITE_SENTRY_ENVIRONMENT">;

let sentry: SentryModule | null = null;
let started = false;

// Render errors caught while the lazy import is still loading (main.tsx does not
// wait for initSentry before the first render). Only used while init is in
// flight with a DSN set, capped so it cannot grow, and emptied when init ends.
const MAX_QUEUED_RENDER_ERRORS = 10;
type QueuedRenderError = { error: Error; componentStack?: string | null };
let loading = false;
let queue: QueuedRenderError[] = [];

function captureRenderError(module: SentryModule, { error, componentStack }: QueuedRenderError): void {
  module.captureException(error, { contexts: { react: { componentStack } } });
}

/** Removes data that can identify the user: request cookies and headers, user IP and email. */
export function scrubEvent(event: ErrorEvent): ErrorEvent {
  if (event.request) {
    delete event.request.cookies;
    delete event.request.headers;
  }
  if (event.user) {
    delete event.user.ip_address;
    delete event.user.email;
  }
  return event;
}

/**
 * Starts Sentry once, when VITE_SENTRY_DSN is set. Resolves true when it
 * started, false when it is off or already started. Never throws.
 */
export async function initSentry(env: SentryEnv = import.meta.env): Promise<boolean> {
  const dsn = env.VITE_SENTRY_DSN?.trim();
  if (!dsn || started) return false;
  started = true;
  loading = true;
  try {
    const module = await import("@sentry/react");
    module.init({
      dsn,
      environment: env.VITE_SENTRY_ENVIRONMENT?.trim() || env.MODE,
      // SDK v11 replaced `sendDefaultPii` with `dataCollection`. These settings
      // are the "no default PII" choice: no user info (so no IP inference), no
      // cookies, headers, bodies or URL query parameters.
      dataCollection: {
        userInfo: false,
        cookies: false,
        httpHeaders: false,
        httpBodies: [],
        urlQueryParams: false,
      },
      tracesSampleRate: 0.05,
      // No session replay: no replay integration is added and both rates are 0.
      replaysSessionSampleRate: 0,
      replaysOnErrorSampleRate: 0,
      integrations: [module.browserTracingIntegration()],
      // Defence in depth on top of dataCollection.
      beforeSend: (event) => scrubEvent(event),
    });
    sentry = module;
    const early = queue;
    queue = [];
    for (const item of early) captureRenderError(module, item);
    return true;
  } catch (error) {
    // Monitoring must never break the app. Early errors are dropped.
    queue = [];
    console.warn("Sentry could not start", error);
    return false;
  } finally {
    loading = false;
  }
}

/**
 * Reports a render error that an ErrorBoundary caught. While Sentry is still
 * loading, the error is queued (at most 10) and sent once it is ready. Does
 * nothing while Sentry is off.
 */
export function reportRenderError(error: Error, componentStack?: string | null): void {
  if (sentry) {
    captureRenderError(sentry, { error, componentStack });
  } else if (loading && queue.length < MAX_QUEUED_RENDER_ERRORS) {
    queue.push({ error, componentStack });
  }
}

/** Number of render errors waiting for Sentry to load (for tests). */
export function queuedRenderErrorCount(): number {
  return queue.length;
}
