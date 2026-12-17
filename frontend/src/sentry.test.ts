import type { ErrorEvent } from "@sentry/react";
import type * as SentryReact from "@sentry/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

type InitOptions = NonNullable<Parameters<typeof SentryReact.init>[0]>;

const sentryMock = vi.hoisted(() => ({
  init: vi.fn<(options: InitOptions) => void>(),
  captureException: vi.fn(),
  browserTracingIntegration: vi.fn(() => ({ name: "BrowserTracing" })),
}));

vi.mock("@sentry/react", () => sentryMock);

// Fake values only: no real DSN is used anywhere.
const FAKE_DSN = "https://publickey@o0.ingest.sentry.io/0";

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
