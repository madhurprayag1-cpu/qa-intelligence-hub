import type { Locator } from "@playwright/test";

/** Wait for the running animations inside an element to end. Endless ones (spinners) are left out. */
export async function waitForAnimationsToEnd(element: Locator): Promise<void> {
  await element.evaluate(async (root) => {
    const ending = root
      .getAnimations({ subtree: true })
      .filter((animation) => animation.effect?.getComputedTiming().endTime !== Infinity);
    await Promise.allSettled(ending.map((animation) => animation.finished));
  });
}
