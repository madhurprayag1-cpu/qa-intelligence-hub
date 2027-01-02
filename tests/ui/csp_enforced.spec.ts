import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { extname, join, resolve, sep } from "node:path";
import { expect, test, type Page, type Route } from "@playwright/test";
import { QA_MENU_OF } from "./helpers/qaNav";

/**
 * The production bundle under the headers of vercel.json, in a real browser.
 *
 * `vite dev` and `vite preview` do not send those headers, and there the API is on another port.
 * So this spec builds the bundle itself (web analytics on, as its lazy chunk loads a script) and
 * answers one origin the way Vercel does: files first, then the rewrites to the API, else 404.html.
 * Every answer carries the headers that vercel.json gives its path.
 */
const REPO = resolve(__dirname, "../..");
const ORIGIN = "https://csp-check.test";
const API = process.env.API_BASE_URL || process.env.BACKEND_URL || "http://127.0.0.1:8000";

type VercelConfig = {
  headers: { source: string; headers: { key: string; value: string }[] }[];
  rewrites: { source: string; destination: string }[];
};
const config = JSON.parse(readFileSync(join(REPO, "vercel.json"), "utf8")) as VercelConfig;
const matches = (source: string, path: string) => new RegExp(`^${source}$`, "i").test(path);

const CONTENT_TYPES: Record<string, string> = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript",
  ".css": "text/css",
  ".woff2": "font/woff2",
  ".svg": "image/svg+xml",
  ".json": "application/json",
};

/** A stand-in for Vercel's analytics script: it reports a page view to the same origin. */
const ANALYTICS_STUB = "fetch('/_vercel/insights/view', { method: 'POST', body: '{}' });";

type Violation = { directive: string; blocked: string; disposition: string };
type Visit = { violations: Violation[]; requests: string[]; responses: Map<string, Record<string, string>> };

let dist = "";

function headersFor(path: string): Record<string, string> {
  const rules = config.headers.filter((rule) => matches(rule.source, path));
  return Object.fromEntries(rules.flatMap((rule) => rule.headers).map(({ key, value }) => [key.toLowerCase(), value]));
}

/** The content of a built file, or undefined when the path is outside the bundle, missing or a folder. */
function readBuiltFile(file: string): Buffer | undefined {
  if (!file.startsWith(dist + sep)) return undefined;
  try {
    return readFileSync(file);
  } catch (error) {
    const { code } = error as NodeJS.ErrnoException;
    if (code === "ENOENT" || code === "EISDIR") return undefined;
    throw error;
  }
}

async function answerLikeVercel(route: Route, visit: Visit): Promise<void> {
  const request = route.request();
  const url = new URL(request.url());
  const path = url.pathname;
  const headers = headersFor(path);
  visit.requests.push(`${request.method()} ${path}`);
  visit.responses.set(path, headers);
  const send = (status: number, contentType: string, body: string | Buffer) =>
    route.fulfill({ status, headers: { ...headers, "content-type": contentType }, body });

  if (path === "/_vercel/insights/script.js") return send(200, "text/javascript", ANALYTICS_STUB);
  if (path === "/_vercel/insights/view") return send(200, "text/plain", "OK");

  const file = resolve(join(dist, path));
  const content = readBuiltFile(file);
  if (content) return send(200, CONTENT_TYPES[extname(file)] ?? "application/octet-stream", content);
  const rewrite = config.rewrites.find((rule) => matches(rule.source, path));
  if (rewrite?.destination === "/index.html") {
    return send(200, "text/html; charset=utf-8", readFileSync(join(dist, "index.html")));
  }
  if (!rewrite) return send(404, "text/html; charset=utf-8", readFileSync(join(dist, "404.html")));

  const { host: _host, ...forwarded } = await request.allHeaders();
  const answer = await fetch(API + path + url.search, {
    method: request.method(),
    headers: Object.fromEntries(Object.entries(forwarded).filter(([name]) => !name.startsWith(":"))),
    body: request.postData() ?? undefined,
  });
  return send(answer.status, answer.headers.get("content-type") ?? "application/json", await answer.text());
}

/** Records every CSP violation, in the enforced and in the report-only policy, before any page script runs. */
async function openWithVercelHeaders(page: Page): Promise<Visit> {
  const visit: Visit = { violations: [], requests: [], responses: new Map() };
  await page.exposeFunction("reportCspViolation", (violation: Violation) => visit.violations.push(violation));
  await page.addInitScript(() => {
    document.addEventListener("securitypolicyviolation", (event) => {
      void (window as unknown as { reportCspViolation: (v: unknown) => void }).reportCspViolation({
        directive: event.effectiveDirective,
        blocked: event.blockedURI,
        disposition: event.disposition,
      });
    });
  });
  await page.route(`${ORIGIN}/**`, (route) => answerLikeVercel(route, visit));
  return visit;
}

const VIEWS = [
  { name: "flight search", url: "/", loaded: '[data-testid="origin-select"] option' },
  { name: "booking tracker", url: "/?tab=manage", loaded: '[data-testid="lookup-input"]' },
  { name: "healthcare", url: "/?domain=healthcare", loaded: '[data-testid="select-practitioner"] option' },
  { name: "fintech", url: "/?domain=fintech", loaded: '[data-testid^="fintech-"]' },
  { name: "e-commerce", url: "/?domain=ecommerce", loaded: '[data-testid^="product-card-"]' },
  { name: "telecom", url: "/?domain=telecom", loaded: '[data-testid^="plan-card-"]' },
  ...["overview", "tests", "runs", "defects", "ai", "gate", "runner", "self-heal", "catalog", "value"].map((tab) => ({
    name: `QA platform: ${tab}`,
    url: `/?tab=qa-platform&subtab=${tab}`,
    loaded: `[data-testid="qa-menu-${QA_MENU_OF[tab]}"]`,
  })),
];

test.describe("Content-Security-Policy and cache headers of vercel.json", () => {
  // One worker, so the bundle is built once.
  test.describe.configure({ mode: "default" });

  test.beforeAll(() => {
    test.setTimeout(180_000);
    dist = mkdtempSync(join(tmpdir(), "csp-dist-"));
    const vite = join(REPO, "frontend/node_modules/vite/bin/vite.js");
    // Vite refuses a second build of the same project at once. Each worker writes to a folder of its own.
    execFileSync(
      process.execPath,
      [vite, "build", "--outDir", dist, "--emptyOutDir", "--logLevel", "error", "--bypass-lock"],
      { cwd: join(REPO, "frontend"), env: { ...process.env, NODE_ENV: "production", VITE_ENABLE_WEB_ANALYTICS: "true" } },
    );
  });
  test.afterAll(() => rmSync(dist, { recursive: true, force: true }));

  for (const view of VIEWS) {
    test(`CSP-01 ${view.name}: opens with no violation`, async ({ page }) => {
      const visit = await openWithVercelHeaders(page);
      await page.goto(ORIGIN + view.url);
      await expect(page.locator(view.loaded).first()).toBeAttached({ timeout: 15_000 });
      await expect(page.locator('[aria-busy="true"]')).toHaveCount(0, { timeout: 15_000 });
      await page.waitForLoadState("networkidle");

      expect(visit.violations).toEqual([]);
      expect(visit.responses.get("/")?.["content-security-policy"]).toContain("style-src 'self'");
      await expect.poll(() => visit.requests).toContain("POST /_vercel/insights/view");
      expect(await page.evaluate(() => document.fonts.check("16px Inter"))).toBe(true);
    });
  }

  test("CSP-02 the evidence dialog opens with no violation", async ({ page }) => {
    const visit = await openWithVercelHeaders(page);
    await page.goto(`${ORIGIN}/?tab=qa-platform&subtab=tests`);
    await page.locator('[data-testid^="view-evidence-btn-"]').first().click({ timeout: 15_000 });
    await expect(page.getByTestId("test-evidence-modal")).toBeVisible();
    await expect(page.getByTestId("evidence-result")).toBeVisible();
    expect(visit.violations).toEqual([]);
  });

  test("CSP-03 an unknown path shows the styled 404 page with no violation", async ({ page }) => {
    const visit = await openWithVercelHeaders(page);
    const response = await page.goto(`${ORIGIN}/no-such-page`);
    expect(response?.status()).toBe(404);
    await expect(page.getByTestId("not-found-page")).toBeVisible();
    expect(visit.requests).toContain("GET /404.css");
    expect(visit.violations).toEqual([]);
  });

  test("CSP-04 the policy blocks what the app does not use", async ({ page }) => {
    const visit = await openWithVercelHeaders(page);
    await page.route("https://elsewhere.test/**", (route) =>
      route.fulfill({ status: 200, headers: { "access-control-allow-origin": "*" }, body: "" }),
    );
    await page.goto(`${ORIGIN}/no-such-page`);
    await page.evaluate(async () => {
      document.body.insertAdjacentHTML("beforeend", '<p style="color: red">inline style</p>');
      document.body.append(Object.assign(document.createElement("img"), { src: "https://elsewhere.test/pixel.png" }));
      document.head.append(Object.assign(document.createElement("script"), { textContent: "window.inlineRan = true" }));
      await fetch("https://elsewhere.test/report", { method: "POST", body: "{}" });
    });

    const found = (disposition: string) =>
      [...new Set(visit.violations.filter((v) => v.disposition === disposition).map((v) => v.directive))].sort();
    // Another https host is only reported for connections; everything else is blocked.
    await expect.poll(() => found("enforce")).toEqual(["img-src", "script-src-elem", "style-src-attr"]);
    await expect.poll(() => found("report")).toEqual(["connect-src", "img-src", "script-src-elem", "style-src-attr"]);
    expect(await page.evaluate(() => "inlineRan" in window)).toBe(false);
  });

  test("CSP-05 files from /assets are checked on every use, fonts are cached for a week", async ({ page }) => {
    const visit = await openWithVercelHeaders(page);
    await page.goto(ORIGIN);
    await expect(page.locator('[data-testid="origin-select"] option').first()).toBeAttached({ timeout: 15_000 });
    const cache = (prefix: string) => [
      ...new Set([...visit.responses].filter(([path]) => path.startsWith(prefix)).map(([, h]) => h["cache-control"])),
    ];
    expect(cache("/assets/")).toEqual(["public, max-age=0, must-revalidate"]);
    expect(cache("/fonts/")).toEqual(["public, max-age=604800"]);
    expect(visit.responses.get("/")?.["cache-control"]).toBeUndefined();
    // A content hash in the name: a page of one build never gets the file of another build.
    for (const path of visit.responses.keys()) {
      if (path.startsWith("/assets/")) expect(path).toMatch(/-[\w-]{8}\.(?:js|css|woff2)$/);
    }
  });
});
