import { render, renderHook, screen, waitFor } from "@testing-library/react";
import type { ComponentType, ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";
import ManageBookingView from "../airline/ManageBookingView";
import type { ManageBookingState } from "../airline/useManageBooking";
import { jsonResponse, stubFetch } from "../test/fetchMock";
import { recordNativeSyntheticEqual } from "../test/syntheticComparison";
import { EcommerceView } from "./EcommerceView";
import { FinTechView } from "./FinTechView";
import { HealthcareView } from "./HealthcareView";
import {
  READ_ONLY_DEMO_TITLE,
  ReadOnlyDemoContext,
  useReadOnlyDemo,
  writeActionProps,
} from "./ReadOnlyDemoContext";
import { TelecomView } from "./TelecomView";

function wrapper(readOnly: boolean) {
  return function ReadOnlyWrapper({ children }: { children: ReactNode }) {
    return <ReadOnlyDemoContext.Provider value={readOnly}>{children}</ReadOnlyDemoContext.Provider>;
  };
}

describe("useReadOnlyDemo", () => {
  it("is off without a provider", (ctx) => {
    recordNativeSyntheticEqual(ctx, renderHook(() => useReadOnlyDemo()).result.current, false);
  });

  it("reads the flag from the provider", (ctx) => {
    recordNativeSyntheticEqual(ctx, renderHook(() => useReadOnlyDemo(), { wrapper: wrapper(true) }).result.current, true);
  });

  it("lets an explicit prop override the provider", (ctx) => {
    recordNativeSyntheticEqual(ctx, renderHook(() => useReadOnlyDemo(false), { wrapper: wrapper(true) }).result.current, false);
    recordNativeSyntheticEqual(ctx, renderHook(() => useReadOnlyDemo(true), { wrapper: wrapper(false) }).result.current, true);
  });
});

describe("writeActionProps", () => {
  it("disables a write action with the shared explanation in the read-only demo", () => {
    expect(writeActionProps(true)).toEqual({ disabled: true, title: READ_ONLY_DEMO_TITLE });
    expect(writeActionProps(true, true)).toEqual({ disabled: true, title: READ_ONLY_DEMO_TITLE });
  });

  it("only follows the busy flag outside the demo", () => {
    expect(writeActionProps(false)).toEqual({ disabled: false, title: undefined });
    expect(writeActionProps(false, true)).toEqual({ disabled: true, title: undefined });
  });
});

// Views rendered without a readOnlyDemo prop, so the flag can only come from the context.
const VIEWS: Array<{ name: string; View: ComponentType; writeButtons: string[] }> = [
  {
    name: "Healthcare",
    View: HealthcareView,
    writeButtons: ["submit-patient-btn"],
  },
  { name: "FinTech", View: FinTechView, writeButtons: ["submit-new-account-btn"] },
  { name: "E-commerce", View: EcommerceView, writeButtons: ["submit-refund-btn"] },
  { name: "Telecom", View: TelecomView, writeButtons: ["submit-provision-btn"] },
];

describe.each(VIEWS)("$name view reads the read-only flag from the context", ({ View, writeButtons }) => {
  beforeEach(() => {
    stubFetch((_url, init) => jsonResponse(init?.method && init.method !== "GET" ? {} : []));
  });

  it("disables its write actions inside a read-only provider", async () => {
    render(
      <ReadOnlyDemoContext.Provider value>
        <View />
      </ReadOnlyDemoContext.Provider>,
    );
    for (const testId of writeButtons) {
      const button = await screen.findByTestId(testId);
      await waitFor(() => expect(button).toBeDisabled());
      expect(button).toHaveAttribute("title", READ_ONLY_DEMO_TITLE);
    }
  });

  it("keeps them enabled inside a provider that is off", async () => {
    render(
      <ReadOnlyDemoContext.Provider value={false}>
        <View />
      </ReadOnlyDemoContext.Provider>,
    );
    for (const testId of writeButtons) {
      const button = await screen.findByTestId(testId);
      await waitFor(() => expect(button).toBeEnabled());
      expect(button).not.toHaveAttribute("title");
    }
  });
});

describe("ManageBookingView reads the read-only flag from the context", () => {
  function manageState(): ManageBookingState {
    return {
      lookupQuery: "QA1234",
      setLookupQuery: vi.fn(),
      lookupBooking: {
        reference: "QA1234",
        status: "CONFIRMED",
        flight_id: 1,
        passenger_name: "Test Passenger",
        passenger_email: "passenger@example.com",
        seats: 1,
        base_fare: 100,
        ancillary_amount: 0,
        total_amount: 100,
        ancillaries: null,
      },
      lookupPayment: null,
      loading: false,
      error: null,
      successMsg: null,
      handleLookup: vi.fn(),
      handleCancelBooking: vi.fn(),
    } as unknown as ManageBookingState;
  }

  it("disables Cancel Booking in the read-only demo", () => {
    render(
      <ReadOnlyDemoContext.Provider value>
        <ManageBookingView manage={manageState()} />
      </ReadOnlyDemoContext.Provider>,
    );
    const cancel = screen.getByTestId("cancel-booking-btn");
    expect(cancel).toBeDisabled();
    expect(cancel).toHaveAttribute("title", READ_ONLY_DEMO_TITLE);
  });

  it("keeps Cancel Booking enabled outside the demo", () => {
    render(<ManageBookingView manage={manageState()} />);
    const cancel = screen.getByTestId("cancel-booking-btn");
    expect(cancel).toBeEnabled();
    expect(cancel).not.toHaveAttribute("title");
  });
});

describe("App provides the read-only flag from the health check", () => {
  function stubHealth(publicDemoReadOnly: boolean) {
    stubFetch((url) =>
      url.endsWith("/health")
        ? jsonResponse({
            status: "healthy",
            service: "qa-intelligence-hub",
            version: "1.0.0",
            public_demo_read_only: publicDemoReadOnly,
          })
        : jsonResponse({ detail: "unavailable in unit tests" }, 503),
    );
  }

  beforeEach(() => {
    window.history.replaceState(null, "", "/?domain=healthcare");
  });

  it("turns a domain view's saving step into a browser-only demo in the public demo, with defect switches off", async () => {
    stubHealth(true);
    render(<App />);
    await screen.findByTestId("readonly-demo-banner");
    const button = await screen.findByTestId("submit-patient-btn");
    await waitFor(() => expect(button).toBeEnabled());
    expect(await screen.findByTestId("domain-demo-note")).toBeInTheDocument();
    expect(screen.getByTestId("select-patient-defect")).toBeDisabled();
    expect(screen.getByTestId("select-patient-defect")).toHaveAttribute("title", READ_ONLY_DEMO_TITLE);
  });

  it("disables E-commerce's write action from the context alone (no prop from the shell)", async () => {
    window.history.replaceState(null, "", "/?domain=ecommerce");
    stubHealth(true);
    render(<App />);
    await screen.findByTestId("readonly-demo-banner");
    const button = await screen.findByTestId("submit-status-update-btn");
    await waitFor(() => expect(button).toBeDisabled());
    expect(button).toHaveAttribute("title", READ_ONLY_DEMO_TITLE);
  });

  it("leaves it enabled when the backend is not the public demo", async () => {
    stubHealth(false);
    render(<App />);
    expect(await screen.findByText("Backend: HEALTHY")).toBeInTheDocument();
    const button = await screen.findByTestId("submit-patient-btn");
    await waitFor(() => expect(button).toBeEnabled());
    expect(screen.queryByTestId("readonly-demo-banner")).not.toBeInTheDocument();
  });
});
