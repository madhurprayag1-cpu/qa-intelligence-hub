import { expect, test } from "@playwright/test";
import { FlightBookingPage } from "./pages/FlightBookingPage";
import * as os from "node:os";

// TEMPORARY XB2 diagnostic (diag branch only): per-step timing and runner load.
function lapper(project: string, title: string) {
  const t0 = Date.now();
  let last = t0;
  return (label: string) => {
    const now = Date.now();
    console.log(`XB2STEP ${JSON.stringify({ project, title, label, dt: now - last, t: now - t0, load1: Number(os.loadavg()[0].toFixed(2)) })}`);
    last = now;
  };
}

function passenger() {
  const stamp = Date.now();
  return { name: "Payment Form QA", email: `payment.form.${stamp}@synthetic.qahub.io` };
}

test.describe("Airline payment method forms", () => {
  test("card payment requires card fields before authorization", async ({ page }) => {
    const booking = new FlightBookingPage(page);
    await booking.goto();
    const p = passenger();
    await booking.searchFlights("ATH", "SKG");
    await booking.selectFirstAvailableFlight();
    await booking.enterPassengerDetails(p.name, p.email, 1);

    await expect(page.getByTestId("payment-details-form")).toBeVisible();
    await expect(page.getByTestId("payment-cardholder")).toBeVisible();
    await expect(page.getByTestId("payment-card-number")).toBeVisible();
    await expect(page.getByTestId("payment-card-expiry")).toBeVisible();
    await expect(page.getByTestId("payment-card-cvc")).toBeVisible();

    await booking.payButton.click();
    await expect(page.getByTestId("error-banner")).toContainText("cardholder name");
    await expect(booking.receiptCard).toHaveCount(0);
  });

  test("switching methods renders the correct details and cash confirmation", async ({ page }, testInfo) => {
    const lap = lapper(testInfo.project.name, "switching");
    const booking = new FlightBookingPage(page);
    await booking.goto();
    lap("goto");
    const p = passenger();
    await booking.searchFlights("ATH", "SKG");
    lap("search");
    await booking.selectFirstAvailableFlight();
    lap("select");
    await booking.enterPassengerDetails(p.name, p.email, 1);
    lap("book");

    await page.getByTestId("method-cc").click();
    lap("click cc");
    await expect(page.getByTestId("card-payment-fields")).toBeVisible();

    await page.getByTestId("method-3ds").click();
    lap("click 3ds");
    await expect(page.getByTestId("3ds-challenge-box")).toBeVisible();
    await expect(page.getByTestId("card-payment-fields")).toBeVisible();

    await page.getByText("Debit Card", { exact: true }).click();
    lap("click debit");
    await expect(page.getByTestId("card-payment-fields")).toBeVisible();

    await page.getByText("UPI", { exact: true }).click();
    lap("click upi");
    await expect(page.getByTestId("payment-upi-id")).toBeVisible();

    await page.getByText("Digital Wallet", { exact: true }).click();
    lap("click wallet");
    await expect(page.getByTestId("payment-wallet-provider")).toBeVisible();
    await expect(page.getByTestId("payment-wallet-account")).toBeVisible();

    await page.getByText("Easy Pay", { exact: true }).click();
    lap("click easy");
    await expect(page.getByTestId("payment-easy-phone")).toBeVisible();

    await page.getByText("Cash", { exact: true }).click();
    lap("click cash");
    await expect(page.getByTestId("payment-cash-confirm")).toBeVisible();
    await booking.payButton.click();
    lap("click pay");
    await expect(page.getByTestId("error-banner")).toContainText("Confirm that cash");
    lap("end");
  });
});
