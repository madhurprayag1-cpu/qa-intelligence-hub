import { expect, test } from "@playwright/test";
import { EcommercePage } from "./pages/EcommercePage";
import { HealthcarePage } from "./pages/HealthcarePage";
import { TelecomPage } from "./pages/TelecomPage";
import { failedListLoad, holdRequests, injectFault, SERVER_ERROR_DETAIL, settleUi } from "./fixtures/networkFaults";

/**
 * Healthcare, Telecom and E-commerce views under API faults (gap review S11).
 *
 * Real journeys against the real backend; only the one call under test is
 * faulted with page.route. An action that fails must show the view's error
 * banner (not a blank card and not a fake success), keep the user's input,
 * and succeed when the user retries after the fault heals.
 *
 * KNOWN GAPS (today's behaviour, asserted so a fix must flip the test):
 *   DV-KG-01 Healthcare: a practitioner-list failure on load shows no error;
 *            the practitioner picker is simply empty.
 *   DV-KG-02 Telecom: a tariff-plan failure on load shows no error; the plan
 *            list is simply empty.
 *   DV-KG-03 E-commerce: a product-catalog failure on load shows no error;
 *            the catalog is simply empty.
 *   Each of these recovers only by reloading the page (no retry control).
 *   Frontend PR #188 adds a load-error panel with a Retry button to each view;
 *   these three tests accept either state (failedListLoad) and recover with
 *   Retry when it is there, so they pass before and after that PR merges.
 *   Once it has merged, tighten them to require the panel.
 */

function uniqueToken(): string {
  return `${Date.now()}${Math.floor(Math.random() * 1000)}`;
}

function randomDigits(count: number): string {
  let digits = "";
  for (let i = 0; i < count; i += 1) digits += Math.floor(Math.random() * 10).toString();
  return digits;
}

test.describe("Healthcare view under API faults", () => {
  test("DV-HC-01: patient intake 500 shows an error, keeps the form, and a retry enrols", async ({ page }) => {
    const hc = new HealthcarePage(page);
    await hc.goto();
    const lastName = `Fault${uniqueToken()}`;
    await hc.inputFirstName.fill("Ada");
    await hc.inputLastName.fill(lastName);
    await hc.inputEmail.fill(`ada.${uniqueToken()}@synthetic.qahub.io`);

    const fault = await injectFault(page, "**/healthcare/patients", { kind: "json-error", status: 500 }, { method: "POST" });
    await hc.submitPatientBtn.click();

    await expect(hc.errorBanner).toContainText(SERVER_ERROR_DETAIL);
    await expect(hc.successBanner).toHaveCount(0);
    await expect(hc.inputLastName).toHaveValue(lastName);
    expect(fault.hits()).toBe(1);

    await fault.heal();
    await hc.submitPatientBtn.click();
    await expect(hc.successBanner).toContainText("enrolled successfully");
    await expect(hc.errorBanner).toHaveCount(0);
    await expect(hc.patientName).toContainText(lastName);
  });

  test("DV-HC-02: a network failure during dosage calculation shows an error and a retry computes", async ({ page }) => {
    const hc = new HealthcarePage(page);
    await hc.goto();

    const fault = await injectFault(page, "**/healthcare/dosage/calculate", { kind: "network-down" });
    await hc.submitDosageBtn.click();

    await expect(hc.errorBanner).toContainText(/Could not reach the server/i);
    await expect(hc.dosageResultBox).toHaveCount(0);

    await fault.heal();
    await hc.submitDosageBtn.click();
    await expect(hc.dosageResultBox).toBeVisible();
    await expect(hc.dosageResultBox).toContainText("Amoxicillin");
    await expect(hc.errorBanner).toHaveCount(0);
  });

  test("DV-HC-03: a slow dosage calculation shows a busy, disabled button until the result", async ({ page }) => {
    const hc = new HealthcarePage(page);
    await hc.goto();

    const slow = await holdRequests(page, "**/healthcare/dosage/calculate");
    await hc.submitDosageBtn.click();
    await slow.arrived;
    await expect(hc.submitDosageBtn).toBeDisabled();
    await expect(hc.submitDosageBtn).toHaveText(/Calculating/);

    slow.release();
    await expect(hc.dosageResultBox).toBeVisible();
    await expect(hc.submitDosageBtn).toBeEnabled();
    await slow.heal();
  });

  test("DV-KG-01 (known gap): a practitioner-list 500 on load leaves an empty picker (no error today, Retry panel after #188)", async ({ page }) => {
    const fault = await injectFault(page, "**/healthcare/practitioners", { kind: "json-error", status: 500 });
    const appointmentsLoaded = page.waitForResponse((r) => r.url().includes("/healthcare/appointments"));
    const hc = new HealthcarePage(page);
    await hc.goto();

    await expect.poll(() => fault.hits()).toBeGreaterThan(0);
    await appointmentsLoaded;
    await settleUi(page);
    const retry = await failedListLoad(page, "healthcare-load-error");
    // The action banner is never used for a load failure, in either state.
    await expect(hc.errorBanner).toHaveCount(0);
    await expect(hc.selectPractitioner.locator("option")).toHaveCount(0);

    await fault.heal();
    if (retry) await retry.click();
    else await hc.goto();
    await expect(hc.selectPractitioner.locator("option").first()).toBeAttached();
    await expect(page.getByTestId("healthcare-load-error")).toHaveCount(0);
  });
});

test.describe("Telecom view under API faults", () => {
  test("DV-TC-01: subscriber provisioning 503 shows an error and a retry provisions", async ({ page }) => {
    const tc = new TelecomPage(page);
    await tc.goto();
    const msisdn = `+1555${randomDigits(7)}`;
    await tc.inputMsisdn.fill(msisdn);
    await tc.inputIccid.fill(`8901410321${randomDigits(10)}`);
    await tc.inputImsi.fill(`310410${randomDigits(9)}`);

    const fault = await injectFault(
      page,
      "**/telecom/subscribers",
      { kind: "json-error", status: 503, detail: "Subscriber provisioning is temporarily unavailable" },
      { method: "POST" },
    );
    await tc.submitProvisionBtn.click();

    await expect(tc.errorBanner).toContainText("Subscriber provisioning is temporarily unavailable");
    await expect(tc.activeSubscriberCard).toHaveCount(0);
    await expect(tc.inputMsisdn).toHaveValue(msisdn);

    await fault.heal();
    await tc.submitProvisionBtn.click();
    await expect(tc.activeSubscriberCard).toBeVisible();
    await expect(tc.subscriberMsisdn).toContainText(msisdn);
    await expect(tc.errorBanner).toHaveCount(0);
  });

  test("DV-TC-02: a slow provisioning call shows a busy, disabled button until it completes", async ({ page }) => {
    const tc = new TelecomPage(page);
    await tc.goto();
    const msisdn = `+1555${randomDigits(7)}`;
    await tc.inputMsisdn.fill(msisdn);
    await tc.inputIccid.fill(`8901410321${randomDigits(10)}`);
    await tc.inputImsi.fill(`310410${randomDigits(9)}`);

    const slow = await holdRequests(page, "**/telecom/subscribers", { method: "POST" });
    await tc.submitProvisionBtn.click();
    await slow.arrived;
    await expect(tc.submitProvisionBtn).toBeDisabled();
    await expect(tc.submitProvisionBtn).toHaveText(/Activating/);

    slow.release();
    await expect(tc.activeSubscriberCard).toBeVisible();
    await expect(tc.subscriberMsisdn).toContainText(msisdn);
    await slow.heal();
  });

  test("DV-KG-02 (known gap): a tariff-plan 500 on load leaves an empty plan list (no error today, Retry panel after #188)", async ({ page }) => {
    const fault = await injectFault(page, "**/telecom/plans", { kind: "json-error", status: 500 });
    const tc = new TelecomPage(page);
    await tc.goto();

    await expect.poll(() => fault.hits()).toBeGreaterThan(0);
    await settleUi(page);
    const retry = await failedListLoad(page, "plans-load-error");
    await expect(tc.errorBanner).toHaveCount(0);
    await expect(tc.plansList.locator('[data-testid^="plan-card-"]')).toHaveCount(0);

    await fault.heal();
    if (retry) await retry.click();
    else await tc.goto();
    await expect(tc.plansList.locator('[data-testid^="plan-card-"]').first()).toBeVisible();
    await expect(page.getByTestId("plans-load-error")).toHaveCount(0);
  });
});

test.describe("E-commerce view under API faults", () => {
  async function cartWithOneProduct(ec: EcommercePage) {
    const cards = ec.page.locator('[data-testid^="product-card-"]');
    await expect(cards.first()).toBeVisible({ timeout: 10000 });
    const sku = ((await cards.first().getAttribute("data-testid")) ?? "").replace("product-card-", "");
    await ec.addToCart(sku).click();
    await expect(ec.cartRow(sku)).toBeVisible();
  }

  test("DV-EC-01: cart validation 500 shows an error, no totals, and a retry prices the cart", async ({ page }) => {
    const ec = new EcommercePage(page);
    await ec.goto();
    await cartWithOneProduct(ec);

    const fault = await injectFault(page, "**/ecommerce/cart/validate", { kind: "json-error", status: 500 });
    await ec.validateCartBtn.click();

    await expect(ec.errorBanner).toContainText(SERVER_ERROR_DETAIL);
    await expect(ec.cartTotalsBox).toHaveCount(0);

    await fault.heal();
    await ec.validateCartBtn.click();
    await expect(ec.cartTotalsBox).toBeVisible();
    await expect(ec.cartTotalAmount).toContainText("$");
    await expect(ec.errorBanner).toHaveCount(0);
  });

  test("DV-EC-02: a gateway 504 during cart validation shows a readable error and a retry recovers", async ({ page }) => {
    const ec = new EcommercePage(page);
    await ec.goto();
    await cartWithOneProduct(ec);

    const fault = await injectFault(page, "**/ecommerce/cart/validate", { kind: "gateway-error", status: 504 });
    await ec.validateCartBtn.click();

    await expect(ec.errorBanner).toContainText("Cart validation failed");
    await expect(ec.errorBanner).not.toContainText("<html");
    await expect(ec.cartTotalsBox).toHaveCount(0);

    await fault.heal();
    await ec.validateCartBtn.click();
    await expect(ec.cartTotalsBox).toBeVisible();
  });

  test("DV-KG-03 (known gap): a product-catalog 500 on load leaves an empty catalog (no error today, Retry panel after #188)", async ({ page }) => {
    const fault = await injectFault(page, "**/ecommerce/products**", { kind: "json-error", status: 500 });
    const ec = new EcommercePage(page);
    await ec.goto();

    await expect.poll(() => fault.hits()).toBeGreaterThan(0);
    await settleUi(page);
    const retry = await failedListLoad(page, "products-load-error");
    await expect(ec.errorBanner).toHaveCount(0);
    await expect(ec.productList.locator('[data-testid^="product-card-"]')).toHaveCount(0);

    await fault.heal();
    if (retry) await retry.click();
    else await ec.goto();
    await expect(ec.productList.locator('[data-testid^="product-card-"]').first()).toBeVisible();
    await expect(page.getByTestId("products-load-error")).toHaveCount(0);
  });
});
