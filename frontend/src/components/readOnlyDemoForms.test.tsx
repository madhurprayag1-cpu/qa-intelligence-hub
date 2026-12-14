import { render, screen, waitFor } from "@testing-library/react";
import type { ComponentType } from "react";
import { beforeEach, describe, expect, it } from "vitest";
import { jsonResponse, stubFetch } from "../test/fetchMock";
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
