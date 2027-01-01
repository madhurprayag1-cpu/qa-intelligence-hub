import { expect, test } from "@playwright/test";
import { EcommercePage } from "./pages/EcommercePage";

/**
 * E-Commerce E2E Test Suite – Phase 1B.4
 *
 * Tests the complete server-authoritative retail workflow through the real browser:
 *   - Domain selection from the persistent Domain Selector
 *   - Product catalog browsing and category filtering
 *   - Cart add/remove and pricing / shipping tiers
 *   - Server-authoritative checkout with order confirmation
 *   - Order lifecycle state machine transitions
 *   - RMA / return / refund workflow
 *   - Defect simulation scenarios
 *   - Validation / error scenarios
 *
 * Rules (AGENTS.md §16):
 *   - Real frontend → backend API → PostgreSQL persistence.
 *   - No domain APIs mocked.
 *   - Deterministic waits; no arbitrary sleeps.
 *   - One expected result per test. A defect test asserts the defect's own effect.
 */
test.describe("E-Commerce Retail Workflow E2E Suite", () => {
  // -------------------------------------------------------------------
  // 1. Domain Selection
  // -------------------------------------------------------------------
  test("EC-01: Domain selector switches to E-Commerce view", async ({ page }) => {
    const ecPage = new EcommercePage(page);
    await ecPage.goto();

    // Domain selector bar must be visible
    await expect(ecPage.byTestId("domain-selector")).toBeVisible();

    // Domain button shows active state
    const domainBtn = ecPage.byTestId("domain-select-ecommerce");
    await expect(domainBtn).toHaveAttribute("aria-selected", "true");

    // E-Commerce view root is visible
    await expect(ecPage.view).toBeVisible();
    await expect(ecPage.banner).toBeVisible();
    await expect(ecPage.banner).toContainText(/E-Commerce|Retail|Shop/i);

    // Catalog and cart sections rendered
    await expect(ecPage.catalogSection).toBeVisible();
    await expect(ecPage.cartSection).toBeVisible();
  });

  // -------------------------------------------------------------------
  // 2. Product Catalog
  // -------------------------------------------------------------------
  test("EC-02: Product catalog renders products from the backend", async ({ page }) => {
    const ecPage = new EcommercePage(page);
    await ecPage.goto();

    // Product list should populate from the API
    await expect(ecPage.productList).toBeVisible({ timeout: 10000 });

    const productCards = ecPage.page.locator('[data-testid^="product-card-"]');
    await expect(productCards.first()).toBeVisible({ timeout: 10000 });

    // Each product card should show a price
    const firstCard = productCards.first();
    await expect(firstCard).toContainText(/\$/);
  });

  // -------------------------------------------------------------------
  // 3. Category Filtering
  // -------------------------------------------------------------------
  test("EC-03: Category filter narrows product catalog", async ({ page }) => {
    const ecPage = new EcommercePage(page);
    await ecPage.goto();

    await expect(ecPage.productList).toBeVisible({ timeout: 10000 });

    // Built-in catalog: the headphones are ELECTRONICS, the T-shirt is APPAREL.
    await expect(ecPage.productCard("SKU-ECOM-1001")).toBeVisible();
    await expect(ecPage.productCard("SKU-ECOM-1003")).toBeVisible();

    await ecPage.selectProductCategory.selectOption("APPAREL");

    await expect(ecPage.productCard("SKU-ECOM-1001")).toHaveCount(0);
    await expect(ecPage.productCard("SKU-ECOM-1003")).toBeVisible();
    const cards = ecPage.page.locator('[data-testid^="product-card-"]');
    await expect(cards.filter({ hasNotText: "APPAREL" })).toHaveCount(0);
  });

  // -------------------------------------------------------------------
  // 4. Add to Cart
  // -------------------------------------------------------------------
  test("EC-04: Adding a product to cart renders cart row", async ({ page }) => {
    const ecPage = new EcommercePage(page);
    await ecPage.goto();

    await expect(ecPage.productList).toBeVisible({ timeout: 10000 });
    const productCards = ecPage.page.locator('[data-testid^="product-card-"]');
    await expect(productCards.first()).toBeVisible({ timeout: 10000 });

    // Extract the first product's SKU from the testid attribute
    const firstCardTestId = await productCards.first().getAttribute("data-testid") ?? "";
    const sku = firstCardTestId.replace("product-card-", "");

    // Add to cart
    const addBtn = ecPage.addToCart(sku);
    await expect(addBtn).toBeVisible();
    await addBtn.click();

    // Cart items table should now show the product row
    await expect(ecPage.cartItemsTable).toBeVisible();
    const cartRow = ecPage.cartRow(sku);
    await expect(cartRow).toBeVisible();
    await expect(cartRow).toContainText(sku);
  });

  // -------------------------------------------------------------------
  // 5. Cart Quantity Adjustment
  // -------------------------------------------------------------------
  test("EC-05: Cart quantity plus button increments the count", async ({ page }) => {
    const ecPage = new EcommercePage(page);
    await ecPage.goto();

    await expect(ecPage.productList).toBeVisible({ timeout: 10000 });
    const productCards = ecPage.page.locator('[data-testid^="product-card-"]');
    await expect(productCards.first()).toBeVisible({ timeout: 10000 });

    const firstCardTestId = await productCards.first().getAttribute("data-testid") ?? "";
    const sku = firstCardTestId.replace("product-card-", "");

    // Add product to cart
    await ecPage.addToCart(sku).click();
    await expect(ecPage.cartRow(sku)).toBeVisible();

    // Get initial quantity
    const qtyLocator = ecPage.cartQtyVal(sku);
    const initialQty = parseInt((await qtyLocator.textContent()) ?? "1", 10);

    // Click plus
    const plusBtn = ecPage.byTestId(`qty-plus-${sku}`);
    await plusBtn.click();

    // Quantity should increment
    const newQty = parseInt((await qtyLocator.textContent()) ?? "1", 10);
    expect(newQty).toBe(initialQty + 1);
  });

  // -------------------------------------------------------------------
  // 6. Cart Validation & Totals
  // -------------------------------------------------------------------
  test("EC-06: Validate cart produces server-authoritative totals", async ({ page }) => {
    const ecPage = new EcommercePage(page);
    await ecPage.goto();

    await expect(ecPage.productList).toBeVisible({ timeout: 10000 });
    const productCards = ecPage.page.locator('[data-testid^="product-card-"]');
    await expect(productCards.first()).toBeVisible({ timeout: 10000 });

    const firstCardTestId = await productCards.first().getAttribute("data-testid") ?? "";
    const sku = firstCardTestId.replace("product-card-", "");
    await ecPage.addToCart(sku).click();
    await expect(ecPage.cartRow(sku)).toBeVisible();

    // Validate cart
    await expect(ecPage.validateCartBtn).toBeVisible();
    await ecPage.validateCartBtn.click();

    await expect(ecPage.cartTotalsBox).toBeVisible({ timeout: 12000 });
    await expect(ecPage.cartTotalAmount).toBeVisible();

    // Total must be a positive dollar amount
    const totalText = await ecPage.cartTotalAmount.textContent() ?? "";
    expect(totalText).toMatch(/\$\d+\.\d{2}/);
  });

  // -------------------------------------------------------------------
  // 7. Checkout – Happy Path
  // -------------------------------------------------------------------
  test("EC-07: Complete checkout flow produces an order ID", async ({ page }) => {
    const ecPage = new EcommercePage(page);
    await ecPage.goto();

    await expect(ecPage.productList).toBeVisible({ timeout: 10000 });
    const productCards = ecPage.page.locator('[data-testid^="product-card-"]');
    await expect(productCards.first()).toBeVisible({ timeout: 10000 });

    const firstCardTestId = await productCards.first().getAttribute("data-testid") ?? "";
    const sku = firstCardTestId.replace("product-card-", "");
    await ecPage.addToCart(sku).click();
    await expect(ecPage.cartRow(sku)).toBeVisible();

    const ts = Date.now();
    await ecPage.checkout({
      customerId: `CUST-E2E-${ts}`,
      email: `checkout.e2e${ts}@synthetic.qahub.io`,
      street: "123 E2E Street",
      city: "Testville",
      zip: "10001",
      country: "US",
    });

    // Order confirmation box visible with an order ID
    await expect(ecPage.orderConfirmationBox).toBeVisible({ timeout: 15000 });
    await expect(ecPage.checkoutOrderId).toBeVisible();
    const orderId = await ecPage.checkoutOrderId.textContent() ?? "";
    expect(orderId.trim().length).toBeGreaterThan(3);

    // Total amount displayed
    await expect(ecPage.checkoutTotalAmount).toBeVisible();
  });

  // -------------------------------------------------------------------
  // 8. Order Lifecycle – State Transition
  // -------------------------------------------------------------------
  test("EC-08: Order status can be transitioned to PAID", async ({ page }) => {
    const ecPage = new EcommercePage(page);
    await ecPage.goto();

    // Independence (parallel workers): always create this test's own order
    // instead of transitioning whichever order the shared list shows first,
    // which another worker may already have moved to PAID or CANCELLED.
    await expect(ecPage.orderLifecycleSection).toBeVisible({ timeout: 10000 });
    await expect(ecPage.productList).toBeVisible({ timeout: 10000 });
    const productCards = ecPage.page.locator('[data-testid^="product-card-"]');
    await expect(productCards.first()).toBeVisible({ timeout: 10000 });
    const firstCardTestId = (await productCards.first().getAttribute("data-testid")) ?? "";
    const sku = firstCardTestId.replace("product-card-", "");
    await ecPage.addToCart(sku).click();
    const ts = Date.now();
    await ecPage.checkout({
      customerId: `CUST-LC-${ts}`,
      email: `lifecycle.e2e${ts}@synthetic.qahub.io`,
      street: "456 Status Ave",
      city: "Stateville",
      zip: "20001",
      country: "US",
    });
    const orderId = ((await ecPage.checkoutOrderId.textContent()) ?? "").replace("ORDER:", "").trim();
    expect(orderId).not.toBe("");
    await expect(ecPage.selectOrderId.locator(`option[value="${orderId}"]`)).toBeAttached({ timeout: 10000 });
    await ecPage.selectOrderId.selectOption(orderId);

    // Transition to PAID
    await ecPage.updateOrderStatus("PAID");
    await expect(ecPage.successBanner).toContainText(`Order ${orderId} status updated`);
    // The UI's "PAID" maps to the backend state PAYMENT_AUTHORIZED.
    await expect(ecPage.successBanner).toContainText(/to PAYMENT_AUTHORIZED\./);
  });

  // -------------------------------------------------------------------
  // 9. RMA / Refund Workflow
  // -------------------------------------------------------------------
  test("EC-09: RMA refund of an own order is paid out in full", async ({ page }, testInfo) => {
    const ecPage = new EcommercePage(page);
    await ecPage.goto();

    // A refund needs an order of this user: buy one unit of the product that the page puts into the cart.
    const cartRow = ecPage.page.locator('[data-testid^="cart-row-"]').first();
    await expect(cartRow).toBeVisible({ timeout: 10000 });
    const sku = ((await cartRow.getAttribute("data-testid")) ?? "").replace("cart-row-", "");
    const unitPrice = (await ecPage.cartLine(sku)).unitPrice;
    const ts = Date.now();
    await ecPage.checkout({ customerId: `CUST-RMA-${ts}`, email: `rma.e2e${ts}@synthetic.qahub.io` });
    const orderId = await ecPage.confirmedOrderId();

    const rmaId = `RMA-E2E-${ts}`;
    const reason = "E2E test return: product defective";
    const expectedRequest = {
      return_id: rmaId, order_id: orderId, sku, quantity: 1, amount: unitPrice, reason,
    };
    // Observe the first POST regardless of status or payload: filtering on
    // expected values would hide the very mismatch this test investigates.
    const refundRequestPromise = page.waitForRequest(request =>
      request.method() === "POST" && new URL(request.url()).pathname.endsWith("/ecommerce/refunds"),
    );
    const [refundRequest] = await Promise.all([
      refundRequestPromise,
      ecPage.processRefund({ rmaId, orderId, sku, amount: unitPrice.toFixed(2), reason }),
    ]);
    const requestBody = refundRequest.postDataJSON();
    const simulateDefectPresent = (await refundRequest.headerValue("x-simulate-defect")) !== null;
    const requestEvidence = {
      return_id: requestBody?.return_id, order_id: requestBody?.order_id,
      sku: requestBody?.sku, quantity: requestBody?.quantity,
      amount: requestBody?.amount, reason: requestBody?.reason,
    };
    const expectedCents = Math.round(unitPrice * 100);
    await testInfo.attach("EC-09-refund-request.json", {
      contentType: "application/json",
      body: JSON.stringify({ expected: expectedRequest, observed: requestEvidence,
        expected_amount_cents: expectedCents,
        observed_amount_cents: typeof requestBody?.amount === "number" ? Math.round(requestBody.amount * 100) : null,
        expected_simulate_defect_header_present: false, observed_simulate_defect_header_present: simulateDefectPresent }),
    });

    // Match the response to this same observed request. The response schema
    // contains refund/return/order IDs and amount, but no SKU or quantity.
    const refundResponse = await refundRequest.response();
    expect(refundResponse, "Observed refund POST must receive a response").not.toBeNull();
    const responseBody = await refundResponse!.json().catch(() => null);
    const requestId = await refundResponse!.headerValue("x-request-id");
    const responseEvidence = {
      status: refundResponse!.status(), request_id: requestId, refund_id: responseBody?.refund_id,
      return_id: responseBody?.return_id, order_id: responseBody?.order_id,
      disbursed_amount: responseBody?.disbursed_amount,
      duplicate_credit: responseBody?.duplicate_credit,
    };
    await testInfo.attach("EC-09-refund-response.json", {
      contentType: "application/json",
      body: JSON.stringify({
        expected: { status: 201, return_id: rmaId, order_id: orderId,
          disbursed_amount: unitPrice, duplicate_credit: false },
        observed: responseEvidence, expected_amount_cents: expectedCents,
        observed_amount_cents: typeof responseBody?.disbursed_amount === "number"
          ? Math.round(responseBody.disbursed_amount * 100) : null,
      }),
    });

    expect(requestBody, "Exact selected refund request").toEqual(expectedRequest);
    expect(simulateDefectPresent).toBe(false);
    expect(Math.round(requestBody.amount * 100)).toBe(expectedCents);
    expect(refundResponse!.status()).toBe(201);
    expect(requestId, "Backend response correlation ID").toMatch(/^[A-Za-z0-9._-]{1,64}$/);
    expect(responseBody?.return_id).toBe(rmaId);
    expect(responseBody?.order_id).toBe(orderId);
    expect(responseBody?.refund_id).toMatch(/^RFND-/);
    expect(responseBody?.duplicate_credit).toBe(false);
    expect(responseBody?.disbursed_amount).toBe(unitPrice);
    expect(Math.round(responseBody.disbursed_amount * 100)).toBe(expectedCents);

    await expect(ecPage.refundResultBox).toContainText(`DISBURSED: $${unitPrice.toFixed(2)}`, { timeout: 12000 });
    await expect(ecPage.successBanner).toContainText(`for Return RMA-E2E-${ts}.`);
    await expect(ecPage.errorBanner).toBeHidden();
  });

  test("EC-12: RMA refund of an unknown order is refused", async ({ page }) => {
    const ecPage = new EcommercePage(page);
    await ecPage.goto();

    const ts = Date.now();
    await ecPage.processRefund({
      rmaId: `RMA-E2E-${ts}`,
      orderId: `ORD-E2E-${ts}`,
      sku: "SKU-ECOM-1001",
      amount: "19.99",
      reason: "E2E test return: unknown order",
    });

    await expect(ecPage.errorBanner).toContainText(`Order ORD-E2E-${ts} not found.`, { timeout: 12000 });
    await expect(ecPage.refundResultBox).toBeHidden();
  });

  // -------------------------------------------------------------------
  // 10. DEF-EC-002 Promo Stacking Defect
  // -------------------------------------------------------------------
  test("EC-10: DEF-EC-002 promo stacking charges only 5% of the subtotal", async ({ page }) => {
    const ecPage = new EcommercePage(page);
    await ecPage.goto();

    const cartRow = ecPage.page.locator('[data-testid^="cart-row-"]').first();
    await expect(cartRow).toBeVisible({ timeout: 10000 });
    const sku = ((await cartRow.getAttribute("data-testid")) ?? "").replace("cart-row-", "");
    const line = await ecPage.cartLine(sku);
    const subtotal = line.unitPrice * line.quantity;

    // The correct total for the same cart: no promo code, so at least the subtotal plus tax.
    await ecPage.validateCartBtn.click();
    await expect(ecPage.cartTotalAmount).toBeVisible({ timeout: 12000 });
    const correctTotal = Number(((await ecPage.cartTotalAmount.textContent()) ?? "").replace("$", ""));
    expect(correctTotal).toBeGreaterThan(subtotal);

    await ecPage.selectCheckoutDefect.selectOption("DEF-EC-002");
    const ts = Date.now();
    await ecPage.checkout({ customerId: `CUST-PROMO-${ts}`, email: `promo.e2e${ts}@synthetic.qahub.io` });

    // The defect's own effect: 95% off, no shipping, no tax, and the order is still authorized.
    const chargedTotal = Number(((await ecPage.checkoutTotalAmount.textContent()) ?? "").replace("$", ""));
    expect(chargedTotal).toBeCloseTo(subtotal * 0.05, 2);
    await expect(ecPage.orderConfirmationBox).toContainText("STATUS: PAYMENT_AUTHORIZED");
  });

  // -------------------------------------------------------------------
  // 11. Validation – Empty cart checkout
  // -------------------------------------------------------------------
  test("EC-11: Checkout with empty cart is rejected with error", async ({ page }) => {
    const ecPage = new EcommercePage(page);
    await ecPage.goto();

    await expect(ecPage.cartSection).toBeVisible();
    await expect(ecPage.productList.locator('[data-testid^="product-card-"]').first()).toBeVisible({ timeout: 10000 });
    const cartRows = ecPage.page.locator('[data-testid^="cart-row-"]');
    while (await cartRows.count() > 0) {
      const firstRow = cartRows.first();
      await firstRow.getByTestId(`remove-item-${(await firstRow.getAttribute("data-testid"))?.replace("cart-row-", "")}`).click();
      await expect(firstRow).toBeHidden();
    }
    await expect(ecPage.submitCheckoutBtn).toBeDisabled();
    await expect(ecPage.cartEmptyMessage).toBeVisible();

    // Empty-cart checkout must be prevented by the rendered UI.
    const ts = Date.now();
    await ecPage.inputCustomerId.fill(`CUST-EMPTY-${ts}`);
    await ecPage.inputCustomerEmail.fill(`empty.e2e${ts}@synthetic.qahub.io`);
    await expect(ecPage.submitCheckoutBtn).toBeDisabled();
    await expect(ecPage.cartEmptyMessage).toBeVisible();
  });
});
