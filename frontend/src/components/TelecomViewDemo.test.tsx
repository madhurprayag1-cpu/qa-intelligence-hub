import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it } from "vitest";
import { clearDemo } from "../demo/demoStore";
import { jsonResponse, stubFetch } from "../test/fetchMock";
import type { TelecomPlan } from "../types";
import { DemoWritesContext, ReadOnlyDemoContext } from "./ReadOnlyDemoContext";
import { TelecomView } from "./TelecomView";

const PLAN: TelecomPlan = { plan_id: "PLAN-PREPAID-STARTER", name: "Prepaid Starter 15GB", plan_type: "prepaid", monthly_fee: 25, voice_minutes_included: 500, sms_included: 500, data_gb_included: 15, fup_threshold_gb: 20, overage_voice_per_min: 0.1, overage_data_per_mb: 0.02, roaming_enabled: false, throttle_speed_kbps: 128 };

beforeEach(() => clearDemo("telecom"));

it("on the public site a visitor provisions a line, rates a record and swaps the SIM with no save request sent", async () => {
  const fetchMock = stubFetch((url) => (url.endsWith("/telecom/plans") ? jsonResponse([PLAN]) : jsonResponse({ detail: "no" }, 404)));
  const user = userEvent.setup();
  render(
    <ReadOnlyDemoContext.Provider value>
      <DemoWritesContext.Provider value>
        <TelecomView />
      </DemoWritesContext.Provider>
    </ReadOnlyDemoContext.Provider>,
  );
  expect(await screen.findByTestId("domain-demo-note")).toHaveTextContent("Demo mode");
  await screen.findByTestId("plan-card-PLAN-PREPAID-STARTER");

  const provision = screen.getByTestId("submit-provision-btn");
  expect(provision).toBeEnabled();
  await user.click(provision);
  expect(await screen.findByTestId("active-subscriber-card")).toBeInTheDocument();
  expect(screen.getByTestId("subscriber-balance")).toHaveTextContent("$50.00");

  await user.click(screen.getByTestId("submit-cdr-btn"));
  expect(await screen.findByTestId("cdr-rated-amount")).toBeInTheDocument();

  await user.click(screen.getByTestId("submit-swap-btn"));
  await waitFor(() => expect(screen.getByTestId("sim-swap-status")).toHaveTextContent("SWAP_COMPLETED"));

  const writes = fetchMock.mock.calls.filter(([, init]) => init?.method && init.method !== "GET");
  expect(writes).toEqual([]);
});

it("without the demo context the read-only public site keeps Provision off", async () => {
  stubFetch((url) => (url.endsWith("/telecom/plans") ? jsonResponse([PLAN]) : jsonResponse({}, 404)));
  render(
    <ReadOnlyDemoContext.Provider value>
      <TelecomView />
    </ReadOnlyDemoContext.Provider>,
  );
  await screen.findByTestId("plan-card-PLAN-PREPAID-STARTER");
  expect(screen.getByTestId("submit-provision-btn")).toBeDisabled();
});
