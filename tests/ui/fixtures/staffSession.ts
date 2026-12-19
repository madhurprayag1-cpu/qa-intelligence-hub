import { expect, Page } from "@playwright/test";

/**
 * QA engineer session for staff-only actions (roadmap P1-6).
 *
 * Quality-gate evaluate, the test runner, the stress test, the security audit,
 * the orchestrator and SWIFT transfers need the qa_engineer role; the UI's
 * passenger demo session gets 403 and shows the "Sign in as QA engineer" form.
 * These helpers use the seeded demo QA engineer (backend/app/core/auth.py
 * DEMO_USERS, the same account the backend tests use). /auth/login is off in
 * production, so these journeys run only against a local or CI backend.
 */

const apiBase = process.env.API_BASE_URL || process.env.BACKEND_URL || "http://127.0.0.1:8000";

export const QA_ENGINEER = {
  email: "qa@qahub.io",
  password: process.env.QA_ENGINEER_PASSWORD || "qa123",
} as const;

/**
 * Sign in through the API and seed the new document before the SPA boots.
 * Call after the first page.goto so the fixture knows the app's origin.
 */
export async function startQaEngineerSession(page: Page): Promise<void> {
  const resp = await page.request.post(`${apiBase}/auth/login`, { data: QA_ENGINEER });
  expect(resp.ok(), `QA engineer login failed: HTTP ${resp.status()}`).toBe(true);
  const { access_token: token, user } = (await resp.json()) as {
    access_token: string;
    user: { role: string };
  };
  expect(user.role, "Staff fixture must use a QA engineer session").toBe("qa_engineer");

  const origin = new URL(page.url()).origin;
  const pendingKey = "qahub_test_pending_staff_session";
  // The outgoing SPA may still be completing a passenger demo login. Only the
  // incoming document writes qa_auth_token, before any application JS runs.
  await page.addInitScript(({ origin, pendingKey }) => {
    if (window.top !== window || window.location.origin !== origin) return;
    const pending = window.sessionStorage.getItem(pendingKey);
    if (pending === null) return;
    window.sessionStorage.removeItem(pendingKey);
    window.localStorage.setItem("qa_auth_token", pending);
  }, { origin, pendingKey });
  await page.evaluate(({ pendingKey, token }) => {
    window.sessionStorage.setItem(pendingKey, token);
  }, { pendingKey, token });
  await page.reload();
}

/**
 * Completes the inline staff sign-in prompt that a refused (403) staff action
 * shows; the app then re-runs the refused action. `prefix` is the prompt's
 * data-testid ("qa-staff-signin" or "fintech-staff-signin").
 */
export async function signInFromStaffPrompt(page: Page, prefix: string): Promise<void> {
  const prompt = page.getByTestId(prefix);
  await expect(prompt).toBeVisible();
  await expect(page.getByTestId(`${prefix}-message`)).toContainText("QA staff action");
  await expect(page.getByTestId(`${prefix}-email`)).toHaveValue(QA_ENGINEER.email);
  await page.getByTestId(`${prefix}-password`).fill(QA_ENGINEER.password);
  await page.getByTestId(`${prefix}-submit`).click();
  await expect(prompt).toBeHidden({ timeout: 10000 });
}
