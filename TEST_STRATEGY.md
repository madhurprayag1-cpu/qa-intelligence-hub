# Test Strategy

## Scope
Cover frontend journeys, API contracts and authorization, database invariants, integrations, AI/RAG behavior, security controls, performance-sensitive paths, and release workflows.

## Risk-based priority
P0: data loss, privilege escalation, secret exposure, release-gate bypass. P1: critical user flows, payment/booking integrity, authentication and core APIs. P2: common alternate flows and integration failures. P3: cosmetic or low-impact behavior. Adjust priority using likelihood, impact, exposure, and detectability.

## Test layers
- Unit: deterministic business rules and edge conditions.
- Frontend unit: Vitest + React Testing Library (`frontend/src/**/*.test.{ts,tsx}`) for the API client and component loading, error and empty states, with `fetch` mocked; `npm test` in the CI `frontend` job.
- API/integration: status, schema, auth, persistence, idempotency, error contracts.
- UI E2E: critical user journeys and accessible interaction.
- Security: SAST, dependency audit, secret scan, DAST and negative authorization tests.
- AI/RAG: groundedness, refusal behavior, prompt-injection resistance and deterministic benchmark checks.
- Release: revision-bound artifacts, required job outcomes, serving-SHA verification and read-only production smoke.

## Scenario dimensions
Positive, negative, boundary, equivalence classes, state transitions, concurrency/idempotency, localization/time, accessibility, browser compatibility, recovery and regression.

## Reliability
Retries are not a substitute for fixing flaky tests. Record retry history; quarantine only with an owner, issue, expiry and retained visibility. Critical failures must not be hidden by retries.

## UI parallelism, accessibility and visual regression
- **Parallel execution.** Playwright runs `fullyParallel` with 4 workers in CI (`PW_WORKERS` overrides; `PW_WORKERS=1` debugs serially). Each test creates its own synthetic data in a fresh browser context and must not depend on order or on records another test created. Moving from 1 worker exposed a real backend defect: `async def` routes ran blocking SQLAlchemy queries on the event loop, so under concurrent load the connection pool (5 + 10 overflow) ran dry and every endpoint, `/health` included, hung until the pool timeout. Those routes are now plain `def` (FastAPI runs them in its threadpool) and `tests/unit/test_route_event_loop_safety.py` blocks the pattern from returning. Because those routes now genuinely overlap, booking, cancellation and payment take `SELECT ... FOR UPDATE` row locks, and `tests/database/test_concurrent_inventory.py` fires 8 simultaneous requests at PostgreSQL to prove no oversold seat, one payment per booking and seats restored once (it failed before the locks: 3 bookings of the last seat).
- **Accessibility.** `tests/ui/accessibility/` scans five key journeys (flight search, checkout payment, FinTech accounts, Healthcare, QA platform) with axe-core against WCAG 2.0/2.1 A and AA. Any violation fails, except open defects recorded in `tests/ui/fixtures/a11y-known-violations.json`. That list is a ratchet: a listed rule that stops firing also fails, so a fix must remove its entry and cannot regress unnoticed. The list is currently empty: the defects it first recorded (A11Y-001 colour contrast, A11Y-002 label-content-name mismatch) were fixed, so every journey must report zero violations. Known limitation: when entries exist, tolerance is per rule and journey, so new nodes failing an already-listed rule on the same journey are not caught until that defect is fixed.
- **Visual regression.** `tests/ui/visual/` snapshots stable components of five journeys (domain selector, flight search form, checkout payment form, QA architecture overview, defect catalog), not full pages, so data written by parallel tests cannot change them; dates are masked and animations disabled. Tolerance is `maxDiffPixelRatio: 0.01` in `playwright.config.ts`. CI never writes screenshots (`updateSnapshots: "none"`): a missing baseline fails. Baselines are generated on Linux/Chromium by the **Visual baselines** workflow: on a PR it only adds missing baselines; after an intended UI change, run it manually with `mode=all` on the PR branch and review the new images in the diff.

## Exit criteria
All required CI jobs pass; no untriaged P0/P1 defects; security policy passes; evidence is tied to the tested SHA; coverage gaps and approved exceptions are documented. Thresholds must be configured in executable gates, not merely stated here.
