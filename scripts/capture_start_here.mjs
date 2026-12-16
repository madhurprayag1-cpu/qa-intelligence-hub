#!/usr/bin/env node
/**
 * Capture the "Start here" documentation screenshots (gap review M15b).
 *
 * Writes three PNGs to docs/screenshots/:
 *   start-here-desktop.png    1280x800, light theme, Start here panel open (first visit)
 *   start-here-phone.png      390x844 phone (touch, mobile), panel open (first visit)
 *   start-here-dismissed.png  1280x800, after Dismiss: header shows the "Start here" button
 *
 * It is not a test and does not run in CI. It needs the app already running
 * with synthetic seed data only (see docs/DEMO_WALKTHROUGH.md, "Re-capture the
 * Start here screenshots"):
 *   backend  http://127.0.0.1:8000  (uvicorn, SQLite, app.db.seed* scripts)
 *   frontend http://localhost:5173  (vite)
 *
 * Usage (repository root):
 *   node scripts/capture_start_here.mjs
 *   BASE_URL=http://localhost:4173 node scripts/capture_start_here.mjs
 *
 * Read-only: it saves nothing on the backend. Each capture uses a fresh
 * browser context, so every capture is a first visit.
 */
import { mkdir } from "node:fs/promises";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "@playwright/test";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const OUT_DIR = resolve(ROOT, "docs/screenshots");
const BASE_URL = process.env.BASE_URL || "http://localhost:5173";

const DESKTOP = { viewport: { width: 1280, height: 800 }, deviceScaleFactor: 1 };
// Phone size of an iPhone 12-15 class screen; scale factor 1 keeps the PNG small.
const PHONE = {
  viewport: { width: 390, height: 844 },
  deviceScaleFactor: 1,
  isMobile: true,
  hasTouch: true,
};

async function openFirstVisit(browser, contextOptions) {
  const context = await browser.newContext({
    ...contextOptions,
    baseURL: BASE_URL,
    colorScheme: "light",
    reducedMotion: "reduce",
    locale: "en-GB",
  });
  const page = await context.newPage();
  await page.goto("/");
  await page
    .getByTestId("health-status-pill")
    .filter({ hasText: /Backend: HEALTHY/i })
    .waitFor({ state: "visible", timeout: 30000 });
  await page.getByTestId("intro-panel").waitFor({ state: "visible" });
  // Let web fonts finish loading so text does not shift between captures.
  await page.evaluate(() => document.fonts.ready);
  return { context, page };
}

async function shoot(page, name) {
  const path = resolve(OUT_DIR, name);
  await page.screenshot({ path, animations: "disabled", caret: "hide" });
  console.log(`wrote ${path}`);
}

async function main() {
  await mkdir(OUT_DIR, { recursive: true });
  const browser = await chromium.launch();
  try {
    {
      const { context, page } = await openFirstVisit(browser, DESKTOP);
      await shoot(page, "start-here-desktop.png");

      await page.getByTestId("intro-panel-dismiss").click();
      await page.getByTestId("intro-panel").waitFor({ state: "hidden" });
      await page.getByTestId("start-here-open").waitFor({ state: "visible" });
      await shoot(page, "start-here-dismissed.png");
      await context.close();
    }
    {
      const { context, page } = await openFirstVisit(browser, PHONE);
      await page.getByTestId("intro-panel").scrollIntoViewIfNeeded();
      await shoot(page, "start-here-phone.png");
      await context.close();
    }
  } finally {
    await browser.close();
  }
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
