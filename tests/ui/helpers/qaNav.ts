import type { Page } from "@playwright/test";

/** The dropdown each QA sub-tab lives in (mirrors QaSubNav). */
export const QA_MENU_OF: Record<string, string> = {
  overview: "start",
  flow: "start",
  tests: "results",
  runs: "results",
  catalog: "results",
  defects: "results",
  gate: "quality",
  value: "quality",
  engineering: "quality",
  ai: "ai",
  runner: "ai",
  "self-heal": "ai",
};

/** Opens the dropdown that holds a QA sub-tab, when it is closed, and returns that sub-tab's button. */
export async function showQaSubTab(page: Page, subTab: string) {
  const item = page.getByTestId(`qa-subtab-${subTab}`);
  if (!(await item.isVisible())) {
    const menu = QA_MENU_OF[subTab];
    if (!menu) throw new Error(`Unknown QA sub-tab: ${subTab}`);
    await page.getByTestId(`qa-menu-${menu}`).click();
  }
  return item;
}

/** Opens a QA sub-tab through its dropdown. */
export async function openQaSubTab(page: Page, subTab: string) {
  await (await showQaSubTab(page, subTab)).click();
}

/** Opens an airline view ("flights" or "manage") through the View dropdown. */
export async function openAirlineView(page: Page, view: "flights" | "manage") {
  const item = page.getByTestId(`tab-${view}`);
  if (!(await item.isVisible())) await page.getByTestId("airline-view-menu").click();
  await item.click();
}
