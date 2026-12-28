import { expect, test } from "@playwright/test";
import { FlightBookingPage } from "../pages/FlightBookingPage";

/**
 * WCAG 2.2.2 Pause, Stop, Hide: moving or blinking content that starts by
 * itself and lasts more than 5 seconds needs a way to stop it. The sticky
 * header is on screen all the time, so nothing in it may animate forever.
 * The status dots, then in the header and now in the footer, used an endless pulse; besides the WCAG issue it
 * kept the blurred sticky header repainting on every frame (suspected cause
 * of the slow WebKit actions in nightly run 49825107893).
 */
test.describe("Motion in the header and footer @a11y", () => {
  test("A11Y-MOTION-01: no header or footer animation runs forever", async ({ page }) => {
    const booking = new FlightBookingPage(page);
    await booking.goto();
    await expect(page.getByTestId("ai-provider-pill")).toBeVisible();

    // Computed styles, not running animations: a finished animation leaves
    // getAnimations(), so a timing-based check could pass or fail by speed.
    const endless = await page.locator(".app-header, .app-footer").evaluateAll((bars) =>
      bars
        .flatMap((bar) => [bar, ...bar.querySelectorAll("*")])
        .filter((element) => {
          const style = getComputedStyle(element);
          return style.animationName !== "none" && style.animationIterationCount.includes("infinite");
        })
        .map((element) => `${element.tagName.toLowerCase()}.${[...element.classList].join(".")}`),
    );
    expect(endless, "header or footer elements with an endless animation").toEqual([]);

    // The status dot still pulses, a fixed number of times.
    const dot = page.getByTestId("health-status-pill").locator(".status-dot.online");
    await expect(dot).toHaveCSS("animation-name", "pulseGlow");
    await expect(dot).toHaveCSS("animation-iteration-count", "2");
  });
});
