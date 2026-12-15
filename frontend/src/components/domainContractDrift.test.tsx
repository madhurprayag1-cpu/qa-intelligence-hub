// The e-commerce, telecom and FinTech views send and read exactly what the
// backend contract (frontend/src/generated/api-types.ts) defines, and FinTech
// takes the read-only demo flag from ReadOnlyDemoContext like the other views.
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { jsonResponse, requestJsonBody, requestUrl, stubFetch } from "../test/fetchMock";
import { EcommerceView } from "./EcommerceView";
import { FinTechView } from "./FinTechView";
import { ReadOnlyDemoContext } from "./ReadOnlyDemoContext";
import { TelecomView } from "./TelecomView";

const SESSION = { access_token: "demo-token", user: { id: 1, email: "demo@example.org", name: "Demo", role: "tester" } };

function lastBodyTo(fetchMock: ReturnType<typeof stubFetch>, path: string): unknown {
  const call = fetchMock.mock.calls.filter(([url]) => requestUrl(url).endsWith(path)).at(-1);
  if (!call) throw new Error(`No request to ${path}`);
  return requestJsonBody(call[1]);
}

describe("EcommerceView cart lines follow CartItem", () => {
  it("validates the cart without a `name` field and still shows the product name", async () => {
    const fetchMock = stubFetch((url, init) => {
      if (url.includes("/ecommerce/products")) {
        return jsonResponse([
          { sku: "SKU-MUG", name: "Ceramic Mug", category: "home", price: 12.5, stock_quantity: 4, is_active: true },
        ]);
      }
      if (url.endsWith("/ecommerce/cart/validate") && init?.method === "POST") {
        return jsonResponse({
          valid: true,
          items_count: 1,
          totals: { subtotal: 12.5, discount_amount: 0, shipping_cost: 0, tax_amount: 0, total_amount: 12.5 },
        });
      }
      return jsonResponse([]);
    });

    render(<EcommerceView />);

    const row = await screen.findByTestId("cart-row-SKU-MUG");
    expect(row).toHaveTextContent("Ceramic Mug");

    fireEvent.click(screen.getByTestId("validate-cart-btn"));
    await screen.findByTestId("ecommerce-success-banner");

    const body = lastBodyTo(fetchMock, "/ecommerce/cart/validate") as { items: Array<Record<string, unknown>> };
    expect(body.items).toEqual([{ sku: "SKU-MUG", product_name: "Ceramic Mug", quantity: 1, unit_price: 12.5 }]);
    expect(body.items[0]).not.toHaveProperty("name");
    // Success messages are announced politely, errors interrupt.
    expect(screen.getByTestId("ecommerce-success-banner")).toHaveAttribute("role", "status");
  });
});

describe("TelecomView CDRs follow the contract", () => {
  function stubTelecom(history: unknown[]) {
    return stubFetch((url, init) => {
      const method = init?.method ?? "GET";
      if (url.endsWith("/auth/demo-session")) return jsonResponse(SESSION);
      // Provisioning answers with the subscriber it was sent.
      if (url.endsWith("/telecom/subscribers") && method === "POST") {
        return jsonResponse(requestJsonBody(init), 201);
      }
      if (url.endsWith("/cdrs")) return jsonResponse(history);
      if (url.endsWith("/telecom/cdr/rate")) {
        return jsonResponse({ cdr_id: "CDR-X", msisdn: "x", rated_amount: 1.25, billed: true, status: "RATED", balance_remaining: 48.75 });
      }
      return jsonResponse([]);
    });
  }

  async function provisionLine() {
    fireEvent.click(await screen.findByTestId("submit-provision-btn"));
    await screen.findByTestId("cdr-rating-form");
  }

  it("rates a CDR with the backend's call type and zone enums and no created_at", async () => {
    const fetchMock = stubTelecom([]);
    render(<TelecomView />);
    await provisionLine();

    // Every zone choice is one the rating engine accepts (no "premium" zone).
    const zoneOptions = within(screen.getByTestId("select-cdr-zone"))
      .getAllByRole("option")
      .map((o) => (o as HTMLOptionElement).value);
    expect(zoneOptions).toEqual(["DOMESTIC", "INTERNATIONAL", "ROAMING_ZONE_1", "ROAMING_ZONE_2"]);

    fireEvent.change(screen.getByTestId("select-cdr-type"), { target: { value: "ROAMING_DATA" } });
    fireEvent.change(screen.getByTestId("select-cdr-zone"), { target: { value: "ROAMING_ZONE_1" } });
    fireEvent.click(screen.getByTestId("submit-cdr-btn"));
    await screen.findByTestId("telecom-success-banner");

    const { cdr } = lastBodyTo(fetchMock, "/telecom/cdr/rate") as { cdr: Record<string, unknown> };
    expect(cdr.call_type).toBe("roaming_data");
    expect(cdr.zone).toBe("roaming_zone_1");
    expect(cdr).not.toHaveProperty("created_at");
    expect(screen.getByTestId("telecom-success-banner")).toHaveAttribute("role", "status");
  });

  it("shows history rows as the API returns them (lower-case call type, no zone or billed)", async () => {
    stubTelecom([
      {
        cdr_id: "CDR-DATA",
        msisdn: "x",
        call_type: "data",
        destination: "internet",
        duration_seconds: 0,
        bytes_transferred: 52428800,
        rated_amount: 0.5,
        created_at: "2026-01-01T00:00:00",
      },
      {
        cdr_id: "CDR-VOICE",
        msisdn: "x",
        call_type: "voice",
        destination: "+1-555",
        duration_seconds: 120,
        bytes_transferred: 0,
        rated_amount: 0.1,
        created_at: "2026-01-01T00:00:00",
      },
    ]);
    render(<TelecomView />);
    await provisionLine();

    const table = await screen.findByTestId("cdr-history-table");
    const dataRow = within(table).getByText("CDR-DATA").closest("tr");
    const voiceRow = within(table).getByText("CDR-VOICE").closest("tr");
    // Data usage is shown in MB, voice in seconds.
    expect(dataRow).toHaveTextContent("50.0 MB");
    expect(voiceRow).toHaveTextContent("120s");
    expect(dataRow).toHaveTextContent("$0.50");
  });
});

describe("FinTechView read-only demo", () => {
  it("takes the read-only flag from ReadOnlyDemoContext without a prop", async () => {
    stubFetch(() => jsonResponse([]));
    render(
      <ReadOnlyDemoContext.Provider value={true}>
        <FinTechView />
      </ReadOnlyDemoContext.Provider>,
    );

    const button = await screen.findByTestId("submit-new-account-btn");
    await waitFor(() => expect(button).toBeDisabled());
    expect(button).toHaveAttribute("title", "Disabled in the read-only public demo");
  });

  it("keeps write actions enabled when the context says the demo is writable", async () => {
    stubFetch(() => jsonResponse([]));
    render(
      <ReadOnlyDemoContext.Provider value={false}>
        <FinTechView />
      </ReadOnlyDemoContext.Provider>,
    );

    const button = await screen.findByTestId("submit-new-account-btn");
    await waitFor(() => expect(button).toBeEnabled());
    expect(button).not.toHaveAttribute("title");
  });

  it("announces a success message politely (role=status)", async () => {
    stubFetch((url) =>
      url.endsWith("/fintech/kyc/verify")
        ? jsonResponse({
            customer_id: "C-1",
            status: "APPROVED",
            assigned_tier: "TIER_2_VERIFIED",
            daily_transfer_limit: 5000,
            pep_sanctions_cleared: true,
          })
        : jsonResponse([]),
    );
    render(<FinTechView />);

    fireEvent.click(await screen.findByTestId("submit-kyc-btn"));
    expect(await screen.findByTestId("fintech-success-banner")).toHaveAttribute("role", "status");
  });
});
