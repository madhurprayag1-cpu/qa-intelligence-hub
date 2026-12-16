import type { Page } from "@playwright/test";

/**
 * localStorage key the app sets when the Start here panel is dismissed
 * (INTRO_DISMISSED_KEY in frontend/src/components/startHere.ts).
 */
export const INTRO_DISMISSED_KEY = "qa_hub_intro_dismissed";

/**
 * Open the app as a returning visitor: the first-visit Start here panel stays
 * closed, as it does for anyone who dismissed it before.
 *
 * For specs that test something other than onboarding. Since #250 the panel
 * (with its tour) fills most of a 720px-high first screen, so with it open
 * every step of a long booking journey happens far down the page. In WebKit
 * the payment-method switches took about twice as long per switch as on the
 * last green nightly (run 49825107893 vs 49677737842).
 * The panel itself is covered by start_page.spec.ts, mobile_layout.spec.ts,
 * screenshots.spec.ts and the accessibility specs, which keep it open.
 */
export async function asReturningVisitor(page: Page): Promise<void> {
  await page.addInitScript((key) => {
    try {
      window.localStorage.setItem(key, "1");
    } catch {
      // Storage blocked: the panel shows, the journey still works.
    }
  }, INTRO_DISMISSED_KEY);
}
