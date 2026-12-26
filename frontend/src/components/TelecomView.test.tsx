import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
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

// A random source that always answers 0.5, so the form's generated identifiers
// are known: area code 356 of 712 ("600"), then every random digit is 5.
const HALF = () => 0.5;
const HALF_MSISDN = "+16005550155";
const HALF_SWAP_ICCID = "89001015555555555555";
const HALF_SWAP_IMSI = "001015555555555";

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

    render(<TelecomView randomSource={HALF} />);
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
      subscriber_id: "SUB-16005550155",
      msisdn: HALF_MSISDN,
      sim: { iccid: "89001015555555555555", imsi: "001015555555555" },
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

  /** Answers the provision with a line in the given status, and a status change with the status that was sent. */
  function stubLine(status: string) {
    return stubTelecom((url, init) => {
      if (init?.method !== "POST") return undefined;
      if (url.endsWith("/telecom/subscribers")) return jsonResponse(subscriber({ status }), 201);
      if (!url.endsWith("/status")) return undefined;
      const { target_status: sent } = requestJsonBody(init) as { target_status: string };
      return jsonResponse(subscriber({ status: sent }));
    });
  }

  function offeredStatuses() {
    return within(screen.getByTestId("select-sub-status")).getAllByRole("option").map((option) => option.textContent);
  }

  it.each([
    ["suspended", "ACTIVE", "active"],
    ["active", "SUSPENDED", "suspended"],
    ["active", "BARRED", "barred"],
    ["active", "CANCELLED", "cancelled"],
    ["cancelled", "TERMINATED", "terminated"],
  ])("moves a line from %s to %s with the value the API accepts", async (from, choice, sent) => {
    const fetchMock = stubLine(from);
    const user = userEvent.setup();

    render(<TelecomView />);
    await provision(user);
    await user.selectOptions(screen.getByTestId("select-sub-status"), choice);
    await user.click(screen.getByTestId("submit-transition-btn"));

    expect(await screen.findByTestId("telecom-success-banner")).toHaveTextContent(
      `Subscriber +15550100042 transitioned to status: ${sent}.`,
    );
    expect(screen.getByTestId("subscriber-status")).toHaveTextContent(`STATUS: ${sent}`);
    const [[url, init]] = callsTo(fetchMock, "POST", "/status") as [[string, RequestInit]];
    expect(url).toContain(encodeURIComponent("+15550100042"));
    expect(requestJsonBody(init)).toEqual({ target_status: sent });
  });

  it.each([
    ["pending_activation", ["ACTIVE", "CANCELLED"]],
    ["active", ["SUSPENDED", "BARRED", "CANCELLED"]],
    ["suspended", ["ACTIVE", "BARRED", "CANCELLED"]],
    ["barred", ["ACTIVE", "TERMINATED"]],
    ["cancelled", ["TERMINATED"]],
  ])("offers a line in status %s only the statuses that can follow", async (status, offered) => {
    stubLine(status);
    const user = userEvent.setup();

    render(<TelecomView />);
    await provision(user);

    expect(offeredStatuses()).toEqual(offered);
    expect(screen.getByTestId("submit-transition-btn")).toBeEnabled();
  });

  it("offers nothing after terminated, and every status when the state machine defect is on", async () => {
    const fetchMock = stubLine("terminated");
    const user = userEvent.setup();

    render(<TelecomView />);
    await provision(user);
    expect(offeredStatuses()).toEqual(["No further status"]);
    expect(screen.getByTestId("submit-transition-btn")).toBeDisabled();

    await user.selectOptions(screen.getByTestId("select-lifecycle-defect"), "DEF-TC-005");
    expect(offeredStatuses()).toEqual([
      "PENDING_ACTIVATION",
      "ACTIVE",
      "SUSPENDED",
      "BARRED",
      "CANCELLED",
      "TERMINATED",
    ]);
    await user.selectOptions(screen.getByTestId("select-sub-status"), "ACTIVE");
    await user.click(screen.getByTestId("submit-transition-btn"));

    expect(await screen.findByTestId("telecom-success-banner")).toHaveTextContent("transitioned to status: active");
    const [[, init]] = callsTo(fetchMock, "POST", "/status") as [[string, RequestInit]];
    expect(requestHeader(init, "X-Simulate-Defect")).toBe("DEF-TC-005");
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
        ? jsonResponse(subscriber({ sim: { ...subscriber().sim, imsi: "310410*********", puk_code: "********" } }))
        : undefined,
    );
    const user = userEvent.setup();

    render(<TelecomView />);
    await provision(user);
    await user.click(screen.getByTestId("inspect-cpni-btn"));

    expect(await screen.findByTestId("telecom-success-banner")).toHaveTextContent("Numbers masked");
    expect(screen.queryByTestId("cpni-leak-alert")).not.toBeInTheDocument();
  });

  it("does not claim masking when the profile shows the full IMSI", async () => {
    stubTelecom((url, init) =>
      (init?.method ?? "GET") === "GET" && url.endsWith(encodeURIComponent("+15550100042"))
        ? jsonResponse(subscriber({ sim: { ...subscriber().sim, imsi: "310410123456789", puk_code: "********" } }))
        : undefined,
    );
    const user = userEvent.setup();

    render(<TelecomView />);
    await provision(user);
    await user.click(screen.getByTestId("inspect-cpni-btn"));

    expect(await screen.findByTestId("telecom-error-banner")).toHaveTextContent("Not masked");
    expect(screen.queryByTestId("telecom-success-banner")).not.toBeInTheDocument();
  });

  it("swaps the SIM and shows that the old card was deactivated", async () => {
    const fetchMock = stubTelecom((url, init) => {
      if (init?.method === "POST" && url.endsWith("/sim-swap")) {
        return jsonResponse({ status: "COMPLETED", twin_sim_active: false, old_iccid_deactivated: true });
      }
      if ((init?.method ?? "GET") === "GET" && url.endsWith(encodeURIComponent(HALF_MSISDN))) {
        return jsonResponse(subscriber({ sim: { iccid: "8901***0999", imsi: "3104*****9999" } }));
      }
      return undefined;
    });
    const user = userEvent.setup();

    render(<TelecomView randomSource={HALF} />);
    await screen.findByTestId("plan-card-PLAN-BASIC");
    await user.click(screen.getByTestId("submit-swap-btn"));

    expect(await screen.findByTestId("sim-swap-status")).toHaveTextContent("STATUS: COMPLETED");
    expect(screen.getByTestId("swap-result-box")).toHaveTextContent("OLD SIM DEACTIVATED");
    expect(screen.getByTestId("telecom-success-banner")).toHaveTextContent(`SIM Swap Completed for ${HALF_MSISDN}`);
    expect(await screen.findByTestId("subscriber-imsi")).toHaveTextContent("3104*****9999");
    const [[, init]] = callsTo(fetchMock, "POST", "/sim-swap") as [[string, RequestInit]];
    expect(requestJsonBody(init)).toEqual({ new_iccid: HALF_SWAP_ICCID, new_imsi: HALF_SWAP_IMSI });
  });

  it("flags a twin SIM race and says when the line could not be reloaded", async () => {
    stubTelecom((url, init) => {
      if (init?.method === "POST" && url.endsWith("/sim-swap")) {
        return jsonResponse({ status: "COMPLETED", twin_sim_active: true });
      }
      if ((init?.method ?? "GET") === "GET" && url.endsWith(encodeURIComponent(HALF_MSISDN))) {
        return jsonResponse({ detail: "subscriber store offline" }, 503);
      }
      return undefined;
    });
    const user = userEvent.setup();

    render(<TelecomView randomSource={HALF} />);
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

/** Deterministic stand-in for the random source: a small linear congruential generator. */
function seededRandom(seed: number): () => number {
  let state = seed >>> 0;
  return () => {
    state = (Math.imul(state, 1664525) + 1013904223) >>> 0;
    return state / 2 ** 32;
  };
}

/** The provisioning and SIM-swap identifiers the form starts with. */
function formIdentifiers(container: HTMLElement) {
  const value = (testId: string) => container.querySelector<HTMLInputElement>(`[data-testid="${testId}"]`)!.value;
  return {
    msisdn: value("input-msisdn"),
    iccid: value("input-iccid"),
    imsi: value("input-imsi"),
    swapMsisdn: value("input-swap-msisdn"),
    swapIccid: value("input-swap-iccid"),
    swapImsi: value("input-swap-imsi"),
  };
}

describe("TelecomView default identifiers (no 409 for the next user)", () => {
  it("gives each form instance its own MSISDN, ICCID and IMSI", async () => {
    // Every one of these is UNIQUE in telecom_subscribers, so a shared default
    // makes the second user's default Provision (or SIM swap) answer 409.
    stubTelecom();
    const first = render(<TelecomView randomSource={seededRandom(1)} />);
    const second = render(<TelecomView randomSource={seededRandom(2)} />);
    await waitFor(() => expect(first.container.querySelector('[data-testid="plan-card-PLAN-MAX"]')).not.toBeNull());

    const a = formIdentifiers(first.container);
    const b = formIdentifiers(second.container);
    expect(a.msisdn).not.toBe(b.msisdn);
    expect(a.iccid).not.toBe(b.iccid);
    expect(a.imsi).not.toBe(b.imsi);
    expect(a.swapIccid).not.toBe(b.swapIccid);
    expect(a.swapImsi).not.toBe(b.swapImsi);
  });

  it("generates identifiers that the API validators accept, in the fictional ranges", () => {
    // Mirrors domains/telecom/models.py: Subscriber.validate_msisdn ("+" then
    // digits, 8+ chars), SIMCard.validate_iccid (18-22 digits), validate_imsi (15 digits).
    const apiMsisdn = /^\+\d{7,}$/;
    const apiIccid = /^\d{18,22}$/;
    const apiImsi = /^\d{15}$/;
    // The form's own ranges (same patterns in tests/unit/test_telecom_frontend_msisdn_defaults.py):
    // NANP fictional NXX-555-0100..0199, E.212 test network MCC 001 / MNC 01.
    const fictionalMsisdn = /^\+1[2-9][0-8]\d55501\d\d$/;
    const testIccid = /^8900101\d{13}$/;
    const testImsi = /^00101\d{10}$/;
    stubTelecom();

    // Seeds plus both ends of the random source (0 and a source that answers 1).
    const sources = [...[1, 2, 3, 4, 5, 6, 7, 8].map(seededRandom), () => 0, () => 1];
    const seen = new Set<string>();
    for (const source of sources) {
      const { container, unmount } = render(<TelecomView randomSource={source} />);
      const ids = formIdentifiers(container);
      for (const msisdn of [ids.msisdn, ids.swapMsisdn]) {
        expect(msisdn).toMatch(apiMsisdn);
        expect(msisdn).toMatch(fictionalMsisdn);
        expect(msisdn.slice(3, 5)).not.toBe("11"); // no N11 service code
      }
      for (const iccid of [ids.iccid, ids.swapIccid]) {
        expect(iccid).toMatch(apiIccid);
        expect(iccid).toMatch(testIccid);
      }
      for (const imsi of [ids.imsi, ids.swapImsi]) {
        expect(imsi).toMatch(apiImsi);
        expect(imsi).toMatch(testImsi);
      }
      seen.add(ids.msisdn);
      unmount();
    }
    expect(seen.size).toBe(sources.length);
  });

  it("draws a fresh line when the generated one is already taken (409), and provisions that", async () => {
    // The generated pool is finite and the columns are unique across users, so a
    // generated line can be taken by someone else. Answer 409 once, then echo the body.
    let posts = 0;
    const fetchMock = stubTelecom((url, init) => {
      if (init?.method !== "POST" || !url.endsWith("/telecom/subscribers")) return undefined;
      posts += 1;
      if (posts === 1) return jsonResponse({ detail: "Subscriber +1 is already provisioned" }, 409);
      return jsonResponse({ ...(requestJsonBody(init) as TelecomSubscriber), plan: PLANS[1]!, balance: 50 }, 201);
    });
    const user = userEvent.setup();

    const { container } = render(<TelecomView randomSource={seededRandom(11)} />);
    await screen.findByTestId("plan-card-PLAN-MAX");
    const before = formIdentifiers(container);
    await user.click(screen.getByTestId("submit-provision-btn"));
    await screen.findByTestId("active-subscriber-card");

    const bodies = callsTo(fetchMock, "POST", "/telecom/subscribers").map(
      ([, init]) => requestJsonBody(init) as TelecomSubscriber,
    );
    expect(bodies).toHaveLength(2);
    expect(bodies[0]).toMatchObject({ msisdn: before.msisdn, sim: { iccid: before.iccid, imsi: before.imsi } });
    const retried = bodies[1]!;
    expect(retried.msisdn).not.toBe(before.msisdn);
    expect(retried.sim.iccid).not.toBe(before.iccid);
    expect(retried.sim.imsi).not.toBe(before.imsi);
    // The form shows the line that was provisioned, and no error.
    expect(formIdentifiers(container)).toMatchObject({ msisdn: retried.msisdn, iccid: retried.sim.iccid, imsi: retried.sim.imsi });
    expect(screen.getByTestId("telecom-success-banner")).toHaveTextContent(`Subscriber line ${retried.msisdn} provisioned`);
    expect(screen.queryByTestId("telecom-error-banner")).not.toBeInTheDocument();
  });

  it("stops after 3 generated lines and shows the 409", async () => {
    const fetchMock = stubTelecom((url, init) =>
      init?.method === "POST" && url.endsWith("/telecom/subscribers")
        ? jsonResponse({ detail: "Subscriber is already provisioned" }, 409)
        : undefined,
    );
    const user = userEvent.setup();

    render(<TelecomView randomSource={seededRandom(12)} />);
    await screen.findByTestId("plan-card-PLAN-MAX");
    await user.click(screen.getByTestId("submit-provision-btn"));

    expect(await screen.findByTestId("telecom-error-banner")).toHaveTextContent("already provisioned");
    const msisdns = callsTo(fetchMock, "POST", "/telecom/subscribers").map(
      ([, init]) => (requestJsonBody(init) as TelecomSubscriber).msisdn,
    );
    expect(msisdns).toHaveLength(3);
    expect(new Set(msisdns).size).toBe(3);
  });

  it("never replaces a value the user typed: its 409 is shown as is", async () => {
    const fetchMock = stubTelecom((url, init) =>
      init?.method === "POST" && url.endsWith("/telecom/subscribers")
        ? jsonResponse({ detail: "Subscriber +14155550123 is already provisioned" }, 409)
        : undefined,
    );
    const user = userEvent.setup();

    render(<TelecomView randomSource={seededRandom(13)} />);
    await screen.findByTestId("plan-card-PLAN-MAX");
    await user.clear(screen.getByTestId("input-msisdn"));
    await user.type(screen.getByTestId("input-msisdn"), "+14155550123");
    await user.click(screen.getByTestId("submit-provision-btn"));

    expect(await screen.findByTestId("telecom-error-banner")).toHaveTextContent("+14155550123 is already provisioned");
    expect(callsTo(fetchMock, "POST", "/telecom/subscribers")).toHaveLength(1);
    expect(screen.getByTestId("input-msisdn")).toHaveValue("+14155550123");
  });

  it("sends what the user typed, not the generated default", async () => {
    const fetchMock = stubTelecom();
    const user = userEvent.setup();

    render(<TelecomView randomSource={seededRandom(9)} />);
    await screen.findByTestId("plan-card-PLAN-MAX");
    for (const [testId, typed] of [
      ["input-msisdn", "+14155550123"],
      ["input-iccid", "89014103211118510720"],
      ["input-imsi", "310410123456789"],
    ] as const) {
      await user.clear(screen.getByTestId(testId));
      await user.type(screen.getByTestId(testId), typed);
    }
    await user.click(screen.getByTestId("submit-provision-btn"));
    await screen.findByTestId("active-subscriber-card");

    const [[, init]] = callsTo(fetchMock, "POST", "/telecom/subscribers") as [[string, RequestInit]];
    expect(requestJsonBody(init)).toMatchObject({
      subscriber_id: "SUB-14155550123",
      msisdn: "+14155550123",
      sim: { iccid: "89014103211118510720", imsi: "310410123456789" },
    });
  });
});
