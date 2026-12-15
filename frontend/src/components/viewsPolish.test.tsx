import { render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";
import { jsonResponse, stubFetch } from "../test/fetchMock";
import { EcommerceView } from "./EcommerceView";
import { FinTechView } from "./FinTechView";
import { TelecomView } from "./TelecomView";

// Roadmap P3-3 polish: theme colours, plain-language help, readable defect labels.
// P3-2: the modal scrim now uses --overlay-scrim too, so no view keeps a hard-coded colour.

const VIEW_SOURCES = import.meta.glob<string>(["./*View.tsx", "../airline/*View.tsx", "../qa/*View.tsx", "../App.tsx"], {
  query: "?raw",
  import: "default",
  eager: true,
});

// Names of the telecom defects, as domains/telecom/defects.py (TELECOM_DEFECT_REGISTRY) describes them.
const TELECOM_DEFECT_NAMES: Record<string, string> = {
  "DEF-TC-001": "SIM Swap Race Condition",
  "DEF-TC-002": "Fractional MB Overage Miscalculation",
  "DEF-TC-003": "Unauthorized Roaming Usage Leak",
  "DEF-TC-004": "Double Billing Duplicate CDR Race",
  "DEF-TC-005": "Illegal State Transition",
  "DEF-TC-006": "CDR PII Unmasked Log",
};

beforeEach(() => {
  stubFetch((_url, init) => jsonResponse(init?.method && init.method !== "GET" ? {} : []));
});

describe("domain views use theme colours", () => {
  it("finds the view sources", () => {
    expect(Object.keys(VIEW_SOURCES).length).toBeGreaterThanOrEqual(6);
  });

  it("includes the QA platform view", () => {
    expect(Object.keys(VIEW_SOURCES).some((file) => file.endsWith("QaPlatformView.tsx"))).toBe(true);
  });

  it.each(Object.entries(VIEW_SOURCES))("%s has no hard-coded colours", (_file, source) => {
    expect(source).not.toMatch(/#[0-9a-fA-F]{3,8}\b/);
    expect(source).not.toMatch(/rgba?\(/);
  });
});

describe("FinTech jargon help", () => {
  it("explains the banking terms in plain language", async () => {
    render(<FinTechView />);
    const glossary = await screen.findByTestId("fintech-glossary");
    expect(glossary.tagName).toBe("DETAILS");
    for (const term of ["KYC", "AML", "OFAC sanctions", "SWIFT", "IBAN"]) {
      expect(glossary).toHaveTextContent(term);
    }
    expect(glossary).toHaveTextContent("Know Your Customer");
  });
});

describe("Telecom defect labels", () => {
  it("names every DEF-TC id with its catalog name", async () => {
    render(<TelecomView />);
    await screen.findByTestId("select-swap-defect");
    const options = Array.from(document.querySelectorAll<HTMLOptionElement>("option")).filter((o) =>
      /DEF-TC-\d{3}/.test(o.textContent ?? ""),
    );
    expect(options.length).toBeGreaterThan(0);
    for (const option of options) {
      const id = (option.textContent ?? "").match(/DEF-TC-\d{3}/)![0];
      expect(option.textContent).toContain(`${id}: ${TELECOM_DEFECT_NAMES[id]}`);
    }
  });
});

describe("E-commerce returns form", () => {
  it("starts with an empty order ID and shows the example as a placeholder", async () => {
    render(<EcommerceView />);
    const input = await screen.findByTestId("input-rma-order-id");
    await waitFor(() => expect(input).toHaveValue(""));
    expect(input).toHaveAttribute("placeholder", "e.g. ORD-EC-1001");
  });

  it("defaults the returned SKU to a product of the seeded catalog", async () => {
    // domains/ecommerce/factories.py ProductFactory.SAMPLE_CATALOG[0]; the backend answers 422 for an unknown SKU.
    render(<EcommerceView />);
    expect(await screen.findByTestId("input-rma-sku")).toHaveValue("SKU-ECOM-1001");
  });
});
