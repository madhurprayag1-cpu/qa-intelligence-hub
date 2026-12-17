import type { ErrorEvent } from "@sentry/react";
import type * as SentryReact from "@sentry/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

type InitOptions = NonNullable<Parameters<typeof SentryReact.init>[0]>;

const sentryMock = vi.hoisted(() => ({
  init: vi.fn<(options: InitOptions) => void>(),
  captureException: vi.fn<(error: unknown, hint?: unknown) => void>(),
  browserTracingIntegration: vi.fn(() => ({ name: "BrowserTracing" })),
}));

vi.mock("@sentry/react", () => sentryMock);

// Fake values only: no real DSN is used anywhere.
const FAKE_DSN = "https://publickey@example.test/0";

/** The options object passed to the one Sentry.init call. */
function initOptions(): InitOptions {
  const options = sentryMock.init.mock.calls[0]?.[0];
  if (!options) throw new Error("Sentry.init was not called");
  return options;
}

async function freshModule() {
  vi.resetModules();
  return import("./sentry");
}

beforeEach(() => {
  sentryMock.init.mockReset();
  sentryMock.captureException.mockReset();
  vi.doMock("@sentry/react", () => sentryMock);
});

describe("initSentry when VITE_SENTRY_DSN is not set", () => {
  it("does not call Sentry.init when the DSN is missing", async () => {
    const { initSentry } = await freshModule();
    await expect(initSentry({ MODE: "production" })).resolves.toBe(false);
    expect(sentryMock.init).not.toHaveBeenCalled();
  });

  it("does not call Sentry.init when the DSN is empty or blank", async () => {
    const { initSentry } = await freshModule();
    await expect(initSentry({ MODE: "production", VITE_SENTRY_DSN: "" })).resolves.toBe(false);
    await expect(initSentry({ MODE: "production", VITE_SENTRY_DSN: "   " })).resolves.toBe(false);
    expect(sentryMock.init).not.toHaveBeenCalled();
  });

  it("does not report caught render errors", async () => {
    const { initSentry, reportRenderError } = await freshModule();
    await initSentry({ MODE: "test" });
    reportRenderError(new Error("boom"), "at View");
    expect(sentryMock.captureException).not.toHaveBeenCalled();
  });
});

describe("initSentry when VITE_SENTRY_DSN is set", () => {
  it("calls Sentry.init with the DSN, no default PII (v11 dataCollection), 5% traces and no replay", async () => {
    const { initSentry } = await freshModule();
    await expect(initSentry({ MODE: "production", VITE_SENTRY_DSN: FAKE_DSN })).resolves.toBe(true);
    expect(sentryMock.init).toHaveBeenCalledTimes(1);
    const options = initOptions();
    expect(options).toMatchObject({
      dsn: FAKE_DSN,
      environment: "production",
      dataCollection: {
        userInfo: false,
        cookies: false,
        httpHeaders: false,
        httpBodies: [],
        urlQueryParams: false,
      },
      tracesSampleRate: 0.05,
      replaysSessionSampleRate: 0,
      replaysOnErrorSampleRate: 0,
    });
    expect(options).not.toHaveProperty("sendDefaultPii", true);
    expect(typeof options.beforeSend).toBe("function");
  });

  it("uses VITE_SENTRY_ENVIRONMENT over MODE when it is set", async () => {
    const { initSentry } = await freshModule();
    await initSentry({ MODE: "production", VITE_SENTRY_DSN: FAKE_DSN, VITE_SENTRY_ENVIRONMENT: "preview" });
    expect(initOptions().environment).toBe("preview");
  });

  it("initialises only once", async () => {
    const { initSentry } = await freshModule();
    const env = { MODE: "production", VITE_SENTRY_DSN: FAKE_DSN };
    await initSentry(env);
    await expect(initSentry(env)).resolves.toBe(false);
    expect(sentryMock.init).toHaveBeenCalledTimes(1);
  });

  it("reports caught render errors with the component stack", async () => {
    const { initSentry, reportRenderError } = await freshModule();
    await initSentry({ MODE: "production", VITE_SENTRY_DSN: FAKE_DSN });
    const error = new Error("boom");
    reportRenderError(error, "at View");
    expect(sentryMock.captureException).toHaveBeenCalledWith(error, {
      contexts: { react: { componentStack: "at View" } },
    });
  });
});

describe("render errors reported while Sentry is still loading", () => {
  it("captures an error reported before the lazy import resolves, once Sentry is ready", async () => {
    const { initSentry, reportRenderError } = await freshModule();
    const ready = initSentry({ MODE: "production", VITE_SENTRY_DSN: FAKE_DSN });
    const error = new Error("early boom");
    reportRenderError(error, "at App");
    expect(sentryMock.captureException).not.toHaveBeenCalled();
    await expect(ready).resolves.toBe(true);
    expect(sentryMock.captureException).toHaveBeenCalledTimes(1);
    expect(sentryMock.captureException).toHaveBeenCalledWith(error, {
      contexts: { react: { componentStack: "at App" } },
    });
  });

  it("keeps at most 10 queued errors (the first 10) and empties the queue after flushing", async () => {
    const { initSentry, reportRenderError, queuedRenderErrorCount } = await freshModule();
    const ready = initSentry({ MODE: "production", VITE_SENTRY_DSN: FAKE_DSN });
    const errors = Array.from({ length: 12 }, (_, i) => new Error(`boom ${i}`));
    for (const error of errors) reportRenderError(error, null);
    expect(queuedRenderErrorCount()).toBe(10);
    await ready;
    expect(sentryMock.captureException).toHaveBeenCalledTimes(10);
    expect(sentryMock.captureException.mock.calls.map((call) => call[0])).toEqual(errors.slice(0, 10));
    expect(queuedRenderErrorCount()).toBe(0);
  });

  it("queues nothing when the DSN is unset, before or after initSentry", async () => {
    const { initSentry, reportRenderError, queuedRenderErrorCount } = await freshModule();
    reportRenderError(new Error("before init"), null);
    expect(queuedRenderErrorCount()).toBe(0);
    const ready = initSentry({ MODE: "production" });
    reportRenderError(new Error("during init"), null);
    expect(queuedRenderErrorCount()).toBe(0);
    await ready;
    reportRenderError(new Error("after init"), null);
    expect(queuedRenderErrorCount()).toBe(0);
    expect(sentryMock.captureException).not.toHaveBeenCalled();
  });

  it("clears the queue and stops queuing when the import fails", async () => {
    vi.resetModules();
    vi.doMock("@sentry/react", () => {
      throw new Error("chunk failed to load");
    });
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    try {
      const { initSentry, reportRenderError, queuedRenderErrorCount } = await import("./sentry");
      const ready = initSentry({ MODE: "production", VITE_SENTRY_DSN: FAKE_DSN });
      reportRenderError(new Error("early boom"), null);
      expect(queuedRenderErrorCount()).toBe(1);
      await expect(ready).resolves.toBe(false);
      expect(queuedRenderErrorCount()).toBe(0);
      reportRenderError(new Error("later boom"), null);
      expect(queuedRenderErrorCount()).toBe(0);
      expect(sentryMock.captureException).not.toHaveBeenCalled();
      expect(warn).toHaveBeenCalledWith("Sentry could not start", expect.anything());
    } finally {
      warn.mockRestore();
    }
  });
});

describe("scrubEvent (beforeSend)", () => {
  it("removes request cookies and headers and the user's IP and email", async () => {
    const { scrubEvent } = await freshModule();
    const event = {
      type: undefined,
      request: { url: "https://example.test/x", cookies: { session: "fake" }, headers: { Cookie: "fake" } },
      user: { id: "u-1", ip_address: "192.0.2.1", email: "someone@example.test" },
    } as ErrorEvent;
    const result = scrubEvent(event);
    expect(result.request).toEqual({ url: "https://example.test/x" });
    expect(result.user).toEqual({ id: "u-1" });
  });

  it("leaves an event without request or user unchanged", async () => {
    const { scrubEvent } = await freshModule();
    const event = { type: undefined, message: "hi" } as ErrorEvent;
    expect(scrubEvent(event)).toEqual({ type: undefined, message: "hi" });
  });

  it("is the beforeSend hook passed to Sentry.init", async () => {
    const { initSentry } = await freshModule();
    await initSentry({ MODE: "production", VITE_SENTRY_DSN: FAKE_DSN });
    const { beforeSend } = initOptions();
    const event = { type: undefined, request: { cookies: { a: "b" } }, user: { email: "x@example.test" } } as ErrorEvent;
    const scrubbed = (await beforeSend?.(event, {})) ?? null;
    expect(scrubbed?.request?.cookies).toBeUndefined();
    expect(scrubbed?.user?.email).toBeUndefined();
  });
});
