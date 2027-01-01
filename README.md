# QA Intelligence Hub

[![CI Pipeline](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

**A production-oriented quality engineering portfolio by Madhur Prayag.** Five synthetic business domains (airline, healthcare, fintech, e-commerce and telecom) share one tested FastAPI/React application, PostgreSQL data store, evidence catalog and gated GitHub Actions delivery pipeline. This is a portfolio demo, not a commercial service.

**[Live demo (read-only)](https://qa-intelligence-hub-flax.vercel.app)** · **[Engineering & Release Overview](https://qa-intelligence-hub-flax.vercel.app/?tab=qa-platform&subtab=engineering)** (available after this revision is promoted) · **[Test Evidence & History](https://qa-intelligence-hub-flax.vercel.app/?tab=qa-platform&subtab=tests)** (proof/history enhancement available after promotion) · [GitHub Actions](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions) · [Serving revision](https://qa-intelligence-hub-flax.vercel.app/qa/release/serving-revision)

## Five-minute interview walkthrough

| Question | What to inspect |
|---|---|
| What business problem does it solve? | A single test harness exercises five domains and intentional failure modes. See [architecture](docs/ARCHITECTURE.md) and [demo walkthrough](docs/DEMO_WALKTHROUGH.md). |
| How are changes validated? | [CI pipeline](.github/workflows/ci.yml), [release gate](qa-engine/quality_gate.py) and [requirement coverage](COVERAGE_MATRIX.md). Required release checks fail closed; a skipped or failed test is not a pass. |
| Can I see results? | Engineering & Release Overview connects stored run evidence, readiness, revision comparison and measured historical metrics. [Test Evidence & History](docs/TEST_EVIDENCE_AND_HISTORY.md) distinguishes runner results from assertion proof, retained attempts and revision comparisons. Missing required proof remains a blocker; historical raw PASS is not semantic proof. Run Explorer and QA Value provide detail. |
| How are security and recovery handled? | [Authorization matrix](tests/security/test_authz_matrix.py), [threat model](docs/THREAT_MODEL.md), [deployment runbook](docs/DEPLOYMENT.md) and native workflow evidence. Production promotion is separately gated and may lag main. |

**Recent verified candidate evidence (1 Jan 2027):** [PR #407](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/pull/407) exact tested revision `b68e4e6f2bc3` passed [7,058 Pytest + 394 Chromium + 597 Vitest](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/53085864616) and [1,552 additional browser executions](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/53085864601), with zero failed or flaky required tests. These results belong to that candidate, not every revision or the currently serving site. See the dated stored-evidence record below and open the actual GitHub runs for newer results.

![Airline defect catalog in the app: five switchable defects, each with its trigger header and the check that catches it](tests/ui/visual/key_journeys_visual.spec.ts-snapshots/defect-catalog-chromium-linux.png)

*The Airline defect catalog visual baseline. CI compares the app with this checked image.*

The longer [interview walkthrough](docs/INTERVIEW_DEMO.md) and [docs index](docs/README.md) explain the implementation and limits in more detail.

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

I built this project with AI coding agents, mainly Claude. Claude is named as author or co-author in 219 of the 480 commits on main (26 Dec 2026), and it wrote much of the code, the tests and the documents. I chose the goal, the five domains and the rules the agents must follow, and I decided which findings to fix. The rules are in the repo: every change goes through a pull request, required checks must pass, and exact owner approval remains required until an independently verified owner-scoped policy is activated. I reviewed the results and the evidence, not every line of code.

## Test results

**5,362 passed, 0 failed, 0 skipped** on commit `cee1808`, 20 Dec 2026: 5,197 Pytest and 165 Playwright results. Source: [CI run 50598718787](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/50598718787), with its [stored record](docs/archive/README_EVIDENCE_HISTORY.md#record-behind-the-readme-numbers).

- These are results, not separate tests. They come from **2,616 distinct tests**: a parametrized test counts once per input, and the access matrix alone gives 1,041 results.
- The same run also passed 385 frontend unit tests (Vitest). They are not in the totals above.
- A result is proof only for its own commit. The newest stored run is in [`latest_evidence.json`](.qa/evidence/latest_evidence.json). For other commits, open the [CI runs](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/workflows/ci.yml). For the live site, open its [serving revision](https://qa-intelligence-hub-flax.vercel.app/qa/release/serving-revision).
- The [catalog tool](qa-engine/catalog_manager.py) counts the tests in the current code. Its total differs: the code is newer, and it leaves out some tests that are defined only on PostgreSQL. Older numbers are in the [evidence history](docs/archive/README_EVIDENCE_HISTORY.md).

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
