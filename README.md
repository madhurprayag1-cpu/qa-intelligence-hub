# QA Intelligence Hub

[![CI Pipeline](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

**A quality engineering portfolio by Madhur Prayag.** Five synthetic business domains (airline, healthcare, fintech, e-commerce and telecom) share one tested FastAPI and React application, a PostgreSQL data store, a test evidence catalog and a gated GitHub Actions pipeline. It is a portfolio demo, not a commercial service.

**[Live demo (read-only)](https://qa-intelligence-hub-flax.vercel.app)** · **[Test Evidence & History tab](https://qa-intelligence-hub-flax.vercel.app/?tab=qa-platform&subtab=tests)** · **[Engineering & Release Overview tab](https://qa-intelligence-hub-flax.vercel.app/?tab=qa-platform&subtab=engineering)** · [Serving revision](https://qa-intelligence-hub-flax.vercel.app/qa/release/serving-revision) · [GitHub Actions](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions)

Release record: the first release through the full gated workflow was `1aae796` on 2 Jan 2027 ([Release Production run 53324931120](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/53324931120), after [staging rehearsal run 53326560432](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/53326560432)). Production is promoted separately from merges, so open the serving revision link for the commit that is live now.

## What was built

| Part | What it does | Read more |
|---|---|---|
| Application | One FastAPI and React app with five domain packs, PostgreSQL (Neon) and Alembic migrations | [Architecture](docs/ARCHITECTURE.md) |
| Tests | Pytest layers (unit, API, contract, database, AI, security, performance, domains, regression, resilience), Playwright browser tests and Vitest | [Governance](docs/GOVERNANCE.md) |
| Evidence | Every CI run stores its results. The Test Evidence & History tab shows runner results, assertion proof, retained attempts and a test's history across recent runs. A fail-to-pass change links the two revisions; it does not say which change fixed it | [Test evidence and history](docs/TEST_EVIDENCE_AND_HISTORY.md) |
| Release gate | Promotion needs all required checks on the exact commit. A skipped or failed test is not a pass, and missing proof blocks the release | [Quality gate](QUALITY_GATE.md), [deployment](docs/DEPLOYMENT.md) |
| Security and recovery | Authorization matrix, threat model, OWASP ZAP scan (DAST), rollback rehearsal | [Threat model](docs/THREAT_MODEL.md), [incident runbook](docs/INCIDENT_RUNBOOK.md) |

![Airline defect catalog in the app: five switchable defects, each with its trigger header and the check that catches it](tests/ui/visual/key_journeys_visual.spec.ts-snapshots/defect-catalog-chromium-linux.png)

*The Airline defect catalog visual baseline. CI compares the app with this checked image.*

More: [interview walkthrough](docs/INTERVIEW_DEMO.md), [demo walkthrough](docs/DEMO_WALKTHROUGH.md), [docs index](docs/README.md).

## What is real and what is simulated

| Real | Simulated or simplified |
|---|---|
| Tests, CI runs and stored results. The Test Explorer reads the results of one CI run | The **Test Runner** tab and the **Quality Gate Simulation** tab give example results |
| FastAPI, React, PostgreSQL (Neon) and Alembic migrations, deployed on Vercel | All data is synthetic. Payments, 3DS and KYC checks are simulated |
| Retrieval, citations and refusal in the RAG pipeline | The public site and CI use an offline mock model, so answers do not come from an LLM |
| A nightly [evaluation against a live model](docs/LLM_EVAL.md) (Gemini, 15 cases, cost limit). Not every run has passed, and it is not part of the release gate | The five [QA assistants](ai-engine/agents.py) (requirements, RCA, payload patterns, release summary, locator suggestion) are fixed rules. They call no model |
| OWASP ZAP scans a test copy of the API ([DAST workflow](docs/DAST.md)) | The payload pattern checker compares text with known patterns. It sends no request |
| A hand-written JSON-RPC [tool server](ai-engine/mcp_server.py) (MCP-style, stdio, 7 tools). It checks its input | The domains borrow terms from NDC, FHIR R4, ISO 20022 and HIPAA. They do not implement them |

**Defect switches:** 29 are listed, 27 of 29 change what an API returns, 2 are planned. A request header turns one on for one request, so a test can prove that it notices the bug. They are off on the public site. The [architecture page](docs/ARCHITECTURE.md) lists them.

**Adding a domain:** the domains share one test harness, but a new one needs small edits in listed core files. See the [domain guide](docs/domain-extension-guide.md).

## How AI was used

I built this project with AI coding agents, mainly Claude, which wrote much of the code, tests and documents. I chose the goal, the five domains and the rules the agents follow, and I decided which findings to fix. The rules are in the repo: every change goes through a pull request and required checks must pass. I reviewed the results and the evidence, not every line of code.

## Test results

**7,803 Pytest, 400 Playwright and 616 Vitest tests passed, with 0 failed and 0 skipped,** on commit `1aae796`, 2 Jan 2027. Source: [CI run 53324930933](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/53324930933) on `main` (jobs backend, frontend, security, regression-fast-lane, e2e and checkpoint all succeeded). The numbers are copied from that run's job logs and kept in a [stored record](docs/archive/README_EVIDENCE_HISTORY.md#record-behind-the-readme-numbers).

- A result is proof only for its own commit. For any other commit, open the [CI runs](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/workflows/ci.yml). For the live site, open its [serving revision](https://qa-intelligence-hub-flax.vercel.app/qa/release/serving-revision).
- Pytest counts a parametrized test once per input, so these are results, not separate tests.
- The Test Evidence & History tab reads the stored evidence of a run. The latest stored file is [`latest_evidence.json`](.qa/evidence/latest_evidence.json); it is refreshed weekly and can be older than the run above.
- Older numbers are in the [evidence history](docs/archive/README_EVIDENCE_HISTORY.md).

## Run it

You need Python 3.13 and Node 24. Both terminals start in the repository root (Linux or macOS).

Terminal 1, API on http://localhost:8000/docs. Without `DATABASE_URL` it uses a local SQLite file:

```bash
cd backend
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
export PYTHONPATH=.:..:../qa-engine:../ai-engine
alembic upgrade head
python -m app.db.init_db
uvicorn app.main:app --reload --port 8000
```

Terminal 2, UI on http://localhost:5173:

```bash
cd frontend
npm ci
npm run dev
```

Windows PowerShell for terminal 1 (not run in CI):

```powershell
cd backend
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
$env:PYTHONPATH=".;..;../qa-engine;../ai-engine"
alembic upgrade head
python -m app.db.init_db
uvicorn app.main:app --reload --port 8000
```

Or everything with Docker, PostgreSQL included. The UI is on http://localhost:3000. The two values are for your machine only (letters, digits, `-` and `_`):

```bash
export POSTGRES_USER=qahub_local
export POSTGRES_PASSWORD=local_demo_only_change_me
docker compose -f docker/compose.portfolio.yaml up --build --wait
```

## Test it

From the repository root, after terminal 1 has made the environment:

```bash
source backend/.venv/bin/activate
pip install -r backend/requirements-dev.txt
python qa-engine/portfolio_demo.py                        # 7 local demo checks, no database
python -m pytest tests/domains tests/contract -q          # no database server needed
```

- **Full Pytest suite:** needs PostgreSQL; use a fresh database for each full run. On SQLite, tests that need PostgreSQL are skipped or fail. Steps: [AGENTS.md, Test](AGENTS.md#test).
- **Browser tests:** need Chromium and a seeded database. Steps are on the same page.

## Known limits

- The default RAG retrieval compares words, not meaning. It refuses some short questions that the documents do answer, and an off-topic question can still get through.
- The Healthcare demo masks only the SSN and the phone number. That is not full de-identification.
- Load tests are small: the nightly run uses 10 users against a local copy, not the live site.
- The tool server answers the MCP 2025-06-18 handshake. It has not been tested with a real MCP client.
- The live site is serverless. The first request after a pause can take several seconds ([measured values](docs/SLO.md)).
- Nothing here is an external security certification. Open gaps are listed in the [threat model](docs/THREAT_MODEL.md).

## Licence

[MIT](LICENSE). To contribute, read [CONTRIBUTING.md](CONTRIBUTING.md). To report a security problem, read [SECURITY.md](SECURITY.md).
