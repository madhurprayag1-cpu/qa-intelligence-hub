import { expect, Locator, Page, test } from "@playwright/test";
import { FlightBookingPage } from "./pages/FlightBookingPage";

/*
 * TEMPORARY diagnostic for card XB2 (W22b). Not for merge.
 * Measures where the time goes when the payment method is switched, and
 * compares variants in the same page: reduced motion, no header blur, no card
 * transition, Start here panel dismissed, keyboard instead of pointer.
 * Prints one JSON line per measurement with the prefix XB2DIAG.
 */

type Method = { label: string; detail: string };
const METHODS: Method[] = [
  { label: "Credit Card", detail: "card-payment-fields" },
  { label: "Credit Card (3DS)", detail: "3ds-challenge-box" },
  { label: "Debit Card", detail: "card-payment-fields" },
  { label: "UPI", detail: "payment-upi-id" },
  { label: "Digital Wallet", detail: "payment-wallet-provider" },
  { label: "Easy Pay", detail: "payment-easy-phone" },
  { label: "Cash", detail: "payment-cash-confirm" },
];

async function startFrames(page: Page) {
  await page.evaluate(() => {
    const w = window as unknown as { __xb2: { frames: number[]; clicks: number[]; run: boolean } };
    w.__xb2 = { frames: [], clicks: [], run: true };
    const tick = (t: number) => {
      w.__xb2.frames.push(t);
      if (w.__xb2.run) requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
    document.addEventListener("click", () => w.__xb2.clicks.push(performance.now()), { capture: true });
  });
}

async function stopFrames(page: Page) {
  return page.evaluate(() => {
    const w = window as unknown as { __xb2: { frames: number[]; clicks: number[]; run: boolean } };
    w.__xb2.run = false;
    const f = w.__xb2.frames;
    const d: number[] = [];
    for (let i = 1; i < f.length; i++) d.push(f[i] - f[i - 1]);
    const s = [...d].sort((a, b) => a - b);
    const q = (p: number) => (s.length ? Math.round(s[Math.min(s.length - 1, Math.floor(p * s.length))]) : -1);
    // Time from each click event to the 2nd frame after it (render + paint of the switch).
    const afterClick = w.__xb2.clicks.map((c) => {
      const next = f.filter((t) => t > c);
      return next.length > 1 ? Math.round(next[1] - c) : -1;
    });
    return {
      frames: f.length,
      spanMs: f.length > 1 ? Math.round(f[f.length - 1] - f[0]) : 0,
      p50: q(0.5),
      p95: q(0.95),
      max: s.length ? Math.round(s[s.length - 1]) : -1,
      over50: d.filter((x) => x > 50).length,
      over200: d.filter((x) => x > 200).length,
      clickTo2ndFrame: afterClick,
      animations: document.getAnimations().map((a) => `${(a as CSSAnimation).animationName ?? (a as CSSTransition).transitionProperty ?? "?"}:${a.playState}`),
    };
  });
}

async function boxOf(locator: Locator) {
  const b = await locator.boundingBox();
  return b ? [Math.round(b.x), Math.round(b.y), Math.round(b.width), Math.round(b.height)] : null;
}

test.describe("XB2 diagnostic (temporary)", () => {
  test("XB2-DIAG payment method switching timing", async ({ page }, testInfo) => {
    test.setTimeout(300_000);
    const project = testInfo.project.name;
    const log = (o: Record<string, unknown>) => console.log(`XB2DIAG ${JSON.stringify({ project, ...o })}`);
    const timed = async (step: string, fn: () => Promise<unknown>) => {
      const s = Date.now();
      await fn();
      log({ step, ms: Date.now() - s });
    };

    const booking = new FlightBookingPage(page);
    await timed("goto", () => booking.goto());
    await timed("search", () => booking.searchFlights("ATH", "SKG"));
    await timed("select", () => booking.selectFirstAvailableFlight());
    await timed("book", () => booking.enterPassengerDetails("Payment Diag QA", `xb2.diag.${Date.now()}@synthetic.qahub.io`, 1));

    log({
      info: await page.evaluate(() => ({
        nodes: document.getElementsByTagName("*").length,
        docH: document.documentElement.scrollHeight,
        vw: innerWidth,
        vh: innerHeight,
        scrollY: Math.round(scrollY),
        dpr: devicePixelRatio,
        intro: !!document.querySelector('[data-testid="intro-panel"]'),
        headerH: Math.round(document.querySelector(".app-header")?.getBoundingClientRect().height ?? -1),
        ua: navigator.userAgent,
      })),
    });

    await startFrames(page);
    await page.waitForTimeout(1500); // diagnostic only: idle frame sample
    log({ phase: "idle", ...(await stopFrames(page)) });

    const pointerLoop = async (variant: string) => {
      await startFrames(page);
      const clicks: Record<string, unknown>[] = [];
      const s = Date.now();
      for (const m of METHODS) {
        const target = page.getByText(m.label, { exact: true });
        const before = await boxOf(target);
        const sy0 = await page.evaluate(() => Math.round(scrollY));
        const c0 = Date.now();
        await target.click();
        const c1 = Date.now();
        await expect(page.getByTestId(m.detail)).toBeVisible();
        const c2 = Date.now();
        clicks.push({ m: m.label, clickMs: c1 - c0, visMs: c2 - c1, box: before, sy0, sy1: await page.evaluate(() => Math.round(scrollY)) });
      }
      const total = Date.now() - s;
      log({ variant, totalMs: total, clicks, frames: await stopFrames(page) });
    };

    const keyboardLoop = async (variant: string) => {
      await startFrames(page);
      const s = Date.now();
      const per: number[] = [];
      for (const m of METHODS) {
        const card = page.getByRole("radio").filter({ has: page.getByText(m.label, { exact: true }) });
        const c0 = Date.now();
        await card.press(" ");
        await expect(page.getByTestId(m.detail)).toBeVisible();
        per.push(Date.now() - c0);
      }
      log({ variant, totalMs: Date.now() - s, per, frames: await stopFrames(page) });
    };

    await pointerLoop("V0-baseline");
    await keyboardLoop("V1-keyboard");
    await page.emulateMedia({ reducedMotion: "reduce" });
    await pointerLoop("V2-reduced-motion");
    await page.emulateMedia({ reducedMotion: "no-preference" });
    await pointerLoop("V3-baseline-again");

    const noBlur = await page.addStyleTag({
      content: ".app-header{backdrop-filter:none !important;-webkit-backdrop-filter:none !important}",
    });
    await pointerLoop("V4-no-header-blur");
    await noBlur.evaluate((el) => (el as Element).remove());

    const noCardTransition = await page.addStyleTag({
      content: ".payment-method-card{transition:none !important;box-shadow:none !important}",
    });
    await pointerLoop("V5-no-card-transition-shadow");
    await noCardTransition.evaluate((el) => (el as Element).remove());

    const noSticky = await page.addStyleTag({ content: ".app-header{position:static !important}" });
    await pointerLoop("V6-header-not-sticky");
    await noSticky.evaluate((el) => (el as Element).remove());

    const dismiss = page.getByTestId("intro-panel-dismiss");
    if (await dismiss.count()) {
      await dismiss.click();
      await pointerLoop("V7-start-here-dismissed");
    }
    await pointerLoop("V8-baseline-end");
  });
});
