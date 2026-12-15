# QA Intelligence Hub — Demo Walkthrough

## Entry points
- Repository: https://github.com/madhurprayag1-cpu/qa-intelligence-hub
- Hosted application: https://qa-intelligence-hub-flax.vercel.app/
- [Architecture](ARCHITECTURE.md) · [Deployment/local setup](DEPLOYMENT.md)
- Deterministic runner: `qa-engine/portfolio_demo.py`

The hosted URL is documented as the production deployment in this repository. Before an interview, verify the current health endpoint and serving revision; historical deployment evidence is not proof of what is serving now.

## Start here

The app opens on the Airline flight search. On a first visit a short **Start here** panel explains the site: a portfolio Quality Engineering project with five demo domains (Airline, Healthcare, FinTech, E-Commerce and Telecom) used as systems under test, plus a quality dashboard. All data is synthetic. Dismiss the panel to hide it; the browser remembers the choice.

What to try first:
1. Search flights in the Airline domain (for example ATH → SKG).
2. Switch domains with the **Domain SUT** bar.
3. Open **QA Architecture & Quality Gates**, then **Test Explorer**, to see stored CI test results.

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

docker compose -f docker/compose.portfolio.yaml up --build -d
docker compose -f docker/compose.portfolio.yaml ps
```

**Windows PowerShell:** set the equivalent values before running Compose:

```powershell
$env:POSTGRES_USER = "qahub_local"
$env:POSTGRES_PASSWORD = "local_demo_only_change_me"
docker compose -f docker/compose.portfolio.yaml up --build -d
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
1. Five-domain registry discovery and per-request domain selection.
2. Synthetic test-data generation.
3. Intentional defect catalogs.
4. Dual-plane RAG and groundedness guardrails.
5. Specialist QA agents, including defect RCA and UI healing.
6. Change-impact regression selection.
7. The `PRODUCTION_STRICT` multi-signal quality gate.

This is an in-process portfolio demo, not a substitute for full GitHub CI, an external-provider AI evaluation, a production security assessment, or serving-revision verification.

## Suggested dashboard exploration
Use the running dashboard navigation to inspect the SUT/booking flows, test execution and evidence, domain packs, AI/RAG evaluation, defect analysis, DAST/security, performance, and quality-gate areas that exist in the deployed revision. Use synthetic records only.

## Authentic screenshots
A complete visual portfolio should include genuine captures from a running, verified revision: dashboard overview; synthetic booking flow; test run with revision ID; RAG provider mode; defect RCA evidence; and strict gate result. Store them under `docs/assets/`, redact tokens and personal/payment information, and never substitute generated mockups for real UI evidence. Screenshots are not embedded until authentic captures from a verified browser session are available.
