import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { jsonResponse, requestHeader, requestJsonBody, requestUrl, stubFetch } from "../test/fetchMock";
import type { TelecomPlan, TelecomSubscriber } from "../types";
import { READ_ONLY_DEMO_TITLE } from "./ReadOnlyDemoContext";
import { TelecomView } from "./TelecomView";

const SESSION = { access_token: "demo-token", user: { id: 1, email: "demo@example.org", name: "Demo", role: "tester" } };

function plan(id: string, name: string): TelecomPlan {
  return {
    plan_id: id,
    name,
    plan_type: "consumer",
    monthly_fee: 30,
    voice_minutes_included: 500,
    sms_included: 500,
    data_gb_included: 20,
    fup_threshold_gb: 20,
    overage_voice_per_min: 0.05,
    overage_data_per_mb: 0.01,
    roaming_enabled: false,
    throttle_speed_kbps: 128,
  };
}

const PLANS = [plan("PLAN-BASIC", "Basic 5G"), plan("PLAN-MAX", "Max 5G")];

function subscriber(overrides: Partial<TelecomSubscriber> = {}): TelecomSubscriber {
  return {
    subscriber_id: "SUB-15550100042",
    msisdn: "+15550100042",
    sim: { iccid: "8901***0720", imsi: "3104*****6789" },
    plan: PLANS[1]!,
    status: "active",
    balance: 50,
    roaming_allowed: true,
    ...overrides,
  };
}

type Handler = (url: string, init?: RequestInit) => Response | undefined;

/** Plans answer with PLANS, a provision echoes a subscriber, anything unrouted 404s. */
function stubTelecom(extra: Handler = () => undefined) {
  return stubFetch((url, init) => {
    const routed = extra(url, init);
    if (routed) return routed;
    const method = init?.method ?? "GET";
    if (url.endsWith("/auth/demo-session")) return jsonResponse(SESSION);
    if (method === "GET" && url.endsWith("/telecom/plans")) return jsonResponse(PLANS);
    if (method === "POST" && url.endsWith("/telecom/subscribers")) return jsonResponse(subscriber(), 201);
    if (method === "GET" && url.endsWith("/cdrs")) return jsonResponse([]);
    return jsonResponse({ detail: `unrouted ${method} ${url}` }, 404);
  });
}

function callsTo(fetchMock: ReturnType<typeof stubFetch>, method: string, pathEnd: string) {
  return fetchMock.mock.calls.filter(
    ([url, init]) => (init?.method ?? "GET") === method && requestUrl(url).endsWith(pathEnd),
  );
}

/** Provisions the default line so the subscriber-only forms are enabled. */
async function provision(user: ReturnType<typeof userEvent.setup>) {
  await screen.findByTestId("plan-card-PLAN-MAX");
  await user.click(screen.getByTestId("submit-provision-btn"));
  await screen.findByTestId("active-subscriber-card");
}

describe("TelecomView plans", () => {
  it("shows a loading skeleton, then the plans from the API with the first one selected", async () => {
    stubTelecom();

    render(<TelecomView />);

    expect(screen.getByTestId("plans-loading")).toHaveAttribute("aria-busy", "true");
    expect(await screen.findByTestId("plan-card-PLAN-BASIC")).toHaveTextContent("Basic 5G");
    expect(screen.getByTestId("plan-card-PLAN-BASIC")).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByTestId("plan-card-PLAN-MAX")).toHaveAttribute("aria-pressed", "false");
    expect(screen.queryByTestId("plans-loading")).not.toBeInTheDocument();
  });

  it("selects a plan with a click or the keyboard", async () => {
    stubTelecom();
    const user = userEvent.setup();

    render(<TelecomView />);
    const max = await screen.findByTestId("plan-card-PLAN-MAX");

    max.focus();
    await user.keyboard("{Enter}");
    expect(max).toHaveAttribute("aria-pressed", "true");

    await user.click(screen.getByTestId("plan-card-PLAN-BASIC"));
    expect(screen.getByTestId("plan-card-PLAN-BASIC")).toHaveAttribute("aria-pressed", "true");
    expect(max).toHaveAttribute("aria-pressed", "false");
  });

  it("shows an error with a retry, not invented plans, when plans fail to load", async () => {
    let plansUp = false;
    const fetchMock = stubTelecom((url) =>
      url.endsWith("/telecom/plans") && !plansUp ? jsonResponse({ detail: "tariff engine down" }, 500) : undefined,
    );
    const user = userEvent.setup();

    render(<TelecomView />);

    const error = await screen.findByTestId("plans-load-error");
    expect(error).toHaveTextContent("Plans unavailable");
    expect(error).toHaveTextContent("tariff engine down");
    expect(screen.queryByTestId("plan-card-PLAN-BASIC")).not.toBeInTheDocument();

    plansUp = true;
    await user.click(screen.getByTestId("plans-load-error-retry"));

    expect(await screen.findByTestId("plan-card-PLAN-BASIC")).toBeInTheDocument();
    expect(screen.queryByTestId("plans-load-error")).not.toBeInTheDocument();
    expect(callsTo(fetchMock, "GET", "/telecom/plans")).toHaveLength(2);
  });

  it("reloads the plans from the banner button", async () => {
    const fetchMock = stubTelecom();
    const user = userEvent.setup();

    render(<TelecomView />);
    await screen.findByTestId("plan-card-PLAN-BASIC");
    await user.click(screen.getByTestId("telecom-refresh-btn"));

    await waitFor(() => expect(callsTo(fetchMock, "GET", "/telecom/plans")).toHaveLength(2));
  });
});

describe("TelecomView read-only demo mode", () => {
  it("disables provisioning, lifecycle, SIM swap and rating", async () => {
    const fetchMock = stubTelecom();

    render(<TelecomView readOnlyDemo />);
    await screen.findByTestId("plan-card-PLAN-BASIC");

    for (const testId of ["submit-provision-btn", "submit-transition-btn", "submit-swap-btn", "submit-cdr-btn"]) {
      const button = screen.getByTestId(testId);
      expect(button).toBeDisabled();
      expect(button).toHaveAttribute("title", READ_ONLY_DEMO_TITLE);
    }
    expect(callsTo(fetchMock, "POST", "/telecom/subscribers")).toHaveLength(0);
  });
});

describe("TelecomView main actions", () => {
  it("provisions a line on the selected plan and loads its usage history", async () => {
    const fetchMock = stubTelecom();
    const user = userEvent.setup();

    render(<TelecomView />);
    await user.click(await screen.findByTestId("plan-card-PLAN-MAX"));
    await user.clear(screen.getByTestId("input-subscriber-balance"));
    await user.type(screen.getByTestId("input-subscriber-balance"), "25");
    await user.click(screen.getByTestId("checkbox-roaming"));
    await user.click(screen.getByTestId("submit-provision-btn"));

    expect(await screen.findByTestId("telecom-success-banner")).toHaveTextContent(
      "Subscriber line +15550100042 provisioned successfully on Max 5G ($50.00 balance).",
    );
    expect(screen.getByTestId("subscriber-imsi")).toHaveTextContent("3104*****6789");
    expect(screen.getByTestId("subscriber-balance")).toHaveTextContent("$50.00");
    const [[, init]] = callsTo(fetchMock, "POST", "/telecom/subscribers") as [[string, RequestInit]];
    expect(requestJsonBody(init)).toMatchObject({
      subscriber_id: "SUB-15550100042",
      msisdn: "+15550100042",
      plan: { plan_id: "PLAN-MAX" },
      balance: 25,
      roaming_allowed: false,
    });
    await waitFor(() => expect(callsTo(fetchMock, "GET", "/cdrs")).toHaveLength(1));
    // The swap form follows the provisioned line.
    expect(screen.getByTestId("input-swap-msisdn")).toHaveValue("+15550100042");
  });

  it("pre-fills MSISDNs that the API's E.164 check accepts, so the default provision is not a 422", async () => {
    // Mirrors domains/telecom/models.py Subscriber.validate_msisdn: a leading "+" and digits only.
    // E.164 also caps the number at 15 digits and never starts with 0.
    const e164 = /^\+[1-9]\d{6,14}$/;
    const fetchMock = stubTelecom();
    const user = userEvent.setup();

    render(<TelecomView />);
    await screen.findByTestId("plan-card-PLAN-MAX");
    expect(screen.getByTestId("input-msisdn")).toHaveValue("+15550100042");
    expect(screen.getByTestId<HTMLInputElement>("input-msisdn").value).toMatch(e164);
    expect(screen.getByTestId<HTMLInputElement>("input-swap-msisdn").value).toMatch(e164);

    await user.click(screen.getByTestId("submit-provision-btn"));
    await screen.findByTestId("active-subscriber-card");
    const [[, init]] = callsTo(fetchMock, "POST", "/telecom/subscribers") as [[string, RequestInit]];
    expect((requestJsonBody(init) as { msisdn: string }).msisdn).toMatch(e164);
  });

  it("shows the API error when provisioning fails", async () => {
    stubTelecom((url, init) =>
      init?.method === "POST" && url.endsWith("/telecom/subscribers")
        ? jsonResponse({ detail: "MSISDN already provisioned" }, 409)
        : undefined,
    );
    const user = userEvent.setup();

    render(<TelecomView />);
    await screen.findByTestId("plan-card-PLAN-BASIC");
    await user.click(screen.getByTestId("submit-provision-btn"));

    expect(await screen.findByTestId("telecom-error-banner")).toHaveTextContent("MSISDN already provisioned");
    expect(screen.queryByTestId("active-subscriber-card")).not.toBeInTheDocument();
  });

  it("keeps the subscriber-only actions disabled until a line exists", async () => {
    stubTelecom();

    render(<TelecomView />);
    await screen.findByTestId("plan-card-PLAN-BASIC");

    expect(screen.getByTestId("submit-transition-btn")).toBeDisabled();
    expect(screen.getByTestId("inspect-cpni-btn")).toBeDisabled();
    expect(screen.getByTestId("submit-cdr-btn")).toBeDisabled();
    fireEvent.submit(screen.getByTestId("cdr-rating-form"));
    expect(await screen.findByTestId("telecom-error-banner")).toHaveTextContent(
      "Provision or select a subscriber line first.",
    );
  });

  it("moves the line to a new lifecycle status", async () => {
    const fetchMock = stubTelecom((url, init) =>
      init?.method === "POST" && url.endsWith("/status") ? jsonResponse(subscriber({ status: "suspended" })) : undefined,
    );
    const user = userEvent.setup();

    render(<TelecomView />);
    await provision(user);
    await user.selectOptions(screen.getByTestId("select-sub-status"), "SUSPENDED");
    await user.click(screen.getByTestId("submit-transition-btn"));

    expect(await screen.findByTestId("telecom-success-banner")).toHaveTextContent(
      "Subscriber +15550100042 transitioned to status: suspended.",
    );
    expect(screen.getByTestId("subscriber-status")).toHaveTextContent("STATUS: suspended");
    const [[url, init]] = callsTo(fetchMock, "POST", "/status") as [[string, RequestInit]];
    expect(url).toContain(encodeURIComponent("+15550100042"));
    expect(requestJsonBody(init)).toEqual({ target_status: "SUSPENDED" });
  });

  it("reports a CPNI leak when the profile carries a diagnostic trace", async () => {
    const fetchMock = stubTelecom((url, init) =>
      (init?.method ?? "GET") === "GET" && url.endsWith(encodeURIComponent("+15550100042"))
        ? jsonResponse(
            subscriber({
              _diagnostic_trace: { unmasked_imsi: "310410123456789", unmasked_iccid: "89014103211118510720" },
            } as Partial<TelecomSubscriber>),
          )
        : undefined,
    );
    const user = userEvent.setup();

    render(<TelecomView />);
    await provision(user);
    await user.selectOptions(screen.getByTestId("select-cpni-defect"), "DEF-TC-006");
    await user.click(screen.getByTestId("inspect-cpni-btn"));

    expect(await screen.findByTestId("cpni-leak-alert")).toHaveTextContent("310410123456789");
    expect(screen.getByTestId("telecom-success-banner")).toHaveTextContent("CPNI DIAGNOSTIC LEAK");
    const profileCalls = fetchMock.mock.calls.filter(
      ([url, init]) => (init?.method ?? "GET") === "GET" && requestUrl(url).endsWith(encodeURIComponent("+15550100042")),
    ) as Array<[string, RequestInit]>;
    expect(requestHeader(profileCalls[0]?.[1], "X-Simulate-Defect")).toBe("DEF-TC-006");
  });

  it("confirms masking when the profile has no diagnostic trace", async () => {
    stubTelecom((url, init) =>
      (init?.method ?? "GET") === "GET" && url.endsWith(encodeURIComponent("+15550100042"))
        ? jsonResponse(subscriber())
        : undefined,
    );
    const user = userEvent.setup();

    render(<TelecomView />);
    await provision(user);
    await user.click(screen.getByTestId("inspect-cpni-btn"));

    expect(await screen.findByTestId("telecom-success-banner")).toHaveTextContent("CPNI COMPLIANT");
    expect(screen.queryByTestId("cpni-leak-alert")).not.toBeInTheDocument();
  });

  it("swaps the SIM and shows that the old card was deactivated", async () => {
    const fetchMock = stubTelecom((url, init) => {
      if (init?.method === "POST" && url.endsWith("/sim-swap")) {
        return jsonResponse({ status: "COMPLETED", twin_sim_active: false, old_iccid_deactivated: true });
      }
      if ((init?.method ?? "GET") === "GET" && url.endsWith(encodeURIComponent("+15550100042"))) {
        return jsonResponse(subscriber({ sim: { iccid: "8901***0999", imsi: "3104*****9999" } }));
      }
      return undefined;
    });
    const user = userEvent.setup();

    render(<TelecomView />);
    await screen.findByTestId("plan-card-PLAN-BASIC");
    await user.click(screen.getByTestId("submit-swap-btn"));

    expect(await screen.findByTestId("sim-swap-status")).toHaveTextContent("STATUS: COMPLETED");
    expect(screen.getByTestId("swap-result-box")).toHaveTextContent("OLD SIM DEACTIVATED");
    expect(screen.getByTestId("telecom-success-banner")).toHaveTextContent("SIM Swap Completed for +15550100042");
    expect(await screen.findByTestId("subscriber-imsi")).toHaveTextContent("3104*****9999");
    const [[, init]] = callsTo(fetchMock, "POST", "/sim-swap") as [[string, RequestInit]];
    expect(requestJsonBody(init)).toEqual({ new_iccid: "89014103299998510999", new_imsi: "310410999999999" });
  });

  it("flags a twin SIM race and says when the line could not be reloaded", async () => {
    stubTelecom((url, init) => {
      if (init?.method === "POST" && url.endsWith("/sim-swap")) {
        return jsonResponse({ status: "COMPLETED", twin_sim_active: true });
      }
      if ((init?.method ?? "GET") === "GET" && url.endsWith(encodeURIComponent("+15550100042"))) {
        return jsonResponse({ detail: "subscriber store offline" }, 503);
      }
      return undefined;
    });
    const user = userEvent.setup();

    render(<TelecomView />);
    await screen.findByTestId("plan-card-PLAN-BASIC");
    await user.selectOptions(screen.getByTestId("select-swap-defect"), "SIM_SWAP_RACE");
    await user.click(screen.getByTestId("submit-swap-btn"));

    expect(await screen.findByTestId("swap-result-box")).toHaveTextContent("TWIN SIM ACTIVE");
    expect(await screen.findByTestId("telecom-error-banner")).toHaveTextContent(
      "SIM swap done, but the subscriber could not be reloaded: subscriber store offline",
    );
  });

  it("rates a CDR, updates the balance and lists the usage history", async () => {
    let rated = false;
    const fetchMock = stubTelecom((url, init) => {
      if (init?.method === "POST" && url.endsWith("/telecom/cdr/rate")) {
        rated = true;
        return jsonResponse({
          cdr_id: "CDR-1",
          msisdn: "+15550100042",
          rated_amount: 1.5,
          billed: true,
          status: "RATED",
          balance_remaining: 48.5,
        });
      }
      if ((init?.method ?? "GET") === "GET" && url.endsWith("/cdrs") && rated) {
        return jsonResponse([
          {
            cdr_id: "CDR-1",
            msisdn: "+15550100042",
            call_type: "voice",
            destination: "+1-555-019-9999",
            duration_seconds: 120,
            bytes_transferred: 0,
            rated_amount: 1.5,
            created_at: "2026-12-15T10:00:00Z",
          },
        ]);
      }
      return undefined;
    });
    const user = userEvent.setup();

    render(<TelecomView />);
    await provision(user);
    await user.selectOptions(screen.getByTestId("select-cdr-type"), "VOICE");
    await user.click(screen.getByTestId("submit-cdr-btn"));

    expect(await screen.findByTestId("cdr-rated-amount")).toHaveTextContent("$1.50");
    expect(screen.getByTestId("cdr-remaining-balance")).toHaveTextContent("$48.50");
    expect(screen.getByTestId("subscriber-balance")).toHaveTextContent("$48.50");
    expect(screen.getByTestId("telecom-success-banner")).toHaveTextContent("CDR Rated & Billed: $1.50 charged.");
    const history = await screen.findByTestId("cdr-history-table");
    expect(history).toHaveTextContent("CDR-1");
    expect(history).toHaveTextContent("120s");
    const [[, init]] = callsTo(fetchMock, "POST", "/telecom/cdr/rate") as [[string, RequestInit]];
    expect(requestJsonBody(init)).toMatchObject({ cdr: { msisdn: "+15550100042", call_type: "voice" } });
  });

  it("shows an error with a retry when the usage history fails to load", async () => {
    stubTelecom((url, init) =>
      (init?.method ?? "GET") === "GET" && url.endsWith("/cdrs") ? jsonResponse({ detail: "CDR store down" }, 500) : undefined,
    );
    const user = userEvent.setup();

    render(<TelecomView />);
    await provision(user);

    const error = await screen.findByTestId("cdrs-load-error");
    expect(error).toHaveTextContent("Usage history unavailable");
    expect(error).toHaveTextContent("CDR store down");
    expect(screen.getByTestId("cdrs-load-error-retry")).toBeInTheDocument();
  });
});
