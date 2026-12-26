import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { expectNoNewA11yViolations, WCAG_TAGS } from "../fixtures/accessibility";
import { ALL_VIEWS, expectTheme, openView } from "./a11y_journeys";

/** Visible form fields that are under 24px high, by test id or id. */
async function smallFields(page: Page): Promise<string[]> {
  return page.locator("main").locator("input, select, textarea").evaluateAll((fields) =>
    fields
      .filter((field) => field.getClientRects().length > 0 && field.getBoundingClientRect().height < 24)
      .map((field) => (field as HTMLElement).dataset.testid ?? field.id),
  );
}

/**
 * Every view of the app as it opens, scanned with axe-core (WCAG 2.0, 2.1 and
 * 2.2, levels A and AA) on a phone and a desktop width, in both themes.
 * Deeper states of the key journeys are scanned in key_journeys_a11y.spec.ts
 * and light_theme_a11y.spec.ts.
 */
for (const theme of ["dark", "light"] as const) {
  for (const width of [360, 1280]) {
    test.describe(`Accessibility: every view, ${theme} theme at ${width}px @a11y`, () => {
      test.use({ colorScheme: theme, reducedMotion: "reduce", viewport: { width, height: 900 } });

      for (const view of ALL_VIEWS) {
        test(`A11Y-ALL: ${view.name}, ${theme}, ${width}px`, async ({ page }, testInfo) => {
          await openView(page, view);
          await expectTheme(page, theme);
          await expectNoNewA11yViolations(page, testInfo, `all-${theme}-${width}-${view.name}`);
          // axe accepts a small field with free space around it; the app's own fields are all large enough.
          expect(await smallFields(page), "fields under 24px high").toEqual([]);
        });
      }
    });
  }
}

test("A11Y-TAGS: the scan includes the WCAG 2.2 target size rule @a11y", async ({ page }) => {
  await page.setContent(`
    <html lang="en"><head><title>Small targets</title></head><body><main>
      <button style="width: 12px; height: 12px; padding: 0" aria-label="One"></button><button
        style="width: 12px; height: 12px; padding: 0" aria-label="Two"></button>
    </main></body></html>`);
  const { violations } = await new AxeBuilder({ page }).withTags(WCAG_TAGS).analyze();
  expect(violations.map((violation) => violation.id)).toContain("target-size");
});
