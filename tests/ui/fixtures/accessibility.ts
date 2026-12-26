import AxeBuilder from "@axe-core/playwright";
import { expect, type Page, type TestInfo } from "@playwright/test";
import knownViolations from "./a11y-known-violations.json";

/**
 * Accessibility scanning helpers (axe-core).
 *
 * Policy (see docs/GOVERNANCE.md, "UI parallelism, accessibility and visual
 * regression"):
 *   - Scan against WCAG 2.0, 2.1 and 2.2 level A and AA rules.
 *   - Every violation fails the test unless it is recorded in
 *     a11y-known-violations.json for that journey. Recorded entries are real,
 *     open accessibility defects, not exemptions: each one names its defect ID.
 *   - The known list is a ratchet. A recorded rule that no longer fires also
 *     fails the test, so a fixed defect must be removed from the list and can
 *     never silently come back.
 */
export const WCAG_TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"];

type KnownViolation = { journey: string; rule: string; defect: string; note: string };

const KNOWN: KnownViolation[] = knownViolations.violations;

export function knownRulesFor(journey: string): string[] {
  return KNOWN.filter((v) => v.journey === journey).map((v) => v.rule).sort();
}

/** Wait until no CSS animation or transition is running (bounded, so a looping spinner can't hang the test). */
export async function waitForSettledStyles(page: Page, timeoutMs = 3000): Promise<void> {
  await page
    .waitForFunction(
      () =>
        document
          .getAnimations()
          .every((a) => a.playState !== "running" || a.effect?.getTiming().iterations === Infinity),
      undefined,
      { timeout: timeoutMs },
    )
    .catch(() => undefined);
}

export async function expectNoNewA11yViolations(
  page: Page,
  testInfo: TestInfo,
  journey: string,
  options: { include?: string } = {},
): Promise<void> {
  // Scan a settled page: colour contrast measured halfway through a CSS
  // transition or fade-in (e.g. right after a theme or tab change) reports
  // colours no user ever sees, which made the scan flaky.
  await waitForSettledStyles(page);
  let builder = new AxeBuilder({ page }).withTags(WCAG_TAGS);
  if (options.include) builder = builder.include(options.include);
  const results = await builder.analyze();

  // Keep the full axe report with the test result for triage.
  await testInfo.attach(`axe-${journey}.json`, {
    body: JSON.stringify(results.violations, null, 2),
    contentType: "application/json",
  });

  const found = [...new Set(results.violations.map((v) => v.id))].sort();
  const known = knownRulesFor(journey);
  const summary = results.violations.map(
    (v) => `${v.id} (${v.impact}, ${v.nodes.length} node(s)): ${v.nodes.slice(0, 3).map((n) => n.target.join(" ")).join(" | ")}`,
  );

  const unexpected = found.filter((rule) => !known.includes(rule));
  expect(unexpected, `New accessibility violations on "${journey}":\n${summary.join("\n")}`).toEqual([]);

  const fixed = known.filter((rule) => !found.includes(rule));
  expect(
    fixed,
    `Known violations no longer found on "${journey}". Remove them from tests/ui/fixtures/a11y-known-violations.json.`,
  ).toEqual([]);
}
