import type { ErrorEvent } from "@sentry/react";

// Frontend error monitoring (task S-FE-SENTRY). Off unless the build sets
// VITE_SENTRY_DSN, which is the default in dev, CI and preview. Like
// WebAnalytics.tsx, the package is loaded lazily, so a build with Sentry off
// never downloads it and the main bundle does not grow.

type SentryModule = typeof import("@sentry/react");

type SentryEnv = Pick<ImportMetaEnv, "MODE" | "VITE_SENTRY_DSN" | "VITE_SENTRY_ENVIRONMENT">;

let sentry: SentryModule | null = null;
let started = false;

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
    return true;
  } catch (error) {
    // Monitoring must never break the app.
    console.warn("Sentry could not start", error);
    return false;
  }
}

/** Reports a render error that an ErrorBoundary caught. Does nothing while Sentry is off. */
export function reportRenderError(error: Error, componentStack?: string | null): void {
  sentry?.captureException(error, { contexts: { react: { componentStack } } });
}
