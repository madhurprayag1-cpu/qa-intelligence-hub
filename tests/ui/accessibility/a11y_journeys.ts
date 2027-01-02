import { expect, type Page } from "@playwright/test";
import { EcommercePage } from "../pages/EcommercePage";
import { TelecomPage } from "../pages/TelecomPage";
import { openQaSubTab } from "../helpers/qaNav";

/**
 * Shared steps for the axe journeys that were missing from
 * key_journeys_a11y.spec.ts (roadmap P3-3): E-Commerce, Telecom and the
 * Run Explorer. Each one stops at the state a real user reaches.
 */

/** The app follows the OS colour scheme; fail fast if the page is not on the theme we mean to scan. */
export async function expectTheme(page: Page, theme: "light" | "dark"): Promise<void> {
  await expect(page.locator("html")).toHaveAttribute("data-theme", theme);
}

/** One view of the app: its address and the content (not a panel or a button around it) that shows its data has arrived. */
export type AppView = { name: string; url: string; ready: string[] };

export const ALL_VIEWS: AppView[] = [
  { name: "flights", url: "/", ready: ['[data-testid^="flight-card-"]', "#origin-select:has(option)"] },
  { name: "booking tracker", url: "/?tab=manage", ready: ['[data-testid="lookup-input"]'] },
  { name: "healthcare", url: "/?domain=healthcare", ready: ['[data-testid="select-practitioner"]:has(option)'] },
  { name: "fintech", url: "/?domain=fintech", ready: ['[data-testid^="account-card-"]'] },
  { name: "ecommerce", url: "/?domain=ecommerce", ready: ['[data-testid^="product-card-"]'] },
  { name: "telecom", url: "/?domain=telecom", ready: ['[data-testid^="plan-card-"]'] },
  { name: "QA overview", url: "/?tab=qa-platform&subtab=overview", ready: [".qpv-overview-grid"] },
  { name: "QA tests", url: "/?tab=qa-platform&subtab=tests", ready: ['[data-testid^="test-row-"]'] },
  { name: "QA runs", url: "/?tab=qa-platform&subtab=runs", ready: ['[data-testid^="view-run-evidence-"]'] },
  { name: "QA defects", url: "/?tab=qa-platform&subtab=defects", ready: ['[data-testid^="defect-card-"]'] },
  { name: "QA ai", url: "/?tab=qa-platform&subtab=ai", ready: ['[data-testid="rag-query-btn"]', '[data-testid="llm-eval-panel"]'] },
  { name: "QA gate", url: "/?tab=qa-platform&subtab=gate", ready: ['[data-testid="evaluate-gate-btn"]'] },
  { name: "QA runner", url: "/?tab=qa-platform&subtab=runner", ready: ["#test-runner-layer:has(option + option)", ".qpv-impact-panel"] },
  { name: "QA self-heal", url: "/?tab=qa-platform&subtab=self-heal", ready: ['[data-testid="heal-selector-btn"]'] },
  { name: "QA catalog", url: "/?tab=qa-platform&subtab=catalog", ready: [".qpv-catalog-table-wrap .qpv-table-row"] },
  { name: "QA value", url: "/?tab=qa-platform&subtab=value", ready: ['[data-testid^="qa-value-section-"]'] },
  { name: "QA engineering", url: "/?tab=qa-platform&subtab=engineering", ready: ['[data-testid="engineering-overview"]'] },
  { name: "page not found", url: "/no-such-page", ready: ["h1"] },
];

/** Text that stands in for data on its way: "Loading plans…", "Connecting...", "AI: checking...", or a lone "…" in place of a number. */
const PENDING_TEXT = /\b(loading|checking|connecting|calculating)\b[^.…]*(…|\.\.\.)|(^|[\s(])…([\s)]|$)/i;

/** Waits until no part of the page is marked busy or shows a placeholder for data on its way. */
async function waitUntilLoaded(page: Page): Promise<void> {
  await expect(page.locator('[aria-busy="true"]').or(page.getByText(PENDING_TEXT))).toHaveCount(0);
}

/** Opens a view and waits until its own data is on screen and nothing is loading. */
export async function openView(page: Page, view: AppView): Promise<void> {
  await page.goto(view.url);
  for (const content of view.ready) await page.locator(content).first().waitFor();
  await waitUntilLoaded(page);
}

export async function openEcommerceCatalog(page: Page): Promise<void> {
  const ecommerce = new EcommercePage(page);
  await ecommerce.goto();
  await ecommerce.productList.getByTestId(/^product-card-/).first().waitFor();
  await ecommerce.returnsSection.waitFor();
  await waitUntilLoaded(page);
}

export async function openTelecomPlans(page: Page): Promise<void> {
  const telecom = new TelecomPage(page);
  await telecom.goto();
  await telecom.plansSection.getByTestId(/^plan-card-/).first().waitFor();
  await telecom.cdrRatingSection.waitFor();
  await waitUntilLoaded(page);
}

export async function openRunExplorer(page: Page, evidenceTimeout?: number): Promise<void> {
  await page.goto("/");
  await page.getByTestId("tab-qa-platform").click();
  await openQaSubTab(page, "runs");
  await page.getByTestId("run-explorer-container").waitFor();
  await page.getByTestId("runs-list-panel").waitFor();
  await page.getByTestId(/^view-run-evidence-/).first().waitFor({ timeout: evidenceTimeout });
  await waitUntilLoaded(page);
}
