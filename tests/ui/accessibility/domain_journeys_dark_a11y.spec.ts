import { test } from "@playwright/test";
import { expectNoNewA11yViolations } from "../fixtures/accessibility";
import { expectTheme, openEcommerceCatalog, openRunExplorer, openTelecomPlans } from "./a11y_journeys";

// Dark theme, same as key_journeys_a11y.spec.ts. These three journeys were not
// scanned before (roadmap P3-3). light_theme_a11y.spec.ts scans them in light.
test.use({ colorScheme: "dark", reducedMotion: "reduce" });

test.describe("Accessibility: domain journeys, dark theme @a11y", () => {
  test("A11Y-J7: e-commerce catalog and returns", async ({ page }, testInfo) => {
    await openEcommerceCatalog(page);
    await expectTheme(page, "dark");
    await expectNoNewA11yViolations(page, testInfo, "ecommerce-catalog");
  });

  test("A11Y-J8: telecom plans and CDR rating", async ({ page }, testInfo) => {
    await openTelecomPlans(page);
    await expectTheme(page, "dark");
    await expectNoNewA11yViolations(page, testInfo, "telecom-plans");
  });

  test("A11Y-J9: QA Run Explorer", async ({ page }, testInfo) => {
    await openRunExplorer(page);
    await expectTheme(page, "dark");
    await expectNoNewA11yViolations(page, testInfo, "run-explorer");
  });
});
