import { render, screen, waitFor } from "@testing-library/react";
import type { ComponentType } from "react";
import { beforeEach, describe, expect, it } from "vitest";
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

const FIRST_VIEWS: Array<{ name: string; View: DomainView; notice?: string; publicRead?: string; hiddenRead?: string }> = [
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
