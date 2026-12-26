# QA Intelligence Hub

[![CI Pipeline](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

A test engineering portfolio project: five small demo domains (airline, healthcare, fintech, e-commerce, telecom) in one web app, with the test suites, CI checks and release gate that test them. Built by Madhur Prayag. It is not a commercial product.

**Live demo (read-only): https://qa-intelligence-hub-flax.vercel.app**

![Airline defect catalog in the app: five switchable defects, each with its trigger header and the check that catches it](tests/ui/visual/key_journeys_visual.spec.ts-snapshots/defect-catalog-chromium-linux.png)

*The Airline defect catalog. CI compares the app with this picture, so it follows the current UI.*

## What to look at first

1. The [live demo](https://qa-intelligence-hub-flax.vercel.app): the **Start here** panel has a five-step tour ([walkthrough](docs/DEMO_WALKTHROUGH.md)).
2. The [CI pipeline](.github/workflows/ci.yml) and the [release gate](qa-engine/quality_gate.py): one failed or skipped test blocks the release.
3. The [access matrix](tests/security/test_authz_matrix.py): every API route is called without a login and as every role.
4. The [threat model](docs/THREAT_MODEL.md), with its open gaps and the OWASP Top 10 tables.
5. The [architecture](docs/ARCHITECTURE.md) and the 12 to 15 minute [interview walkthrough](docs/INTERVIEW_DEMO.md).

Every other document is in the [docs index](docs/README.md).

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

I built this project with AI coding agents, mainly Claude. Claude is named as author or co-author in 219 of the 480 commits on main (26 Dec 2026), and it wrote much of the code, the tests and the documents. I chose the goal, the five domains and the rules the agents must follow, and I decided which findings to fix. The rules are in the repo: every change goes through a pull request, required checks must pass, and only I approve a merge or a production deploy. I reviewed the results and the evidence, not every line of code.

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
