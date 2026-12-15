import { expect, type Page } from "@playwright/test";
import { EcommercePage } from "../pages/EcommercePage";
import { TelecomPage } from "../pages/TelecomPage";

/**
 * Shared steps for the axe journeys that were missing from
 * key_journeys_a11y.spec.ts (roadmap P3-3): E-Commerce, Telecom and the
 * Run Explorer. Each one stops at the state a real user reaches.
 */

/** The app follows the OS colour scheme; fail fast if the page is not on the theme we mean to scan. */
export async function expectTheme(page: Page, theme: "light" | "dark"): Promise<void> {
  await expect(page.locator("html")).toHaveAttribute("data-theme", theme);
}

export async function openEcommerceCatalog(page: Page): Promise<void> {
  const ecommerce = new EcommercePage(page);
  await ecommerce.goto();
  await ecommerce.catalogSection.waitFor();
  await ecommerce.returnsSection.waitFor();
}

export async function openTelecomPlans(page: Page): Promise<void> {
  const telecom = new TelecomPage(page);
  await telecom.goto();
  await telecom.plansSection.waitFor();
  await telecom.cdrRatingSection.waitFor();
}

export async function openRunExplorer(page: Page): Promise<void> {
  await page.goto("/");
  await page.getByTestId("tab-qa-platform").click();
  await page.getByTestId("qa-subtab-runs").click();
  await page.getByTestId("run-explorer-container").waitFor();
  await page.getByTestId("runs-list-panel").waitFor();
}
