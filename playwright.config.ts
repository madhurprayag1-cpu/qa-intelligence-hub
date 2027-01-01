import { defineConfig, devices } from "@playwright/test";

const isWindows = process.platform === "win32";
const backendCmd = isWindows
  ? 'powershell -Command "$env:PYTHONPATH=\'..;../qa-engine;../ai-engine\'; if (-not $env:DATABASE_URL) { $env:DATABASE_URL=\'sqlite:///./test_local.db\' }; & .\\.venv\\Scripts\\python.exe -m uvicorn app.main:app --port 8000"'
  : "PYTHONPATH=..:../qa-engine:../ai-engine DATABASE_URL=${DATABASE_URL:-sqlite:///./test_local.db} uvicorn app.main:app --port 8000";

const targetURL = process.env.BASE_URL || "http://localhost:5173";

// WebKit projects run at most 2 tests at a time. On a 4-vCPU Linux runner,
// WebKit renders in software at the Safari device scale factor (2 on desktop,
// 3 on iPhone), and each WPEWebProcess uses about one CPU or more. With 4
// workers the nightly runner sat at load average 18-19 with ~0% idle CPU, and
// every pointer action waited 1.5-2.9 s for the page to render a frame
// (Playwright's "stable" check), so long journeys passed 30 s. With 2 workers
// load fell to ~9, the payment switching test took 11 s instead of 25 s, and
// the whole WebKit run was no slower (card XB2, nightly dispatch 49886926830).
const WEBKIT_WORKERS = 2;

export default defineConfig({
  testDir: "./tests/ui",
  // Playwright clears outputDir on startup. Keep retained JUnit and JSON reports outside it.
  outputDir: "test-results/browser-artifacts",
  timeout: 30000,
  expect: {
    timeout: 6000,
    // Visual regression tolerance: absorbs anti-aliasing noise only. A real
    // layout, colour or copy change on a snapshotted component exceeds it.
    toHaveScreenshot: {
      maxDiffPixelRatio: 0.01,
      animations: "disabled",
      caret: "hide",
    },
  },
  // Every test creates its own synthetic data and runs in a fresh browser
  // context, so tests are independent and can run in any order or worker.
  fullyParallel: true,
  // One retry in CI: enough to record a trace ("on-first-retry") and to tell a
  // flaky test from a broken one. CI runs with --fail-on-flaky-tests, so a test
  // that passes only on the retry still fails the build (gap review S14).
  retries: process.env.CI ? 1 : 0,
  // CI never writes screenshots: a missing baseline fails the run. Baselines
  // come from the "Visual baselines" workflow (Linux/Chromium).
  updateSnapshots: process.env.CI ? "none" : "missing",
  // CI: 4 workers on a 4-vCPU runner (verified with --repeat-each runs).
  // Override with PW_WORKERS, e.g. PW_WORKERS=1 to debug serially.
  workers: process.env.PW_WORKERS ? Number(process.env.PW_WORKERS) : process.env.CI ? 4 : "50%",
  reporter: [
    ["list"],
    ["html", { open: "never" }],
    ["json", { outputFile: "test-results/playwright-report.json" }],
    ["./tests/ui/reporters/stepEvidenceReporter.ts", { outputFile: "test-results/playwright-step-evidence.json" }],
  ],
  use: {
    baseURL: targetURL,
    trace: "on-first-retry",
    screenshot: "only-on-failure",
  },
  webServer: process.env.BASE_URL
    ? undefined
    : [
        {
          command: backendCmd,
          cwd: "./backend",
          url: "http://127.0.0.1:8000/health",
          reuseExistingServer: true,
          timeout: 30000,
        },
        {
          // PW_FRONTEND=preview runs E2E against the production build (vite build
          // + vite preview), the bundle Vercel serves, instead of the dev server
          // with its on-the-fly transforms. preview serves index.html for unknown
          // paths, like the catch-all rewrite in vercel.json. Default stays the dev
          // server until CI has run the suite (incl. visual baselines) on preview.
          command:
            process.env.PW_FRONTEND === "preview"
              ? "npm run build --prefix frontend && npm run preview --prefix frontend -- --port 5173 --strictPort"
              : "npm run dev --prefix frontend -- --port 5173",
          url: "http://localhost:5173",
          reuseExistingServer: true,
          // preview first type-checks and builds the bundle.
          timeout: process.env.PW_FRONTEND === "preview" ? 180000 : 30000,
        },
      ],
  projects: [
    {
      name: "chromium",
      use: { ...devices["Desktop Chrome"] },
    },
    // Cross-browser and phone coverage runs nightly
    // (.github/workflows/nightly-cross-browser.yml) and only when PW_ALL_BROWSERS=1,
    // so the per-PR CI e2e job stays desktop-Chromium-only (gap review S9).
    // Visual baselines exist for desktop Linux/Chromium only, so visual specs are
    // skipped here. Phone projects use real device descriptors (touch, mobile
    // user agent, device scale factor), not only a narrow viewport.
    ...(process.env.PW_ALL_BROWSERS === "1"
      ? [
          {
            name: "firefox",
            use: { ...devices["Desktop Firefox"] },
            testIgnore: "**/visual/**",
          },
          {
            name: "webkit",
            use: { ...devices["Desktop Safari"] },
            testIgnore: "**/visual/**",
            workers: WEBKIT_WORKERS,
          },
          {
            name: "mobile-chrome",
            use: { ...devices["Pixel 7"] },
            testIgnore: "**/visual/**",
          },
          {
            name: "mobile-safari",
            use: { ...devices["iPhone 14"] },
            testIgnore: "**/visual/**",
            workers: WEBKIT_WORKERS,
          },
        ]
      : []),
  ],
});
