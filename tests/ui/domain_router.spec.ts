import { expect, test } from "@playwright/test";
import { recordNativeSyntheticEqual } from "./reporters/syntheticEquality";
import { startQaEngineerSession } from "./fixtures/staffSession";

test.describe("Domain Router planning receipts", () => {
  test.beforeEach(async ({ page }) => {
    await page.goto("/");
    await startQaEngineerSession(page);
    await page.getByTestId("tab-qa-platform").click();
  });

  test("suggests a cross-domain requirement and confirms the actual API receipt", async ({ page }) => {
    const router = page.getByRole("region", { name: "Domain Router" });
    await router.getByLabel("Synthetic requirement").fill("Flight search, airport, seat inventory and airline booking with KYC checks");
    const suggested = page.waitForResponse(r => r.url().endsWith("/qa/requirements/route/suggest") && r.request().method() === "POST");
    await router.getByRole("button", { name: "Suggest domains" }).click();
    await recordNativeSyntheticEqual((await suggested).status(), 200);
    await expect(router.getByLabel("Primary domain")).toHaveValue("airline");
    await expect(router.getByLabel("Secondary FinTech")).toBeChecked();
    const locked = page.waitForResponse(r => r.url().endsWith("/qa/requirements/route/lock") && r.request().method() === "POST");
    await router.getByRole("button", { name: "Confirm route" }).click();
    const response = await locked;
    await recordNativeSyntheticEqual(response.status(), 200);
    const receipt = await response.json();
    expect(receipt).toMatchObject({ primary_domain: "airline", secondary_domains: ["fintech"], decision_type: "confirmed" });
    expect(receipt.digest).toMatch(/^[a-f0-9]{64}$/);
    await expect(router.getByLabel("Locked routing receipt")).toHaveValue(JSON.stringify(receipt, null, 2));
    await router.getByLabel("Synthetic requirement").fill("Build a button");
    await expect(router.getByLabel("Locked routing receipt")).toHaveCount(0);
  });

  test("unknown requirement needs an explicit client override before locking", async ({ page }) => {
    const router = page.getByRole("region", { name: "Domain Router" });
    await router.getByLabel("Synthetic requirement").fill("Build a button");
    await router.getByRole("button", { name: "Suggest domains" }).click();
    await expect(router.getByText("Unknown routing: choose explicitly.")).toBeVisible();
    await expect(router.getByRole("button", { name: "Override route" })).toBeDisabled();
    await router.getByLabel("Primary domain").selectOption("telecom");
    await router.getByLabel("Secondary Healthcare").check();
    const locked = page.waitForResponse(r => r.url().endsWith("/qa/requirements/route/lock") && r.request().method() === "POST");
    await router.getByRole("button", { name: "Override route" }).click();
    const response = await locked;
    await recordNativeSyntheticEqual(response.status(), 200);
    const receipt = await response.json();
    expect(receipt).toMatchObject({ primary_domain: "telecom", secondary_domains: ["healthcare"], decision_type: "override" });
    await expect(router.getByLabel("Locked routing receipt")).toHaveValue(JSON.stringify(receipt, null, 2));
    await router.getByLabel("Primary domain").selectOption("airline");
    await expect(router.getByLabel("Locked routing receipt")).toHaveCount(0);
  });
});
