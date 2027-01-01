import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { jsonResponse, requestHeader, requestJsonBody, requestUrl, stubFetch } from "../test/fetchMock";
import { readSource } from "../test/styleHygiene";
import type { EcommerceProduct } from "../types";
import { EcommerceView } from "./EcommerceView";
import { READ_ONLY_DEMO_TITLE } from "./ReadOnlyDemoContext";

const SESSION = { access_token: "demo-token", user: { id: 1, email: "demo@example.org", name: "Demo", role: "tester" } };

const PRODUCTS: EcommerceProduct[] = [
  { sku: "SKU-A", name: "Synthetic Headphones", category: "ELECTRONICS", price: 79.99, stock_quantity: 5, is_active: true },
  { sku: "SKU-B", name: "Synthetic Hoodie", category: "APPAREL", price: 40, stock_quantity: 0, is_active: true },
];

function order(id: string, status = "PAID", total = 99.5) {
  return { order_id: id, status, total_amount: total, created_at: "2026-12-15T10:00:00Z", items: [], owner_user_id: 1 };
}

const TOTALS = { subtotal: 79.99, discount_amount: 8, shipping_cost: 4.99, tax_amount: 5.76, total_amount: 82.74 };

type Handler = (url: string, init?: RequestInit) => Response | Promise<Response> | undefined;

/** Not the public demo, so the records load; the forms must stay off through the read-only flag alone. */
const writableHealth: Handler = (url) =>
  url.endsWith("/health") ? jsonResponse({ status: "healthy", public_demo_read_only: false }) : undefined;

/** Products answer with PRODUCTS, orders with the given list, anything unrouted 404s. */
function stubShop({ orders = [order("ORD-1")] } = {}, extra: Handler = () => undefined) {
  return stubFetch((url, init) => {
    const routed = extra(url, init);
    if (routed) return routed;
    const method = init?.method ?? "GET";
    if (url.endsWith("/auth/demo-session")) return jsonResponse(SESSION);
    if (method === "GET" && url.includes("/ecommerce/products")) return jsonResponse(PRODUCTS);
    if (method === "GET" && url.endsWith("/ecommerce/orders")) return jsonResponse(orders);
    return jsonResponse({ detail: `unrouted ${method} ${url}` }, 404);
  });
}

function callsTo(fetchMock: ReturnType<typeof stubFetch>, method: string, path: string) {
  return fetchMock.mock.calls.filter(
    ([url, init]) => (init?.method ?? "GET") === method && requestUrl(url).includes(path),
  );
}

describe("EcommerceView catalog and orders", () => {
  it("shows loading skeletons, then the products and orders from the API", async () => {
    stubShop();

    render(<EcommerceView />);

    expect(screen.getByTestId("products-loading")).toHaveAttribute("aria-busy", "true");
    expect(screen.getByTestId("orders-loading")).toBeInTheDocument();
    const headphones = await screen.findByTestId("product-card-SKU-A");
    expect(headphones).toHaveTextContent("Synthetic Headphones");
    expect(headphones).toHaveTextContent("5 in stock");
    expect(screen.getByTestId("product-card-SKU-B")).toHaveTextContent("Out of stock");
    expect(screen.getByTestId("add-to-cart-SKU-B")).toBeDisabled();
    // The first product is preloaded into the cart.
    expect(screen.getByTestId("qty-val-SKU-A")).toHaveTextContent("1");
    await waitFor(() => expect(screen.getByTestId("select-order-id")).toHaveValue("ORD-1"));
    expect(screen.getByTestId("input-rma-order-id")).toHaveValue("ORD-1");
    expect(screen.queryByTestId("products-loading")).not.toBeInTheDocument();
  });

  it("shows an empty state when no product matches the filters", async () => {
    const fetchMock = stubShop({}, (url) => (url.includes("/ecommerce/products") ? jsonResponse([]) : undefined));
    const user = userEvent.setup();

    render(<EcommerceView />);

    expect(await screen.findByTestId("products-empty")).toHaveTextContent("No products match these filters.");
    await user.selectOptions(screen.getByTestId("select-product-category"), "APPAREL");
    await user.click(screen.getByTestId("checkbox-in-stock-only"));

    await waitFor(() =>
      expect(callsTo(fetchMock, "GET", "/ecommerce/products?in_stock_only=true&category=APPAREL")).toHaveLength(1),
    );
  });

  it("offers exactly the categories the API accepts, and asks for the chosen one", async () => {
    const contract = /ProductCategory: ((?:"[A-Z_]+"(?: \| )?)+);/.exec(readSource(import.meta.url, "../generated/api-types.ts"));
    const apiCategories = [...(contract?.[1] ?? "").matchAll(/"([A-Z_]+)"/g)].map((match) => match[1] ?? "");
    expect(apiCategories.length).toBeGreaterThan(1);
    const fetchMock = stubShop();
    const user = userEvent.setup();

    render(<EcommerceView />);
    await screen.findByTestId("product-card-SKU-A");
    const select = screen.getByTestId("select-product-category");
    const [all, ...options] = within(select).getAllByRole<HTMLOptionElement>("option");

    expect(all).toHaveValue("");
    expect(options.map((option) => option.value).sort()).toEqual([...apiCategories].sort());
    for (const category of apiCategories) {
      await user.selectOptions(select, category);
      await waitFor(() => expect(callsTo(fetchMock, "GET", `&category=${category}`)).toHaveLength(1));
    }
  });

  it("shows errors with a retry, not invented data, when products and orders fail to load", async () => {
    let up = false;
    const fetchMock = stubShop({}, (url, init) =>
      !up && (init?.method ?? "GET") === "GET" && url.includes("/ecommerce/")
        ? jsonResponse({ detail: "catalog service down" }, 500)
        : undefined,
    );
    const user = userEvent.setup();

    render(<EcommerceView />);

    const productsError = await screen.findByTestId("products-load-error");
    expect(productsError).toHaveTextContent("Products unavailable");
    expect(productsError).toHaveTextContent("catalog service down");
    expect(await screen.findByTestId("orders-load-error")).toHaveTextContent("Orders unavailable");
    expect(screen.queryByTestId("products-empty")).not.toBeInTheDocument();
    expect(screen.queryByTestId("product-card-SKU-A")).not.toBeInTheDocument();

    up = true;
    await user.click(screen.getByTestId("products-load-error-retry"));
    await user.click(screen.getByTestId("orders-load-error-retry"));

    expect(await screen.findByTestId("product-card-SKU-A")).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByTestId("orders-load-error")).not.toBeInTheDocument());
    expect(callsTo(fetchMock, "GET", "/ecommerce/orders")).toHaveLength(2);
  });

  it("refreshes the catalog and orders from the banner button", async () => {
    const fetchMock = stubShop();
    const user = userEvent.setup();

    render(<EcommerceView />);
    await screen.findByTestId("product-card-SKU-A");
    await user.click(screen.getByTestId("ecommerce-refresh-btn"));

    await waitFor(() => expect(callsTo(fetchMock, "GET", "/ecommerce/products")).toHaveLength(2));
    expect(callsTo(fetchMock, "GET", "/ecommerce/orders")).toHaveLength(2);
  });
});

describe("EcommerceView return form order ID", () => {
  it.each([
    { name: "keeps an ID typed before the order list arrives", typed: "ORD-TYPED", expected: "ORD-TYPED" },
    { name: "prefills the latest order when the field is still empty", typed: "", expected: "ORD-1" },
  ])("$name", async ({ typed, expected }) => {
    let answerOrders: (response: Response) => void = () => {};
    const heldOrders = new Promise<Response>((resolve) => (answerOrders = resolve));
    const fetchMock = stubShop({}, (url, init) =>
      (init?.method ?? "GET") === "GET" && url.endsWith("/ecommerce/orders") ? heldOrders : undefined,
    );
    const user = userEvent.setup();

    render(<EcommerceView />);
    await waitFor(() => expect(callsTo(fetchMock, "GET", "/ecommerce/orders")).toHaveLength(1));
    const orderId = screen.getByTestId("input-rma-order-id");
    expect(orderId).toHaveValue("");
    if (typed) await user.type(orderId, typed);
    answerOrders(jsonResponse([order("ORD-1")]));

    // The order list is on screen, so the answer has been handled.
    await waitFor(() => expect(screen.getByTestId("select-order-id")).toHaveValue("ORD-1"));
    expect(orderId).toHaveValue(expected);
  });

  it("does not prefill a refund order ID while the user is entering it", async () => {
    let answerOrders: (response: Response) => void = () => {};
    const heldOrders = new Promise<Response>((resolve) => (answerOrders = resolve));
    const fetchMock = stubShop({}, (url, init) =>
      (init?.method ?? "GET") === "GET" && url.endsWith("/ecommerce/orders") ? heldOrders : undefined,
    );
    const user = userEvent.setup();

    render(<EcommerceView />);
    await waitFor(() => expect(callsTo(fetchMock, "GET", "/ecommerce/orders")).toHaveLength(1));
    const input = screen.getByTestId("input-rma-order-id");
    await user.click(input);
    expect(input).toHaveFocus();
    expect(input).toHaveValue("");

    // The background list returns after editing begins but before the first character.
    answerOrders(jsonResponse([order("ORD-EXISTING-123456")]));
    await waitFor(() => expect(screen.getByTestId("select-order-id")).toHaveValue("ORD-EXISTING-123456"));
    expect(input).toHaveValue("");

    const unknown = "ORD-E2E-1798742373829";
    await user.type(input, unknown);
    expect(input).toHaveValue(unknown);
    await user.click(screen.getByTestId("submit-refund-btn"));
    await waitFor(() => expect(callsTo(fetchMock, "POST", "/ecommerce/refunds")).toHaveLength(1));
    const [[, init]] = callsTo(fetchMock, "POST", "/ecommerce/refunds") as [[string, RequestInit]];
    expect(requestJsonBody(init)).toMatchObject({ order_id: unknown });
  });

  it("keeps a typed ID when the orders are refreshed", async () => {
    const orders = [order("ORD-1")];
    stubShop({ orders });
    const user = userEvent.setup();

    render(<EcommerceView />);
    const orderId = screen.getByTestId("input-rma-order-id");
    await waitFor(() => expect(orderId).toHaveValue("ORD-1"));
    await user.clear(orderId);
    await user.type(orderId, "ORD-TYPED");
    orders.unshift(order("ORD-2"));
    await user.click(screen.getByTestId("ecommerce-refresh-btn"));

    expect(await within(screen.getByTestId("select-order-id")).findByRole("option", { name: /ORD-2/ })).toBeInTheDocument();
    expect(orderId).toHaveValue("ORD-TYPED");
  });
});

describe("EcommerceView cart", () => {
  it("adds, increments, decrements and removes cart lines", async () => {
    stubShop();
    const user = userEvent.setup();

    render(<EcommerceView />);
    await screen.findByTestId("cart-row-SKU-A");

    await user.click(screen.getByTestId("add-to-cart-SKU-A"));
    expect(screen.getByTestId("qty-val-SKU-A")).toHaveTextContent("2");
    expect(screen.getByTestId("ecommerce-success-banner")).toHaveTextContent("Added Synthetic Headphones to cart.");
    await user.click(screen.getByTestId("qty-plus-SKU-A"));
    expect(screen.getByTestId("qty-val-SKU-A")).toHaveTextContent("3");
    await user.click(screen.getByTestId("qty-minus-SKU-A"));
    expect(screen.getByTestId("qty-val-SKU-A")).toHaveTextContent("2");
    expect(within(screen.getByTestId("cart-row-SKU-A")).getByText("$159.98")).toBeInTheDocument();

    await user.click(screen.getByTestId("remove-item-SKU-A"));

    expect(screen.queryByTestId("cart-items-table")).not.toBeInTheDocument();
    expect(screen.getByText("Your cart is empty. Add items from the catalog above.")).toBeInTheDocument();
    expect(screen.getByTestId("validate-cart-btn")).toBeDisabled();
    expect(screen.getByTestId("submit-checkout-btn")).toBeDisabled();
  });

  it("validates the cart on the server and shows the authoritative totals", async () => {
    const fetchMock = stubShop({}, (url, init) =>
      init?.method === "POST" && url.endsWith("/ecommerce/cart/validate")
        ? jsonResponse({ valid: true, items_count: 1, totals: TOTALS, applied_promo: "SAVE10" })
        : undefined,
    );
    const user = userEvent.setup();

    render(<EcommerceView />);
    await screen.findByTestId("cart-row-SKU-A");
    await user.selectOptions(screen.getByTestId("select-shipping-tier"), "EXPRESS");
    await user.type(screen.getByTestId("input-promo-code"), "  SAVE10 ");
    await user.click(screen.getByTestId("validate-cart-btn"));

    expect(await screen.findByTestId("cart-total-amount")).toHaveTextContent("$82.74");
    expect(screen.getByTestId("ecommerce-success-banner")).toHaveTextContent(
      "Cart validated: Subtotal $79.99, Total: $82.74.",
    );
    const [[, init]] = callsTo(fetchMock, "POST", "/ecommerce/cart/validate") as [[string, RequestInit]];
    expect(requestJsonBody(init)).toEqual({
      items: [{ sku: "SKU-A", product_name: "Synthetic Headphones", quantity: 1, unit_price: 79.99 }],
      shipping_tier: "EXPRESS",
      promo_code: "SAVE10",
    });
  });

  it("shows the API error when cart validation fails", async () => {
    stubShop({}, (url, init) =>
      init?.method === "POST" && url.endsWith("/ecommerce/cart/validate")
        ? jsonResponse({ detail: "Promo code expired" }, 422)
        : undefined,
    );
    const user = userEvent.setup();

    render(<EcommerceView />);
    await screen.findByTestId("cart-row-SKU-A");
    await user.click(screen.getByTestId("validate-cart-btn"));

    expect(await screen.findByTestId("ecommerce-error-banner")).toHaveTextContent("Promo code expired");
    expect(screen.queryByTestId("cart-totals-box")).not.toBeInTheDocument();
  });
});

describe("EcommerceView read-only demo mode", () => {
  it("disables checkout, order status changes and refunds but keeps cart validation", async () => {
    const fetchMock = stubShop({}, writableHealth);

    render(<EcommerceView readOnlyDemo />);
    await screen.findByTestId("cart-row-SKU-A");
    await waitFor(() => expect(screen.getByTestId("select-order-id")).toHaveValue("ORD-1"));

    for (const testId of ["submit-checkout-btn", "submit-status-update-btn", "submit-refund-btn"]) {
      const button = screen.getByTestId(testId);
      expect(button).toBeDisabled();
      expect(button).toHaveAttribute("title", READ_ONLY_DEMO_TITLE);
    }
    // Validation only computes prices and is allowed by the backend.
    expect(screen.getByTestId("validate-cart-btn")).toBeEnabled();
    expect(callsTo(fetchMock, "POST", "/ecommerce/checkout")).toHaveLength(0);
  });
});

describe("EcommerceView main actions", () => {
  it("checks out the cart, shows the order and refreshes the order list", async () => {
    let checkedOut = false;
    const fetchMock = stubShop({}, (url, init) => {
      if (init?.method === "POST" && url.endsWith("/ecommerce/checkout")) {
        checkedOut = true;
        return jsonResponse({ order_id: "ORD-NEW", status: "AUTHORIZED", total_amount: 82.74 });
      }
      if ((init?.method ?? "GET") === "GET" && url.endsWith("/ecommerce/orders") && checkedOut) {
        return jsonResponse([order("ORD-NEW", "AUTHORIZED", 82.74), order("ORD-1")]);
      }
      return undefined;
    });
    const user = userEvent.setup();

    render(<EcommerceView />);
    await screen.findByTestId("cart-row-SKU-A");
    await user.selectOptions(screen.getByTestId("select-checkout-defect"), "DEF-EC-003");
    await user.click(screen.getByTestId("submit-checkout-btn"));

    expect(await screen.findByTestId("checkout-order-id")).toHaveTextContent("ORDER: ORD-NEW");
    expect(screen.getByTestId("checkout-total-amount")).toHaveTextContent("$82.74");
    expect(screen.getByTestId("ecommerce-success-banner")).toHaveTextContent(
      "Order ORD-NEW AUTHORIZED! Authoritative total: $82.74.",
    );
    // The cart is cleared and the return form points at the new order.
    expect(screen.queryByTestId("cart-items-table")).not.toBeInTheDocument();
    expect(screen.getByTestId("input-rma-order-id")).toHaveValue("ORD-NEW");
    expect(screen.getByTestId("input-rma-sku")).toHaveValue("SKU-A");
    const [[, init]] = callsTo(fetchMock, "POST", "/ecommerce/checkout") as [[string, RequestInit]];
    expect(requestHeader(init, "X-Simulate-Defect")).toBe("DEF-EC-003");
    expect(requestJsonBody(init)).toMatchObject({
      customer_id: "CUST-EC-901",
      items: [{ sku: "SKU-A", quantity: 1 }],
      shipping_address: { city: "San Francisco", country: "US" },
    });
    await waitFor(() => expect(callsTo(fetchMock, "GET", "/ecommerce/orders")).toHaveLength(2));
  });

  it("shows the API error when checkout fails and keeps the cart", async () => {
    stubShop({}, (url, init) =>
      init?.method === "POST" && url.endsWith("/ecommerce/checkout")
        ? jsonResponse({ detail: "Insufficient stock for SKU-A" }, 409)
        : undefined,
    );
    const user = userEvent.setup();

    render(<EcommerceView />);
    await screen.findByTestId("cart-row-SKU-A");
    await user.click(screen.getByTestId("submit-checkout-btn"));

    expect(await screen.findByTestId("ecommerce-error-banner")).toHaveTextContent("Insufficient stock for SKU-A");
    expect(screen.getByTestId("cart-row-SKU-A")).toBeInTheDocument();
    expect(screen.queryByTestId("order-confirmation-box")).not.toBeInTheDocument();
  });

  it("moves the selected order to a new status", async () => {
    const fetchMock = stubShop({ orders: [order("ORD-1"), order("ORD-2")] }, (url, init) =>
      init?.method === "PUT" && url.includes("/ecommerce/orders/")
        ? jsonResponse({ order_id: "ORD-2", previous_status: "PAID", new_status: "SHIPPED" })
        : undefined,
    );
    const user = userEvent.setup();

    render(<EcommerceView />);
    await waitFor(() => expect(screen.getByTestId("select-order-id")).toHaveValue("ORD-1"));
    await user.selectOptions(screen.getByTestId("select-order-id"), "ORD-2");
    await user.selectOptions(screen.getByTestId("select-target-status"), "SHIPPED");
    await user.click(screen.getByTestId("submit-status-update-btn"));

    expect(await screen.findByTestId("ecommerce-success-banner")).toHaveTextContent(
      "Order ORD-2 status updated: transitioned from PAID to SHIPPED.",
    );
    const [[url, init]] = callsTo(fetchMock, "PUT", "/ecommerce/orders/") as [[string, RequestInit]];
    expect(url).toContain("/ecommerce/orders/ORD-2/status");
    expect(requestJsonBody(init)).toEqual({ status: "SHIPPED" });
  });

  it("keeps the status update disabled when there is no order", async () => {
    stubShop({ orders: [] });

    render(<EcommerceView />);
    await waitFor(() => expect(screen.queryByTestId("orders-loading")).not.toBeInTheDocument());

    expect(screen.getByTestId("submit-status-update-btn")).toBeDisabled();
    fireEvent.submit(screen.getByTestId("order-status-form"));
    expect(await screen.findByTestId("ecommerce-error-banner")).toHaveTextContent("Select an order to update status.");
  });

  it("processes a refund and flags a duplicate credit", async () => {
    const fetchMock = stubShop({}, (url, init) =>
      init?.method === "POST" && url.endsWith("/ecommerce/refunds")
        ? jsonResponse({
            refund_id: "REF-1",
            return_id: "RMA-EC-1001",
            order_id: "ORD-1",
            disbursed_amount: 79.99,
            processed_at: "2026-12-15T10:00:00Z",
            duplicate_credit: true,
          })
        : undefined,
    );
    const user = userEvent.setup();

    render(<EcommerceView />);
    await waitFor(() => expect(screen.getByTestId("input-rma-order-id")).toHaveValue("ORD-1"));
    await user.click(screen.getByTestId("submit-refund-btn"));

    expect(await screen.findByTestId("refund-id")).toHaveTextContent("REFUND: REF-1");
    expect(screen.getByTestId("refund-result-box")).toHaveTextContent("Duplicate refund payout");
    expect(screen.getByTestId("ecommerce-success-banner")).toHaveTextContent(
      "Refund REF-1 disbursed: $79.99 for Return RMA-EC-1001.",
    );
    const [[, init]] = callsTo(fetchMock, "POST", "/ecommerce/refunds") as [[string, RequestInit]];
    expect(requestJsonBody(init)).toMatchObject({ return_id: "RMA-EC-1001", order_id: "ORD-1", amount: 79.99, quantity: 1 });
  });

  it("rejects a refund without a valid amount before calling the API", async () => {
    const fetchMock = stubShop();
    const user = userEvent.setup();

    render(<EcommerceView />);
    await screen.findByTestId("product-card-SKU-A");
    await user.clear(screen.getByTestId("input-rma-amount"));
    fireEvent.submit(screen.getByTestId("refund-form"));

    expect(await screen.findByTestId("ecommerce-error-banner")).toHaveTextContent("Enter valid refund amount");
    expect(callsTo(fetchMock, "POST", "/ecommerce/refunds")).toHaveLength(0);
  });
});
