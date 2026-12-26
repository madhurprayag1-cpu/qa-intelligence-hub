# QA Intelligence Hub — Demo Walkthrough

## Entry points
- Repository: https://github.com/madhurprayag1-cpu/qa-intelligence-hub
- Hosted application: https://qa-intelligence-hub-flax.vercel.app/
- [Architecture](ARCHITECTURE.md) · [Deployment/local setup](DEPLOYMENT.md)
- Deterministic runner: `qa-engine/portfolio_demo.py`

The hosted URL is documented as the production deployment in this repository. Before an interview, verify the current health endpoint and serving revision; historical deployment evidence is not proof of what is serving now.

## Start here

The app opens on the Airline flight search. On a first visit a **Start here** panel explains the site: QA Intelligence Hub is a QA portfolio built by Madhur Prayag, with five demo domains (Airline, Healthcare, FinTech, E-Commerce and Telecom) used as systems under test, plus a QA platform. All data is synthetic. The panel links to this GitHub repository. Dismiss it to hide it; the browser remembers the choice. The **Start here** button in the header opens it again.

The panel has a five-step tour. Each step has a button that opens that area:
1. **Search flights**: the Airline demo (for example ATH → SKG): compare flights, seats and prices.
2. **Booking tracker**: how a booking is tracked by its reference. Saved bookings are hidden in the public demo.
3. **Try another domain**: opens the Healthcare demo; the **Domain SUT** bar switches between all five.
4. **QA platform**: **QA Architecture & Quality Gates**: how the test layers, rule-based QA assistants (no LLM) and release gate fit together.
5. **Stored CI results**: **Test Explorer**, the stored results of the CI test runs.

The end-to-end spec `tests/ui/start_page.spec.ts` checks the panel's content, the tour, dismiss and reopen, the GitHub link, keyboard use and axe (light and dark themes).

What the UI does and does not claim:
- **Test Runner & Impact Simulator** is labelled **Simulated demo**. It returns generated example results; it does not run the real test suite. Real results come from CI.
- When a count cannot be loaded from the API (capabilities, defects, AI provider), the UI shows **unavailable** instead of a built-in number.
- FinTech shows only the accounts the API returns. If the load fails it says the accounts are unavailable; it does not create or show placeholder accounts.
- When the backend runs as the read-only public demo, a banner says so: searching and browsing work, but steps that save data are switched off.
- The main views fit a 375px-wide phone screen. Wide tables scroll inside their own box.

## Local reproducible setup

```bash
git clone https://github.com/madhurprayag1-cpu/qa-intelligence-hub.git
cd qa-intelligence-hub

# Required local-only PostgreSQL credentials (Linux/macOS/Git Bash)
export POSTGRES_USER=qahub_local
export POSTGRES_PASSWORD=local_demo_only_change_me

docker compose -f docker/compose.portfolio.yaml up --build --wait
docker compose -f docker/compose.portfolio.yaml ps
```

**Windows PowerShell:** set the equivalent values before running Compose:

```powershell
$env:POSTGRES_USER = "qahub_local"
$env:POSTGRES_PASSWORD = "local_demo_only_change_me"
docker compose -f docker/compose.portfolio.yaml up --build --wait
```

These are disposable local-demo credentials only; never reuse them in production. The deployment runbook documents the local frontend at `http://localhost:3000`, API docs at `http://localhost:8000/docs`, and health at `http://localhost:8000/health`.

Stop the stack:

```bash
docker compose -f docker/compose.portfolio.yaml down
```

## Seven-module deterministic demo

Install project dependencies, then run from the repository root:

```bash
python qa-engine/portfolio_demo.py
python qa-engine/portfolio_demo.py --json
```

The runner demonstrates:
1. The registry of five domains and per-request domain selection.
2. Synthetic test-data generation.
3. The defect lists of the five domains (it counts them, it does not run them).
4. A RAG answer with citations, and the refusal of a question from another domain.
5. Rule-based QA assistants: RCA, locator suggestion and release summary. No model is called.
6. Regression selection from changed files.
7. The `PRODUCTION_STRICT` gate rules on fixed sample numbers.

This is an in-process portfolio demo, not a substitute for full GitHub CI, an external-provider AI evaluation, a production security assessment, or serving-revision verification.

## Suggested dashboard exploration
Open the domain demos first, then the sub-tabs of **QA Architecture & Quality Gates**: stored test results, defects, AI and rule-based assistants, gate simulation, locator suggestion and test catalog. The gate, test runner and benchmark there are simulations or local checks; the real release gate and the ZAP scan run in CI. Use synthetic records only. For a guided order, see [DEPLOYMENT.md, section 6](DEPLOYMENT.md#6-platform-demonstration--walkthrough-guide-5-minute-tour).

## Screenshots

These are real captures of the app, not mockups. All data in them is synthetic.

The four below are the Playwright visual-regression baselines from `tests/ui/visual/key_journeys_visual.spec.ts` (Linux, Chromium, light theme, 1280 px wide), made by the **Visual baselines** workflow in CI. The CI e2e job compares the running app against them on every pull request (1% tolerance), so they match the current UI. Each one shows one part of the page, not the full page.

**Domain selector** (the five systems under test):

![Domain selector bar with the five demo domains](../tests/ui/visual/key_journeys_visual.spec.ts-snapshots/domain-selector-chromium-linux.png)

**QA Architecture & Quality Gates, architecture overview:**

![QA platform architecture overview](../tests/ui/visual/key_journeys_visual.spec.ts-snapshots/qa-platform-overview-chromium-linux.png)

**QA platform, engineered defect catalog** (the bar at the top is the sticky domain selector):

![Engineered defect catalog in the QA platform](../tests/ui/visual/key_journeys_visual.spec.ts-snapshots/defect-catalog-chromium-linux.png)

**Airline checkout, card payment form** (demo payment simulation; nothing is charged):

![Airline checkout card payment form](../tests/ui/visual/key_journeys_visual.spec.ts-snapshots/checkout-payment-form-chromium-linux.png)

### Start here panel

Captured from the live site with `scripts/capture_start_here.mjs` (Chromium, light theme, a fresh browser each time, so every capture is a first visit). The live site is a read-only demo with synthetic data; the only name shown is the public "Built by" credit.

**Desktop, first visit** (1280x800): the Start here panel opens with a 5-step tour.

![Start here panel open on desktop](screenshots/start-here-desktop.png)

**After Dismiss** (1280x800): the panel closes and the header's **Start here** button reopens it.

![Home page after the Start here panel is dismissed](screenshots/start-here-dismissed.png)

**Phone, first visit** (390x844): the panel stacks on a narrow screen. This capture was scrolled down, so the sticky domain bar covers the panel's heading and first lines; the updated script below captures the full page instead.

![Start here panel on a 390 px wide phone](screenshots/start-here-phone.png)

### Re-capture the Start here screenshots

From the repository root, with Playwright's Chromium installed, run `node scripts/capture_start_here.mjs`. It uses `http://localhost:5173` (the Vite dev server) by default. With the Docker Compose setup above, the frontend is at `http://localhost:3000`, so run `BASE_URL=http://localhost:3000 node scripts/capture_start_here.mjs`; set `BASE_URL` to the live site to capture that instead (the script only reads pages). It waits for the airport list to load, captures the phone view as a full page, and overwrites the three files above.

### Start here panel and full-page captures in CI

`tests/ui/screenshots.spec.ts` captures the Start here panel (light and dark theme), the home page on a first visit and the Test Explorer during the CI e2e job. It writes them to `test-results/docs-screenshots/` (file names end with the browser project, for example `start-here-panel-light-chromium.png`), which CI uploads in the `ci-evidence-e2e` artifact. To add them here, download that artifact from a green CI run, copy the files into `docs/screenshots/` and link them in this section.

Rules for any new screenshot: capture it from the running app (never a generated mockup), use synthetic data only, and remove tokens and personal or payment details.
