import { expect, test, type Page } from "@playwright/test";
import { expectNoNewA11yViolations } from "./fixtures/accessibility";
import { FlightBookingPage } from "./pages/FlightBookingPage";

/**
 * Start here panel (gap review M15): a first-time visitor learns what the site
 * is and who built it, gets a short tour of the main areas and a link to the
 * source code. Dismiss is remembered; the footer's "Start here" button brings
 * the panel back.
 *
 * Each test runs in a fresh browser context, so every test is a first visit.
 * Read-only journey: it saves nothing on the backend, so it runs in parallel
 * with any test and on the read-only public demo.
 */
const REPO_URL = "https://github.com/madhurprayag1-cpu/qa-intelligence-hub";

function startPanel(page: Page) {
  return page.getByRole("region", { name: "Start here" });
}

async function openHome(page: Page) {
  const booking = new FlightBookingPage(page);
  await booking.goto();
  await expect(startPanel(page)).toBeVisible();
}

test.describe("Start here panel", () => {
  test("START-01: a first visit explains what the site is and who built it", async ({ page }) => {
    await openHome(page);
    const panel = startPanel(page);

    await expect(panel.getByRole("heading", { name: "Start here" })).toBeVisible();
    await expect(page.getByTestId("intro-panel-about")).toContainText("QA Intelligence Hub is a QA portfolio");
    await expect(page.getByTestId("intro-panel-about")).toContainText("five demo domains");
    await expect(page.getByTestId("intro-panel-author")).toHaveText("Built by Madhur Prayag.");

    const tour = panel.getByRole("list", { name: "Quick tour" });
    await expect(tour.getByRole("listitem")).toHaveCount(5);
    for (const action of [
      "Open flight search",
      "Open booking tracker",
      "Open Healthcare demo",
      "Open QA overview",
      "Open Test Explorer",
    ]) {
      await expect(tour.getByRole("button", { name: action })).toBeVisible();
    }
    // The landing page is the first tour stop.
    await expect(tour.getByRole("button", { name: "Open flight search" })).toHaveAttribute("aria-current", "step");
  });

  test("START-02: the GitHub link points to the repository and opens in a new tab", async ({ page }) => {
    await openHome(page);

    const link = startPanel(page).getByRole("link", { name: /GitHub repository/ });
    await expect(link).toHaveAttribute("href", REPO_URL);
    await expect(link).toHaveAttribute("target", "_blank");
    await expect(link).toHaveAttribute("rel", /noopener/);
  });

  test("START-03: the tour buttons open each main area", async ({ page }) => {
    await openHome(page);
    const panel = startPanel(page);

    await panel.getByRole("button", { name: "Open booking tracker" }).click();
    await expect(page.getByTestId("tab-manage")).toHaveAttribute("aria-selected", "true");
    await expect(page.getByTestId("lookup-input")).toBeVisible();

    await panel.getByRole("button", { name: "Open Healthcare demo" }).click();
    await expect(page.getByTestId("domain-select-healthcare")).toHaveAttribute("aria-selected", "true");
    await expect(page.getByTestId("healthcare-view")).toBeVisible();

    await panel.getByRole("button", { name: "Open QA overview" }).click();
    await expect(page.getByTestId("tab-qa-platform")).toHaveAttribute("aria-selected", "true");
    await expect(page.getByTestId("qa-subtab-overview")).toHaveClass(/active/);

    await panel.getByRole("button", { name: "Open Test Explorer" }).click();
    await expect(page.getByTestId("qa-subtab-tests")).toHaveClass(/active/);
    await expect(page).toHaveURL(/[?&]subtab=tests/);

    await panel.getByRole("button", { name: "Open flight search" }).click();
    await expect(page.getByTestId("domain-select-airline")).toHaveAttribute("aria-selected", "true");
    await expect(page.getByTestId("tab-flights")).toHaveAttribute("aria-selected", "true");
    await expect(page.getByTestId("search-flights-btn")).toBeVisible();
  });

  for (const viewport of [
    { width: 1280, height: 800 },
    { width: 360, height: 740 },
  ]) {
    test(`START-06: each tour step brings its panel into view and focuses the heading (${viewport.width}px)`, async ({
      page,
    }) => {
      await page.setViewportSize(viewport);
      // The public demo runs read-only: the tour must work there too.
      await page.route("**/health", async (route) => {
        const response = await route.fetch();
        await route.fulfill({ response, json: { ...(await response.json()), public_demo_read_only: true } });
      });
      await openHome(page);
      await expect(page.getByTestId("readonly-demo-banner")).toBeVisible();
      const panel = startPanel(page);
      await expect(panel).not.toContainText("book and pay");

      for (const action of [
        "Open flight search",
        "Open booking tracker",
        "Open Healthcare demo",
        "Open QA overview",
        "Open Test Explorer",
      ]) {
        await panel.getByRole("button", { name: action }).click();
        const heading = page.locator("#main-tabpanel").locator("h2:focus, h3:focus");
        await expect(heading, action).toHaveCount(1);
        await expect(heading, action).toBeInViewport({ ratio: 1 });
        // Nothing (such as the sticky header) covers it.
        const covered = await heading.evaluate((element) => {
          const box = element.getBoundingClientRect();
          const top = document.elementFromPoint(box.x + 5, box.y + box.height / 2);
          return top !== element && !element.contains(top);
        });
        expect(covered, `${action}: heading covered`).toBe(false);
      }
    });
  }

  test("START-07: the skip link moves past the header", async ({ page }) => {
    await openHome(page);
    const skip = page.getByRole("link", { name: "Skip to main content" });
    await expect(skip).not.toBeInViewport();

    await skip.focus();
    await expect(skip).toBeInViewport({ ratio: 1 });
    await page.keyboard.press("Enter");

    await expect(page.getByRole("main")).toBeFocused();
    await page.keyboard.press("Tab");
    await expect(page.getByTestId("intro-panel-dismiss")).toBeFocused();
  });

  test("START-04: dismiss is remembered and the footer button reopens the panel", async ({ page }, testInfo) => {
    await openHome(page);
    const reopen = page.getByTestId("start-here-open");

    const dismiss = startPanel(page).getByRole("button", { name: "Dismiss the start here panel" });
    // Start from a specified top-of-page viewport; a mobile click can otherwise
    // scroll an off-screen action into view before the handler runs.
    await page.evaluate(() => window.scrollTo({ top: 0, behavior: "instant" }));
    await expect.poll(() => page.evaluate(() => window.scrollY)).toBe(0);
    await expect(page.getByRole("banner")).toBeInViewport();
    await expect(dismiss).toBeInViewport({ ratio: 1 });
    // Diagnostics only on the failing browser. Do not change the action,
    // expectations, retry count or timeout. Record bounded numeric geometry
    // and known DOM IDs, never page content, storage or network payloads.
    const diagnostic = testInfo.project.name === "mobile-chrome"
      ? await page.evaluateHandle(() => {
          const timeline: Record<string, unknown>[] = [];
          const started = performance.now();
          const viewport = window.visualViewport;
          const originalScrollTo = window.scrollTo.bind(window);
          let frame = 0;
          let frameCount = 0;
          const round = (n: number) => Math.round(n * 100) / 100;
          const identify = (target: EventTarget | null) => {
            if (!(target instanceof Element)) return null;
            return {
              tag: target.tagName,
              id: target.id && /^[A-Za-z0-9_-]{1,80}$/.test(target.id) ? target.id : null,
              dismiss: target.matches('[data-testid="intro-panel-dismiss"]'),
            };
          };
          const rect = (selector: string) => {
            const element = document.querySelector(selector);
            if (!element) return null;
            const box = element.getBoundingClientRect();
            return [box.x, box.y, box.width, box.height].map(round);
          };
          function mark(event: string, detail?: unknown) {
            if (timeline.length >= 96) return;
            timeline.push({
              ms: round(performance.now() - started),
              event,
              detail,
              scroll: [window.scrollX, window.scrollY].map(round),
              scrollingTop: document.scrollingElement?.scrollTop ?? null,
              scrollHeight: document.scrollingElement?.scrollHeight ?? null,
              inner: [window.innerWidth, window.innerHeight],
              visual: viewport
                ? [viewport.offsetLeft, viewport.offsetTop, viewport.pageLeft, viewport.pageTop,
                   viewport.width, viewport.height, viewport.scale].map(round)
                : null,
              banner: rect(".app-header"),
              main: rect("main"),
              dismiss: rect('[data-testid="intro-panel-dismiss"]'),
              active: identify(document.activeElement),
              flights: document.querySelectorAll('[data-testid^="flight-card-"]').length,
            });
          }
          function capture(event: Event) {
            mark(event.type + ":capture", identify(event.target));
            if (event.type === "click" && event.target instanceof Element &&
                event.target.closest('[data-testid="intro-panel-dismiss"]')) {
              const tick = () => {
                mark("raf-" + (++frameCount));
                if (frameCount < 5) frame = window.requestAnimationFrame(tick);
              };
              frame = window.requestAnimationFrame(tick);
            }
          }
          const events = ["pointerdown", "pointerup", "touchstart", "touchend", "mousedown", "mouseup",
            "click", "focusin", "focusout", "scroll", "resize"] as const;
          for (const event of events) window.addEventListener(event, capture, { capture: true, passive: true });
          const afterClick = (event: MouseEvent) => mark("click:bubble", identify(event.target));
          document.addEventListener("click", afterClick, { passive: true });
          const visualEvent = (event: Event) => mark("visual:" + event.type);
          viewport?.addEventListener("scroll", visualEvent, { passive: true });
          viewport?.addEventListener("resize", visualEvent, { passive: true });
          const observer = new MutationObserver(() => {
            if (!document.querySelector("#intro-panel")) {
              mark("panel-removed");
              observer.disconnect();
            }
          });
          observer.observe(document.body, { childList: true, subtree: true });
          // Log JS-requested scroll coordinates, preserving the native call and
          // return value. Browser-internal scrolling is captured by events.
          window.scrollTo = ((...args: unknown[]) => {
            const first = args[0];
            const requested = typeof first === "number"
              ? [first, typeof args[1] === "number" ? args[1] : null]
              : first && typeof first === "object"
                ? ["left" in first && typeof first.left === "number" ? first.left : null,
                   "top" in first && typeof first.top === "number" ? first.top : null]
                : null;
            mark("scrollTo:before", requested);
            Reflect.apply(originalScrollTo, window, args);
            mark("scrollTo:after");
          }) as typeof window.scrollTo;
          mark("before-click");
          return {
            mark,
            finish() {
              if (frame) window.cancelAnimationFrame(frame);
              observer.disconnect();
              for (const event of events) window.removeEventListener(event, capture, true);
              document.removeEventListener("click", afterClick);
              viewport?.removeEventListener("scroll", visualEvent);
              viewport?.removeEventListener("resize", visualEvent);
              window.scrollTo = originalScrollTo;
              return timeline;
            },
          };
        })
      : null;
    let originalFailure = false;
    try {
      await dismiss.click();
      if (diagnostic) await diagnostic.evaluate((trace) => trace.mark("click-returned"));
      await expect(startPanel(page)).toBeHidden();
      // Focus is not lost with the panel: it lands on the page content, still at the top.
      await expect(page.getByRole("main")).toBeFocused();
      if (diagnostic) await diagnostic.evaluate((trace) => trace.mark("main-focused"));
      await expect(page.getByRole("banner")).toBeInViewport();
    } catch (error) {
      originalFailure = true;
      throw error;
    } finally {
      if (diagnostic) {
        try {
          const timeline = await diagnostic.evaluate((trace, failed) => {
            trace.mark(failed ? "failure" : "success");
            return trace.finish();
          }, originalFailure);
          // Log a compact numeric trace for native CI diagnosis, including
          // successful retry samples for comparison. Bounded at 96 snapshots.
          const data = JSON.stringify(timeline);
          console.log("START-04 viewport diagnostics:", data);
          if (originalFailure) {
            await testInfo.attach("start04-viewport-diagnostics", {
              body: data, contentType: "application/json",
            });
          }
        } catch {
          // Preserve the actual assertion failure if the page closed or the
          // test deadline elapsed before diagnostics could be collected.
          console.log("START-04 viewport diagnostics unavailable");
        }
        await diagnostic.dispose().catch(() => undefined);
      }
    }

    await page.reload();
    await expect(page.getByTestId("health-status-pill")).toBeVisible();
    await expect(startPanel(page)).toBeHidden();

    await reopen.click();
    await expect(startPanel(page)).toBeVisible();
    await expect(startPanel(page).getByRole("heading", { name: "Start here" })).toBeFocused();

    // Reopening clears the remembered dismiss, so it shows again after a reload.
    await page.reload();
    await expect(startPanel(page)).toBeVisible();
  });

  test("START-05: the panel is reachable and usable with the keyboard only", async ({ page }) => {
    await openHome(page);
    const dismiss = page.getByTestId("intro-panel-dismiss");

    await dismiss.focus();
    await page.keyboard.press("Tab");
    await expect(page.getByTestId("intro-tour-go-flights")).toBeFocused();
    await page.keyboard.press("Tab");
    await expect(page.getByTestId("intro-tour-go-manage")).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(page.getByTestId("tab-manage")).toHaveAttribute("aria-selected", "true");
    // The tour moves the focus to the opened view's heading as soon as the view's code has loaded.
    await expect(page.locator("#main-tabpanel").locator("h2:focus, h3:focus")).toHaveCount(1);

    await dismiss.focus();
    await page.keyboard.press("Enter");
    await expect(startPanel(page)).toBeHidden();
    await expect(page.getByRole("main")).toBeFocused();
    await page.getByTestId("start-here-open").focus();
    await page.keyboard.press("Enter");
    await expect(startPanel(page)).toBeVisible();
  });
});

for (const colorScheme of ["light", "dark"] as const) {
  test.describe(`Start here panel accessibility, ${colorScheme} theme @a11y`, () => {
    test.use({ colorScheme, reducedMotion: "reduce" });

    test(`START-A11Y-${colorScheme}: the panel has no axe violations`, async ({ page }, testInfo) => {
      await openHome(page);
      await expect(page.locator("html")).toHaveAttribute("data-theme", colorScheme);
      await expectNoNewA11yViolations(page, testInfo, `${colorScheme}-start-here-panel`, {
        include: '[data-testid="intro-panel"]',
      });
    });
  });
}
