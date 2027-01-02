import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it } from "vitest";
import { clearDemo } from "../demo/demoStore";
import { jsonResponse, stubFetch } from "../test/fetchMock";
import { DemoWritesContext, ReadOnlyDemoContext } from "./ReadOnlyDemoContext";
import { EcommerceView } from "./EcommerceView";

const PRODUCT = { sku: "SKU-ECOM-1003", name: "Organic Cotton Casual T-Shirt", category: "APPAREL", price: 24.99, stock_quantity: 120, weight_kg: 0.2, is_active: true };
const TOTALS = { subtotal: 24.99, discount_amount: 0, shipping_cost: 4.99, tax_amount: 2.4, total_amount: 32.38 };

beforeEach(() => clearDemo("ecommerce"));

it("on the public site a visitor checks out and sees the order, with no save request sent", async () => {
  const fetchMock = stubFetch((url) => {
    if (url.includes("/ecommerce/products")) return jsonResponse([PRODUCT]);
    if (url.endsWith("/ecommerce/cart/validate")) return jsonResponse({ valid: true, items_count: 1, totals: TOTALS, applied_promo: null, stale_cache_drift: false });
    return jsonResponse({ detail: "no" }, 404);
  });
  const user = userEvent.setup();
  render(
    <ReadOnlyDemoContext.Provider value>
      <DemoWritesContext.Provider value>
        <EcommerceView />
      </DemoWritesContext.Provider>
    </ReadOnlyDemoContext.Provider>,
  );
  expect(await screen.findByTestId("domain-demo-note")).toHaveTextContent("Demo mode");
  expect(screen.queryByTestId("ecommerce-orders-hidden")).not.toBeInTheDocument();

  const checkout = screen.getByTestId("submit-checkout-btn");
  await waitFor(() => expect(checkout).toBeEnabled());
  await user.click(checkout);
  expect(await screen.findByText(/AUTHORIZED! Authoritative total: \$32\.38/)).toBeInTheDocument();

  // The only POST is the server's stateless cart check; nothing that saves is sent.
  const writes = fetchMock.mock.calls.filter(([, init]) => init?.method && init.method !== "GET");
  expect(writes.map(([url]) => (typeof url === "string" ? url : ""))).toEqual([expect.stringContaining("/ecommerce/cart/validate")]);
  expect(screen.getByTestId("select-checkout-defect")).toBeDisabled();
  expect(screen.getByTestId("submit-status-update-btn")).toBeDisabled();
  expect(screen.getByTestId("submit-refund-btn")).toBeDisabled();
});

it("when /health confirms the public demo after the catalog loaded, the catalog is reloaded with this tab's stock taken off", async () => {
  sessionStorage.setItem("qahub.demo.ecommerce", JSON.stringify({ orders: [], sold: { [PRODUCT.sku]: 120 } }));
  stubFetch((url) => (url.includes("/ecommerce/products") ? jsonResponse([PRODUCT]) : jsonResponse({ detail: "no" }, 404)));
  const view = (demo: boolean) => (
    <ReadOnlyDemoContext.Provider value>
      <DemoWritesContext.Provider value={demo}>
        <EcommerceView />
      </DemoWritesContext.Provider>
    </ReadOnlyDemoContext.Provider>
  );
  const { rerender } = render(view(false));
  await waitFor(() => expect(screen.getByTestId(`product-card-${PRODUCT.sku}`)).toBeInTheDocument());
  expect(screen.getByTestId(`product-card-${PRODUCT.sku}`)).not.toHaveTextContent(/out of stock/i);
  rerender(view(true));
  await waitFor(() => expect(screen.getByTestId(`product-card-${PRODUCT.sku}`)).toHaveTextContent(/out of stock/i));
});
