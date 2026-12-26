import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ComponentType } from "react";
import { beforeEach, describe, expect, it } from "vitest";
import { fetchHealth } from "../api";
import { ManageBookingView } from "../airline/ManageBookingView";
import { useManageBooking } from "../airline/useManageBooking";
import { jsonResponse, requestUrl, stubFetch } from "../test/fetchMock";
import { EcommerceView } from "./EcommerceView";
import { FinTechView } from "./FinTechView";
import { HealthcareView } from "./HealthcareView";
import { TelecomView } from "./TelecomView";

const READ_ONLY_TITLE = "Disabled in the read-only public demo";

type DomainView = ComponentType<{ readOnlyDemo?: boolean }>;

// Each case names one form that saves data (blocked by the backend in the public
// demo) and, where it needs no prior data, one form that only computes (still
// allowed by the backend), so we prove reads/computations keep working.
const CASES: Array<{ name: string; View: DomainView; writeBtn: string; computeBtn?: string }> = [
  { name: "FinTech", View: FinTechView, writeBtn: "submit-new-account-btn", computeBtn: "submit-kyc-btn" },
  { name: "Healthcare", View: HealthcareView, writeBtn: "submit-patient-btn", computeBtn: "submit-dosage-btn" },
  { name: "E-commerce", View: EcommerceView, writeBtn: "submit-refund-btn" },
  { name: "Telecom", View: TelecomView, writeBtn: "submit-provision-btn" },
];

beforeEach(() => {
  // Lists load empty; any write returns an empty object. No real backend.
  stubFetch((_url, init) => jsonResponse(init?.method && init.method !== "GET" ? {} : []));
});

describe.each(CASES)("$name view read-only demo mode", ({ View, writeBtn, computeBtn }) => {
  it("disables the save form's submit button when read-only is on", async () => {
    render(<View readOnlyDemo />);

    const button = await screen.findByTestId(writeBtn);
    await waitFor(() => expect(button).toBeDisabled());
    expect(button).toHaveAttribute("title", READ_ONLY_TITLE);

    if (computeBtn) {
      // Computation-only forms are allowed by the backend and must stay usable.
      await waitFor(() => expect(screen.getByTestId(computeBtn)).toBeEnabled());
    }
  });

  it("keeps the save form's submit button enabled when read-only is off", async () => {
    render(<View />);

    const button = await screen.findByTestId(writeBtn);
    await waitFor(() => expect(button).toBeEnabled());
    expect(button).not.toHaveAttribute("title");
  });
});

/** The booking tracker with its own state hook, as the app shell renders it. */
function BookingTracker({ readOnlyDemo }: { readOnlyDemo?: boolean }) {
  return <ManageBookingView manage={useManageBooking()} readOnlyDemo={readOnlyDemo} />;
}

// Records the read-only public demo hides (production_safety.py answers 404),
// and the public list each view still loads there.
const HIDDEN_READS =
  /\/(?:healthcare\/(?:patients|observations|appointments)|fintech\/(?:accounts|transactions)|ecommerce\/orders|telecom\/subscribers|bookings\/)/;

type FirstView = { name: string; View: DomainView; notice?: string; publicRead?: string; hiddenRead?: string };
const FIRST_VIEWS: FirstView[] = [
  { name: "Healthcare", View: HealthcareView, notice: "healthcare-records-hidden", publicRead: "/healthcare/practitioners", hiddenRead: "/healthcare/patients" },
  { name: "FinTech", View: FinTechView, notice: "fintech-accounts-hidden", hiddenRead: "/fintech/accounts" },
  { name: "E-commerce", View: EcommerceView, notice: "ecommerce-orders-hidden", publicRead: "/ecommerce/products", hiddenRead: "/ecommerce/orders" },
  { name: "Telecom", View: TelecomView, publicRead: "/telecom/plans" },
  { name: "Booking tracker", View: BookingTracker, notice: "lookup-hidden" },
];

/** A backend in the given mode: /health reports it, and hidden records answer 404 in the public demo. */
function stubBackend(publicDemo: boolean | "down") {
  return stubFetch((url) => {
    if (url.endsWith("/health")) {
      return publicDemo === "down"
        ? jsonResponse({ detail: "down" }, 503)
        : jsonResponse({ status: "healthy", public_demo_read_only: publicDemo });
    }
    if (url.endsWith("/auth/demo-session")) return jsonResponse({ access_token: "demo-token", user: { id: 1 } });
    if (publicDemo === "down") return jsonResponse({ detail: "Service unavailable" }, 503);
    if (publicDemo && HIDDEN_READS.test(url)) return jsonResponse({ detail: "Not found" }, 404);
    return jsonResponse([]);
  });
}

const requested = (fetchMock: ReturnType<typeof stubFetch>) => fetchMock.mock.calls.map(([url]) => requestUrl(url));

describe.each(FIRST_VIEWS)("$name first view", ({ View, notice, publicRead, hiddenRead }) => {
  it("public demo: asks for no hidden record and shows a calm notice, not an error", async () => {
    const fetchMock = stubBackend(true);
    render(<View readOnlyDemo />);

    if (notice) {
      const box = await screen.findByTestId(notice);
      expect(box).toHaveTextContent("Hidden in the public demo");
      expect(box).toHaveAttribute("role", "status");
    }
    if (publicRead) await waitFor(() => expect(requested(fetchMock).some((url) => url.includes(publicRead))).toBe(true));
    await waitFor(() => expect(document.querySelector("[aria-busy='true']")).toBeNull());
    expect(requested(fetchMock).filter((url) => HIDDEN_READS.test(url))).toEqual([]);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("normal mode: loads the records and shows no public-demo text", async () => {
    const fetchMock = stubBackend(false);
    render(<View />);

    if (hiddenRead) await waitFor(() => expect(requested(fetchMock).some((url) => url.includes(hiddenRead))).toBe(true));
    if (publicRead) await waitFor(() => expect(requested(fetchMock).some((url) => url.includes(publicRead))).toBe(true));
    await waitFor(() => expect(document.querySelector("[aria-busy='true']")).toBeNull());
    expect(screen.queryByText(/public demo/i)).not.toBeInTheDocument();
    // The view itself never needs the extra /health call in normal mode.
    expect(requested(fetchMock).filter((url) => url.endsWith("/health"))).toEqual([]);
  });
});

it.each(FIRST_VIEWS.filter((view) => view.hiddenRead))(
  "$name: when /health fails, an outage shows as an error with Retry, never as hidden",
  async ({ View, notice }) => {
    stubBackend("down");
    render(<View readOnlyDemo />);

    expect((await screen.findAllByRole("alert")).length).toBeGreaterThan(0);
    expect(screen.getAllByRole("button", { name: "Retry" }).length).toBeGreaterThan(0);
    expect(screen.queryByTestId(notice ?? "")).not.toBeInTheDocument();
  },
);

describe.each<{ name: string; View: DomainView; switches: string[] }>([
  { name: "Healthcare", View: HealthcareView, switches: ["hc-patient-defect", "hc-appt-defect", "hc-dosage-defect"] },
  { name: "FinTech", View: FinTechView, switches: ["ft-transfer-defect", "ft-fraud-defect"] },
  { name: "E-commerce", View: EcommerceView, switches: ["ec-checkout-defect", "ec-lifecycle-defect", "ec-refund-defect"] },
  { name: "Telecom", View: TelecomView, switches: ["tc-lifecycle-defect", "tc-cpni-defect", "tc-swap-defect", "tc-cdr-defect"] },
])("$name defect switches", ({ View, switches }) => {
  it("public demo: every switch is off and says why", async () => {
    stubBackend(true);
    const { container } = render(<View readOnlyDemo />);

    await screen.findByTestId(`${switches[0]}-off`);
    expect(container.querySelectorAll("select[id$='-defect']")).toHaveLength(switches.length);
    for (const id of switches) {
      const select = container.querySelector(`#${id}`);
      expect(select).toBeDisabled();
      expect(select).toHaveAttribute("title", READ_ONLY_TITLE);
      expect(select).toHaveAccessibleDescription(/server ignores defect switches/);
    }
  });

  it("normal mode: every switch works and has no note", async () => {
    stubBackend(false);
    const { container } = render(<View />);

    await waitFor(() => expect(document.querySelector("[aria-busy='true']")).toBeNull());
    for (const id of switches) {
      expect(container.querySelector(`#${id}`)).toBeEnabled();
      expect(screen.queryByTestId(`${id}-off`)).not.toBeInTheDocument();
    }
  });
});

it("booking tracker: the lookup is off in the public demo and works in normal mode", async () => {
  stubBackend(true);
  const { unmount } = render(<BookingTracker readOnlyDemo />);
  await screen.findByTestId("lookup-hidden");
  expect(screen.getByTestId("lookup-btn")).toBeDisabled();
  expect(screen.getByTestId("lookup-input")).toBeDisabled();
  unmount();

  stubBackend(false);
  render(<BookingTracker />);
  expect(screen.getByTestId("lookup-btn")).toBeEnabled();
  expect(screen.getByTestId("lookup-input")).toBeEnabled();
});

it.each(CASES)("$name view makes no compliance claim", ({ View }) => {
  stubBackend(false);
  const { container } = render(<View />);
  expect(container.textContent).not.toMatch(/COMPLIANT|Safe Harbor/i);
});

// Public lists and calculations as the public demo answers them (synthetic data).
const PRODUCT = { category: "AUDIO", price: 79.99, stock_quantity: 5, is_active: true };
const PLAN = {
  plan_type: "consumer", monthly_fee: 45, voice_minutes_included: 100, sms_included: 100, data_gb_included: 10,
  fup_threshold_gb: 10, overage_voice_per_min: 0.05, overage_data_per_mb: 0.01, roaming_enabled: true, throttle_speed_kbps: 128,
};
const PUBLIC_ANSWERS: Record<string, unknown> = {
  "/healthcare/practitioners": [{ id: "DR-1", name: "Dr. Chen", specialty: "Cardiology" }],
  "/healthcare/dosage/calculate": { single_dose_mg: 314, total_daily_dose_mg: 942, warnings: [] },
  "/fintech/kyc/verify": { status: "APPROVED", assigned_tier: "TIER_2", daily_transfer_limit: 10000, pep_sanctions_cleared: true },
  "/fintech/fraud/evaluate": { risk_score: 85, action: "BLOCK", detected_anomalies: ["High velocity"] },
  "/ecommerce/products": [{ ...PRODUCT, sku: "SKU-1", name: "Headphones" }, { ...PRODUCT, sku: "SKU-2", name: "Speaker" }],
  "/ecommerce/cart/validate": { totals: { subtotal: 79.99, discount_amount: 0, shipping_cost: 4.99, tax_amount: 6.4, total_amount: 91.38 } },
  "/telecom/plans": [{ ...PLAN, plan_id: "PLAN-A", name: "Plan A" }, { ...PLAN, plan_id: "PLAN-B", name: "Plan B" }],
};

type BackendMode = "public demo" | "writable" | "down";

/** A backend whose mode a test can change while the view is open, to end an outage. */
function stubSwitchableBackend(initial: BackendMode) {
  const state = { mode: initial };
  const fetchMock = stubFetch((url) => {
    const path = new URL(url, "http://localhost").pathname;
    if (state.mode === "down") return jsonResponse({ detail: "Service unavailable" }, 503);
    if (path.endsWith("/health")) return jsonResponse({ status: "healthy", public_demo_read_only: state.mode === "public demo" });
    if (path.endsWith("/auth/demo-session")) return jsonResponse({ access_token: "demo-token", user: { id: 1 } });
    if (state.mode === "public demo" && HIDDEN_READS.test(url)) return jsonResponse({ detail: "Not found" }, 404);
    const answer = Object.entries(PUBLIC_ANSWERS).find(([suffix]) => path.endsWith(suffix));
    return jsonResponse(answer ? answer[1] : []);
  });
  return {
    answerAs: (mode: BackendMode) => {
      state.mode = mode;
    },
    hiddenRequests: () => requested(fetchMock).filter((url) => HIDDEN_READS.test(url)),
    healthRequests: () => requested(fetchMock).filter((url) => url.endsWith("/health")).length,
    count: () => fetchMock.mock.calls.length,
  };
}

const settled = () => waitFor(() => expect(document.querySelector("[aria-busy='true']")).toBeNull());

/** Buttons that empty the cart come last, so the cart check is pressed while the cart has items. */
const emptiesCart = (button: HTMLElement) => /^(?:qty-minus|remove-item)-/.test(button.dataset.testid ?? "");

const isEnabled = (control: HTMLElement) => !control.matches(":disabled");

// `pressed` names the buttons a visitor can use there, so the sweep cannot pass by pressing nothing.
const SWEEP: Array<{ name: string; View: DomainView; pressed: string[] }> = [
  { name: "Healthcare", View: HealthcareView, pressed: ["healthcare-reset-btn", "submit-dosage-btn"] },
  { name: "FinTech", View: FinTechView, pressed: ["submit-kyc-btn", "submit-fraud-btn"] },
  {
    name: "E-commerce",
    View: EcommerceView,
    pressed: [
      "ecommerce-refresh-btn", "validate-cart-btn",
      ...["SKU-1", "SKU-2"].flatMap((sku) => [`add-to-cart-${sku}`, `qty-plus-${sku}`, `qty-minus-${sku}`, `remove-item-${sku}`]),
    ],
  },
  { name: "Telecom", View: TelecomView, pressed: ["telecom-refresh-btn", "plan-card-PLAN-A", "plan-card-PLAN-B"] },
  { name: "Booking tracker", View: BookingTracker, pressed: [] },
];

describe.each(SWEEP)("$name public demo: every usable control", ({ View, pressed }) => {
  it("shows no error and asks for no hidden record", async () => {
    const user = userEvent.setup();
    const backend = stubSwitchableBackend("public demo");
    const { container } = render(<View readOnlyDemo />);
    expect((await screen.findAllByText(/(?:Hidden|Off) in the public demo/)).length).toBeGreaterThan(0);
    await settled();

    const check = async (control: string) => {
      await settled();
      expect(screen.queryAllByRole("alert").map((alert) => alert.textContent), `after ${control}`).toEqual([]);
      expect(backend.hiddenRequests(), `after ${control}`).toEqual([]);
    };

    const done: string[] = [];
    for (;;) {
      const usable = screen
        .queryAllByRole("button")
        .filter((button) => isEnabled(button) && !done.includes(button.dataset.testid ?? button.textContent));
      const next = usable.find((button) => !emptiesCart(button)) ?? usable[0];
      if (!next) break;
      const name = next.dataset.testid ?? next.textContent;
      done.push(name);
      await user.click(next);
      // A running action disables its own button (and others); wait until it has answered.
      await waitFor(() => expect(next).toBeEnabled());
      await check(name);
    }
    expect(done.toSorted()).toEqual(pressed.toSorted());

    for (const select of Array.from(container.querySelectorAll("select")).filter(isEnabled)) {
      for (const { value } of Array.from(select.options)) {
        fireEvent.change(select, { target: { value } });
        await check(`${select.id} = ${value}`);
      }
    }
    for (const box of Array.from(container.querySelectorAll<HTMLInputElement>("input[type='checkbox']")).filter(isEnabled)) {
      await user.click(box);
      await check(box.dataset.testid ?? box.id);
    }
  });
});

it("E-commerce refresh: products only in the public demo, products and orders in normal mode", async () => {
  const user = userEvent.setup();
  stubSwitchableBackend("public demo");
  const { unmount } = render(<EcommerceView readOnlyDemo />);
  await screen.findByTestId("ecommerce-orders-hidden");
  expect(screen.getByTestId("ecommerce-refresh-btn")).toHaveTextContent(/Refresh Catalog$/);
  unmount();

  const backend = stubSwitchableBackend("writable");
  render(<EcommerceView />);
  await settled();
  expect(screen.getByTestId("ecommerce-refresh-btn")).toHaveTextContent(/Refresh Catalog & Orders$/);
  const before = backend.hiddenRequests().length;
  await user.click(screen.getByTestId("ecommerce-refresh-btn"));
  await waitFor(() => expect(backend.hiddenRequests().length).toBe(before + 1));
});

describe.each(FIRST_VIEWS.filter((view) => view.notice))("$name after a failed health check", ({ View, notice = "", hiddenRead }) => {
  const openDuringOutage = async () => {
    const backend = stubSwitchableBackend("down");
    render(<View readOnlyDemo />);
    const alerts = await screen.findAllByRole("alert");
    await settled();
    // Also true when the backend did answer, with an error.
    expect(alerts.map((alert) => alert.textContent).join()).toContain("The backend health check failed");
    expect(screen.queryByTestId(notice)).not.toBeInTheDocument();
    // Not knowing whether the records are hidden, the view does not ask for them.
    expect(backend.hiddenRequests()).toEqual([]);
    return backend;
  };
  const pressRetry = async () => {
    const [retry] = screen.getAllByRole("button", { name: "Retry" });
    if (!retry) throw new Error("No Retry button");
    await userEvent.click(retry);
  };

  it("Retry asks for the health check again and then shows the records as hidden", async () => {
    const backend = await openDuringOutage();
    backend.answerAs("public demo");
    await pressRetry();

    expect(await screen.findByTestId(notice)).toHaveTextContent("Hidden in the public demo");
    await waitFor(() => expect(screen.queryByRole("alert")).not.toBeInTheDocument());
    expect(backend.hiddenRequests()).toEqual([]);
  });

  it("recovers by itself when the app shell's own health check works again", async () => {
    const backend = await openDuringOutage();
    backend.answerAs("public demo");
    await act(async () => {
      await fetchHealth();
    });

    expect(await screen.findByTestId(notice)).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole("alert")).not.toBeInTheDocument());
    expect(backend.hiddenRequests()).toEqual([]);
  });

  it("loads the records when the backend turns out to be a normal one", async () => {
    const backend = await openDuringOutage();
    backend.answerAs("writable");
    await pressRetry();

    if (hiddenRead) await waitFor(() => expect(backend.hiddenRequests().some((url) => url.includes(hiddenRead))).toBe(true));
    await waitFor(() => expect(screen.queryByRole("alert")).not.toBeInTheDocument());
    expect(screen.queryByTestId(notice)).not.toBeInTheDocument();
  });

  it("while the outage lasts, asks once per Retry and never by itself", async () => {
    const backend = await openDuringOutage();
    expect(backend.healthRequests()).toBe(1);
    await pressRetry();
    await waitFor(() => expect(backend.healthRequests()).toBe(2));
    await screen.findAllByRole("alert");
    await settled();

    const total = backend.count();
    await act(async () => {
      await Promise.resolve();
    });
    expect(backend.healthRequests()).toBe(2);
    expect(backend.count()).toBe(total);
    expect(backend.hiddenRequests()).toEqual([]);
  });
});

it("Telecom: the plan list comes back by itself after an outage", async () => {
  const backend = stubSwitchableBackend("down");
  render(<TelecomView readOnlyDemo />);
  await screen.findByTestId("plans-load-error");
  backend.answerAs("public demo");
  await act(async () => {
    await fetchHealth();
  });

  expect(await screen.findByTestId("plan-card-PLAN-A")).toBeInTheDocument();
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});

it("booking tracker: no lookup until the health check has answered", async () => {
  stubFetch(() => new Promise<Response>(() => {}));
  render(<BookingTracker readOnlyDemo />);
  expect(screen.getByTestId("lookup-btn")).toBeDisabled();
  expect(screen.getByTestId("lookup-input")).toBeDisabled();
  expect(await screen.findByTestId("lookup-btn")).toHaveAttribute("title", "Checking whether booking records are available");
});
