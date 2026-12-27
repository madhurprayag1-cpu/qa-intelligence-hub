import { expect, test } from "@playwright/test";
import { TelecomPage } from "./pages/TelecomPage";

/**
 * Telecom E2E Test Suite – Phase 1B.4
 *
 * Tests the complete 5G/BSS workflow through the real browser:
 *   - Domain selection from the persistent Domain Selector
 *   - 5G tariff plan catalog
 *   - Subscriber provisioning (MSISDN / IMSI / ICCID binding)
 *   - CPNI inspection and subscription lifecycle FSM
 *   - SIM / eSIM swap engine
 *   - CDR generation and rating (voice / data / SMS)
 *   - Billing / balance summary
 *   - Defect simulation scenarios
 *   - Validation / error scenarios
 *
 * Rules (AGENTS.md §16):
 *   - Real frontend → backend API → PostgreSQL persistence.
 *   - No domain APIs mocked.
 *   - Deterministic waits; no arbitrary sleeps.
 *   - One expected result per test. A defect test asserts the defect's own effect.
 */

/**
 * Nine digits that no other running test has: the last seven of the clock plus this worker's slot.
 * The clock alone is not enough: TC-08 and TC-09 once started in the same millisecond, provisioned
 * the same MSISDN and were both charged to it. Tests that run together never share a slot.
 */
function lineDigits(): string {
  const slot = String(test.info().parallelIndex).padStart(2, "0");
  return `${String(Date.now()).slice(-7)}${slot}`;
}

test.describe("Telecom 5G/BSS Workflow E2E Suite", () => {
  // -------------------------------------------------------------------
  // 1. Domain Selection
  // -------------------------------------------------------------------
  test("TC-01: Domain selector switches to Telecom view", async ({ page }) => {
    const tcPage = new TelecomPage(page);
    await tcPage.goto();

    // Domain selector bar must be visible
    await expect(tcPage.byTestId("domain-selector")).toBeVisible();

    // Domain button shows active state
    const domainBtn = tcPage.byTestId("domain-select-telecom");
    await expect(domainBtn).toHaveAttribute("aria-selected", "true");

    // Telecom view root is visible
    await expect(tcPage.view).toBeVisible();
    await expect(tcPage.banner).toBeVisible();
    await expect(tcPage.banner).toContainText(/Telecom|5G|BSS/i);

    // Plans and provisioning sections rendered
    await expect(tcPage.plansSection).toBeVisible();
    await expect(tcPage.provisioningSection).toBeVisible();
  });

  // -------------------------------------------------------------------
  // 2. Plan Catalog
  // -------------------------------------------------------------------
  test("TC-02: 5G tariff plan catalog loads from backend", async ({ page }) => {
    const tcPage = new TelecomPage(page);
    await tcPage.goto();

    await expect(tcPage.plansList).toBeVisible({ timeout: 10000 });

    // At least one plan card rendered
    const planCards = tcPage.page.locator('[data-testid^="plan-card-"]');
    await expect(planCards.first()).toBeVisible({ timeout: 10000 });

    // Plan cards should contain pricing info
    const firstCard = planCards.first();
    await expect(firstCard).toContainText(/\$/);
  });

  // -------------------------------------------------------------------
  // 3. Plan Selection
  // -------------------------------------------------------------------
  test("TC-03: Selecting a tariff plan updates the active plan indicator", async ({ page }) => {
    const tcPage = new TelecomPage(page);
    await tcPage.goto();

    await expect(tcPage.plansList).toBeVisible({ timeout: 10000 });

    // The page selects the first plan of the built-in catalog.
    const unlimited = tcPage.planCard("PLAN-5G-UNLIMITED");
    const starter = tcPage.planCard("PLAN-PREPAID-STARTER");
    await expect(unlimited).toHaveAttribute("aria-pressed", "true");

    await starter.click();

    await expect(starter).toHaveAttribute("aria-pressed", "true");
    await expect(starter).toHaveClass(/selected-plan/);
    await expect(unlimited).toHaveAttribute("aria-pressed", "false");
  });

  // -------------------------------------------------------------------
  // 4. Subscriber Provisioning – Happy Path
  // -------------------------------------------------------------------
  test("TC-04: Subscriber provisioning creates an active subscriber", async ({ page }) => {
    const tcPage = new TelecomPage(page);
    await tcPage.goto();

    const digits = lineDigits();
    const msisdn = `+1555${digits}`;
    const iccid = `890141032110${digits}`;
    const imsi = `310410${digits}`;

    await tcPage.provisionSubscriber({
      msisdn,
      iccid,
      imsi,
      balance: "75.00",
    });

    // Active subscriber profile confirms provisioning
    await expect(tcPage.activeSubscriberCard).toBeVisible({ timeout: 15000 });
    await expect(tcPage.subscriberMsisdn).toContainText(msisdn);

    // Active subscriber card renders the MSISDN and status
    await expect(tcPage.activeSubscriberCard).toBeVisible({ timeout: 15000 });
    await expect(tcPage.subscriberStatus).toContainText(/ACTIVE/i);
  });

  // -------------------------------------------------------------------
  // 5. Subscriber Balance Display
  // -------------------------------------------------------------------
  test("TC-05: Provisioned subscriber shows balance in subscriber card", async ({ page }) => {
    const tcPage = new TelecomPage(page);
    await tcPage.goto();

    const digits = lineDigits();
    const msisdn = `+1555${digits}`;
    await tcPage.provisionSubscriber({
      msisdn,
      iccid: `890141032120${digits}`,
      imsi: `310410${digits}`,
      balance: "100.00",
    });

    await expect(tcPage.activeSubscriberCard).toBeVisible({ timeout: 10000 });
    await expect(tcPage.subscriberBalance).toHaveText("$100.00");
  });

  // -------------------------------------------------------------------
  // 6. Subscription Lifecycle – Status Transition ACTIVE → SUSPENDED
  // -------------------------------------------------------------------
  test("TC-06: the lifecycle form moves an active line to suspended", async ({ page }) => {
    const tcPage = new TelecomPage(page);
    await tcPage.goto();

    const digits = lineDigits();
    await tcPage.provisionSubscriber({
      msisdn: `+1555${digits}`,
      iccid: `890141032130${digits}`,
      imsi: `310410${digits}`,
      balance: "30.00",
    });
    await expect(tcPage.activeSubscriberCard).toBeVisible({ timeout: 10000 });

    // Transition to SUSPENDED
    await expect(tcPage.cpniLifecycleSection).toBeVisible();
    await tcPage.selectSubStatus.selectOption("SUSPENDED");
    await tcPage.submitTransitionBtn.click();

    await expect(tcPage.successBanner).toContainText("transitioned to status: suspended", { timeout: 10000 });
    await expect(tcPage.subscriberStatus).toHaveText("STATUS: suspended");
    await expect(tcPage.errorBanner).toBeHidden();
  });

  test("TC-06B: the lifecycle form offers only the next statuses, and a cancelled line can be terminated", async ({ page }) => {
    const tcPage = new TelecomPage(page);
    await tcPage.goto();

    const digits = lineDigits();
    await tcPage.provisionSubscriber({
      msisdn: `+1556${digits}`,
      iccid: `890141032131${digits}`,
      imsi: `310411${digits}`,
      balance: "30.00",
    });
    await expect(tcPage.subscriberStatus).toHaveText("STATUS: active", { timeout: 10000 });
    await expect(tcPage.selectSubStatus.getByRole("option")).toHaveText(["SUSPENDED", "BARRED", "CANCELLED"]);

    await tcPage.selectSubStatus.selectOption("CANCELLED");
    await tcPage.submitTransitionBtn.click();
    await expect(tcPage.subscriberStatus).toHaveText("STATUS: cancelled", { timeout: 10000 });
    await expect(tcPage.selectSubStatus.getByRole("option")).toHaveText(["TERMINATED"]);

    await tcPage.submitTransitionBtn.click();
    await expect(tcPage.subscriberStatus).toHaveText("STATUS: terminated", { timeout: 10000 });
    await expect(tcPage.submitTransitionBtn).toBeDisabled();
    await expect(tcPage.errorBanner).toBeHidden();
  });

  // -------------------------------------------------------------------
  // 7. SIM Swap – Happy Path
  // -------------------------------------------------------------------
  test("TC-07: SIM swap successfully swaps ICCID and returns swap result", async ({ page }) => {
    const tcPage = new TelecomPage(page);
    await tcPage.goto();

    const digits = lineDigits();
    const originalMsisdn = `+1555${digits}`;
    const originalIccid = `890141032140${digits}`;

    // Provision first
    await tcPage.provisionSubscriber({
      msisdn: originalMsisdn,
      iccid: originalIccid,
      imsi: `310410${digits}`,
      balance: "50.00",
    });
    await expect(tcPage.activeSubscriberCard).toBeVisible({ timeout: 10000 });

    // Perform SIM swap
    const newIccid = `890141032150${digits}`;
    await tcPage.simSwap({
      msisdn: originalMsisdn,
      newIccid,
      newImsi: `310411${digits}`,
    });

    // Swap result box visible with status
    await expect(tcPage.swapResultBox).toBeVisible({ timeout: 15000 });
    await expect(tcPage.simSwapStatus).toHaveText("STATUS: SWAP_COMPLETED");
    await expect(tcPage.swapResultBox).toContainText("OLD SIM DEACTIVATED");
  });

  // -------------------------------------------------------------------
  // 8. CDR Rating – DATA Usage
  // -------------------------------------------------------------------
  test("TC-08: DATA CDR rating produces a rated fee and updates balance", async ({ page }) => {
    const tcPage = new TelecomPage(page);
    await tcPage.goto();

    // Provision a subscriber first so CDR rating has context
    // 600 MB on a plan with 512 MB included and $0.05 per MB above: 88 x 0.05 = $4.40.
    await tcPage.selectPlan("PLAN-IOT-FLEET");
    const digits = lineDigits();
    await tcPage.provisionSubscriber({
      msisdn: `+1555${digits}`,
      iccid: `890141032160${digits}`,
      imsi: `310412${digits}`,
      balance: "200.00",
    });
    await expect(tcPage.activeSubscriberCard).toBeVisible({ timeout: 10000 });

    // Rate a DATA CDR
    await tcPage.rateCDR({
      callType: "DATA",
      zone: "DOMESTIC",
      destination: "+1-555-019-9999",
      bytes: String(600 * 1024 * 1024),
    });

    await expect(tcPage.cdrResultBox).toBeVisible({ timeout: 15000 });
    await expect(tcPage.cdrId).toBeVisible();
    await expect(tcPage.cdrRatedAmount).toHaveText("$4.40");
    await expect(tcPage.cdrRemainingBalance).toHaveText("$195.60");
  });

  // -------------------------------------------------------------------
  // 9. CDR Rating – VOICE Usage
  // -------------------------------------------------------------------
  test("TC-09: VOICE CDR rating produces rated fee with duration-based billing", async ({ page }) => {
    const tcPage = new TelecomPage(page);
    await tcPage.goto();

    // 3 minutes on a plan without voice minutes at $0.25 per minute.
    await tcPage.selectPlan("PLAN-IOT-FLEET");
    const digits = lineDigits();
    await tcPage.provisionSubscriber({
      msisdn: `+1555${digits}`,
      iccid: `890141032170${digits}`,
      imsi: `310413${digits}`,
      balance: "200.00",
    });
    await expect(tcPage.activeSubscriberCard).toBeVisible({ timeout: 10000 });

    await tcPage.rateCDR({
      callType: "VOICE",
      zone: "DOMESTIC",
      destination: "+1-555-777-8888",
      durationSec: "180",
    });

    await expect(tcPage.cdrResultBox).toBeVisible({ timeout: 15000 });
    await expect(tcPage.cdrRatedAmount).toHaveText("$0.75");
    await expect(tcPage.cdrRemainingBalance).toHaveText("$199.25");
  });

  // -------------------------------------------------------------------
  // 10. DEF-TC-006 CPNI Unmasked PII Leak
  // -------------------------------------------------------------------
  test("TC-10: DEF-TC-006 CPNI unmasked PII leak exposes subscriber details", async ({ page }) => {
    const tcPage = new TelecomPage(page);
    await tcPage.goto();

    const digits = lineDigits();
    await tcPage.provisionSubscriber({
      msisdn: `+1555${digits}`,
      iccid: `890141032180${digits}`,
      imsi: `310414${digits}`,
      balance: "50.00",
    });
    await expect(tcPage.activeSubscriberCard).toBeVisible({ timeout: 10000 });

    // Trigger CPNI inspection with DEF-TC-006 defect
    await expect(tcPage.cpniLifecycleSection).toBeVisible();
    await tcPage.selectCpniDefect.selectOption("DEF-TC-006");
    await tcPage.inspectCpniBtn.click();

    // DEF-TC-006 is a demonstrated sensitive-data exposure, not simply any
    // success state. Assert the exposed-data alert itself.
    await expect(tcPage.cpniLeakAlert).toBeVisible({ timeout: 12000 });
    await expect(tcPage.cpniLeakAlert).toContainText(`310414${digits}`);
  });

  // -------------------------------------------------------------------
  // 11. DEF-TC-001 SIM Swap Race (Twin-SIM)
  // -------------------------------------------------------------------
  test("TC-11: DEF-TC-001 SIM swap race produces duplicate activation warning", async ({ page }) => {
    const tcPage = new TelecomPage(page);
    await tcPage.goto();

    const digits = lineDigits();
    const msisdn = `+1555${digits}`;
    await tcPage.provisionSubscriber({
      msisdn,
      iccid: `890141032190${digits}`,
      imsi: `310415${digits}`,
      balance: "50.00",
    });
    await expect(tcPage.activeSubscriberCard).toBeVisible({ timeout: 10000 });

    // Inject twin-SIM defect during swap
    await tcPage.simSwap({
      msisdn,
      newIccid: `890141032200${digits}`,
      newImsi: `310416${digits}`,
      defect: "DEF-TC-001",
    });

    await expect(tcPage.swapResultBox).toBeVisible({ timeout: 15000 });
    // The defect's own effect: the swap is reported as done while both SIM cards stay active.
    await expect(tcPage.simSwapStatus).toHaveText("STATUS: SWAP_PROCESSED_WITH_RACE");
    await expect(tcPage.swapResultBox).toContainText("TWIN SIM ACTIVE");
    await expect(tcPage.errorBanner).toBeHidden();
  });

  // -------------------------------------------------------------------
  // 12. DEF-TC-002 CDR Overage Miscalculation
  // -------------------------------------------------------------------
  test("TC-12: DEF-TC-002 CDR overage miscalculation bills a whole GB for 2 MB", async ({ page }) => {
    const tcPage = new TelecomPage(page);
    await tcPage.goto();

    // 512 MB included, $0.05 per MB above.
    await tcPage.selectPlan("PLAN-IOT-FLEET");
    const digits = lineDigits();
    await tcPage.provisionSubscriber({
      msisdn: `+1555${digits}`,
      iccid: `890141032210${digits}`,
      imsi: `310417${digits}`,
      balance: "500.00",
    });
    await expect(tcPage.activeSubscriberCard).toBeVisible({ timeout: 10000 });

    // Without the defect 1 MB is inside the included data.
    await tcPage.rateCDR({
      callType: "DATA",
      zone: "DOMESTIC",
      destination: "+1-555-019-9999",
      bytes: String(1024 * 1024),
    });
    await expect(tcPage.cdrRatedAmount).toHaveText("$0.00");

    // Another size than the first record: the same usage again is refused as a duplicate, which proves nothing here.
    await tcPage.rateCDR({
      callType: "DATA",
      zone: "DOMESTIC",
      destination: "+1-555-019-9999",
      bytes: String(2 * 1024 * 1024),
      defect: "DEF-TC-002",
    });

    // The defect's own effect: 2 MB are rounded up to 1 GB and billed at 1024 x 0.05.
    await expect(tcPage.cdrRatedAmount).toHaveText("$51.20");
    await expect(tcPage.cdrRemainingBalance).toHaveText("$448.80");
    await expect(tcPage.errorBanner).toBeHidden();
  });
});
