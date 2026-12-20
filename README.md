# QA Intelligence Hub

[![CI Pipeline](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/workflows/ci.yml/badge.svg)](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.13+](https://img.shields.io/badge/python-3.13+-blue.svg)](https://www.python.org/)
[![React 19](https://img.shields.io/badge/react-19.2-61dafb.svg)](https://react.dev/)
[![Playwright](https://img.shields.io/badge/playwright-v1.50+-2EAD33.svg)](https://playwright.dev/)
[![Docker Ready](https://img.shields.io/badge/docker-compose-2496ED.svg)](docker/compose.portfolio.yaml)
[![Quality Gate: Strict](https://img.shields.io/badge/quality%20gate-PRODUCTION__STRICT-brightgreen.svg)](qa-engine/quality_gate.py)

## Reviewer quick start

- [Architecture](docs/ARCHITECTURE.md) · [Deployment/local setup](docs/DEPLOYMENT.md) · [Demo walkthrough](docs/DEMO_WALKTHROUGH.md)
- [Interview demonstration](docs/INTERVIEW_DEMO.md) · [Architecture presentation](docs/ARCHITECTURE_PRESENTATION.md) · [Interview questions](docs/INTERVIEW_QUESTIONS.md)
- [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Test quality metrics](docs/QUALITY_METRICS.md)
- [All docs, grouped (docs index)](docs/README.md) · [Agent guide](AGENTS.md)

**Start here:** the live app opens with a "Start here" panel (what the site is, who built it, a 5-step tour); the header's **Start here** button reopens it. See the [demo walkthrough](docs/DEMO_WALKTHROUGH.md#start-here) and its [screenshots](docs/DEMO_WALKTHROUGH.md#screenshots).

![QA platform architecture overview](tests/ui/visual/key_journeys_visual.spec.ts-snapshots/qa-platform-overview-chromium-linux.png)

**Deterministic demo:** `python qa-engine/portfolio_demo.py` (add `--json` for machine-readable output). See the walkthrough for setup and demo boundaries.

A portfolio Quality Engineering platform with a production deployment on Vercel. It shows test architecture across UI, REST API, Database Invariants, AI/RAG Evaluation, Agentic QA, DAST Security, Performance Benchmarking, Defect Engineering, Multi-Signal Release Quality Gates, and CI/CD.

It is a portfolio project built to show Senior SDET and quality-platform architecture work, not a commercial product. A hardening review on December 14, 2026 found open items in data correctness, security testing, observability, and docs. They are being fixed in pull requests on this repository.

> **Verified production release CI (2026-12-05)**: [GitHub Actions run #47537805885](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/47537805885) passed on `9a5d55e2b0f2713afe8f75a5f06472e6da3b1cab`: **568/568 Pytest + 82/82 Playwright = 650/650 tests**, with zero failures or skips. All five required CI jobs succeeded.
>
> **Production verification (2026-12-09)**: [PR #30](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/pull/30) is merged and live. Vercel reports READY; the live [health](https://qa-intelligence-hub-flax.vercel.app/health) and [serving revision](https://qa-intelligence-hub-flax.vercel.app/qa/release/serving-revision) endpoints confirm production health and the exact release SHA.
>
> **Release gate**: Require all mandatory backend, frontend, Playwright, security, and checkpoint jobs to pass, with zero failed or skipped mandatory tests and evidence bound to the exact revision. A green check for an earlier commit is not evidence for a later one.
>
> **Current CI and stored evidence**. [December 20 CI](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/50594528531) passed on `9936b1b`. The latest committed execution snapshot records **5,297 passed tests** from [December 17 CI](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/50133650596) on `c5d9e72`. The Test Explorer flags historical or unknown evidence when it cannot match the snapshot to the serving revision. Release decisions require CI evidence for the release revision.
>
> **AI provider mode**: Tests and CI use `HERMETIC_OFFLINE_MOCK`, a deterministic offline mock; the backend also defaults to the mock provider when `AI_PROVIDER` is not set. Separately, an opt-in workflow ([`nightly-llm-eval.yml`](.github/workflows/nightly-llm-eval.yml)) runs the RAG benchmark against a live model, Gemini on the free tier by default (`GEMINI_API_KEY`), with a cost budget and an 80% case pass-rate target ([`.qa/live-llm-eval.json`](.qa/live-llm-eval.json)). This live eval is not part of the release gate, and recent runs have not all met the target. Claude and OpenAI providers exist in code but no workflow uses them by default.
>
> **Portfolio Architecture**: **Reusable QA Platform Core + Pluggable Multi-Domain Packs**. Five industry domain packs (Airline/NDC, Healthcare/FHIR, FinTech/Banking, E-Commerce/Retail, and Telecom/5G Mobile) operate as distinct, isolated domain plugins under a unified test harness without modifying the platform core. Features dynamic runtime domain selection via `QA_DOMAIN` and an automated end-to-end Portfolio Demonstration CLI (`qa-engine/portfolio_demo.py`). All test data, schemas, and workflows are 100% synthetic public standards; zero proprietary employer data.

---

## 🏗️ Architecture Overview

```
                      ┌────────────────────────────────────────┐
                      │          QA INTELLIGENCE HUB           │
                      └───────────────────┬────────────────────┘
                                          │
       ┌──────────────────────────────────┼──────────────────────────────────┐
       ▼                                  ▼                                  ▼
┌──────────────┐                 ┌─────────────────┐                ┌──────────────────┐
│  SUT Engine  │                 │    QA Engine    │                │    AI Engine     │
├──────────────┤                 ├─────────────────┤                ├──────────────────┤
│ - Flights    │                 │ - Test Runner   │                │ - Provider Layer │
│ - Bookings   │                 │ - Regression    │                │ - RAG Pipeline   │
│ - 3DS ACS    │                 │ - Quality Gate  │                │ - 10D Eval Suite │
│ - Defect Sw. │                 │ - Evidence Hub  │                │ - Vector Index   │
└──────┬───────┘                 └────────┬────────┘                └────────┬─────────┘
                                          │
                                          ▼
                             ┌─────────────────────────┐
                             │   AGENT ORCHESTRATOR    │
                             │ (Specialist QA Agents)  │
                             └────────────┬────────────┘
                                          │
       ┌──────────────────┬───────────────┴───────────────┬──────────────────┐
       ▼                  ▼                               ▼                  ▼
┌──────────────┐   ┌──────────────┐                ┌──────────────┐   ┌──────────────┐
│ Requirement  │   │  Defect RCA  │                │   Security   │   │  Reporting   │
│    Agent     │   │    Agent     │                │  DAST Agent  │   │ Release Sign │
└──────────────┘   └──────────────┘                └──────────────┘   └──────────────┘
                                          │
                                          ▼
                      ┌────────────────────────────────────────┐
                      │    FastMCP Server (JSON-RPC Tools)     │
                      │  7 Standardized Agent Tools & Skills   │
                      └───────────────────┬────────────────────┘
                                          │
       ┌──────────────────────────────────┴──────────────────────────────────┐
       ▼                                                                     ▼
┌──────────────────────────────┐                       ┌──────────────────────────────┐
│  Single Pane React 19 UI     │                       │     GitHub Actions CI/CD     │
│  - SUT Aviation Booking      │                       │  - Revision-Bound CI Checks   │
│  - AI Evaluation & RAG Lab   │                       │  - PostgreSQL Service Cont.  │
│  - DAST Security Auditor     │                       │  - Strict Gate Step Summary  │
│  - Test Runner & Impact Sim  │                       │  - Playwright E2E Headless   │
│  - Capability & Evidence Hub │                       │  - Frontend Lint & TS Build  │
└──────────────────────────────┘                       └──────────────────────────────┘
```

---

## ⚡ Key Platform Capabilities

| Capability | Implementation & Technology | Location |
|---|---|---|
| **Master Agent Orchestrator** | Full closed-loop autonomous execution cycle (Discover -> Plan -> Execute -> Evidence -> Security -> Quality Gate) | [`qa-engine/orchestrator.py`](qa-engine/orchestrator.py) |
| **Master Capability Inventory** | Catalog manager generating one entry per collected test (5,325 at `9936b1b` across 12 layers, 5 domains + platform), with status computed from committed CI evidence; `--check` fails CI when it is out of date | [`qa-engine/catalog_manager.py`](qa-engine/catalog_manager.py) |
| **Structured Evidence Engine** | Machine-readable execution telemetry records with pass rates, assertion traces, and commit SHA | [`qa-engine/evidence_engine.py`](qa-engine/evidence_engine.py) |
| **Multi-Domain Architecture** | Pluggable Domain Packs for Airline (NDC), Healthcare (HL7 FHIR), FinTech (ISO 20022), E-Commerce (Retail), and Telecom (5G Mobile) with `QA_DOMAIN` switching | [`domains/`](domains/) |
| **System Under Test (SUT)** | Realistic Airline NDC booking, seat inventory, 7 payment methods, 3DS challenge | [`backend/app/routers/`](backend/app/routers/) |
| **Defect Injection Engine** | 29 documented defect switches across Airline (5), Healthcare (6), FinTech (6), E-Commerce (6), and Telecom (6) | Airline: [`backend/app/domains/airline/defects.py`](backend/app/domains/airline/defects.py); other domains: `domains/<domain>/defects.py` |
| **Database Validation** | Constraints, foreign key cascades, rollback isolation, atomic inventory deduction | [`tests/database/`](tests/database/) |
| **Regression Selector** | PR git diff impact analyzer mapping changed files to targeted test suites | [`qa-engine/regression_selector.py`](qa-engine/regression_selector.py) |
| **AI / RAG Architecture** | Dual-plane RAG (Ingestion & Query) with provider abstraction (Gemini, Claude, OpenAI, Mock) | [`ai-engine/`](ai-engine/) |
| **10D RAG Evaluation Suite** | 10-dimensional evaluation dataset covering standard, adversarial, hallucination probes, and refusal | [`ai-engine/rag_dataset.py`](ai-engine/rag_dataset.py) |
| **Agentic QA** | 5 Specialist Agents (`Requirement`, `DefectRCA`, `SecurityTesting`, `Reporting`, `UIHealing`) | [`ai-engine/agents.py`](ai-engine/agents.py) |
| **Self-Healing UI** | Automated Playwright locator recovery analyzing failure traces and synthesizing W3C ARIA roles | [`ai-engine/agents.py`](ai-engine/agents.py) |
| **MCP Integration** | FastMCP server exposing 7 standardized tools with schema validation | [`ai-engine/mcp_server.py`](ai-engine/mcp_server.py) |
| **Security Testing (DAST)** | Automated OWASP Top 10, IDOR, SQLi, XSS, PCI DSS PAN masking, Prompt Injection | [`tests/security/`](tests/security/) |
| **High-Concurrency Load** | Async load engine + Locust NDC user journey scenario collecting p50/p90/p95/p99 & RPS | [`qa-engine/load_generator.py`](qa-engine/load_generator.py) |
| **Nightly Performance Smoke** | Scheduled Locust run against a local SUT + Postgres, gated by per-endpoint p95/failure-ratio thresholds in `.qa/perf-thresholds.json` | [`docs/NIGHTLY_CHECKS.md`](docs/NIGHTLY_CHECKS.md) |
| **Live LLM Evaluation (opt-in)** | Nightly RAG benchmark against a real model with a hard per-run cost budget; skips cleanly without an API key | [`docs/NIGHTLY_CHECKS.md`](docs/NIGHTLY_CHECKS.md) |
| **Release Quality Gate** | Multi-signal evaluator with configurable policy tiers & PostgreSQL audit history | [`qa-engine/quality_gate.py`](qa-engine/quality_gate.py) |
| **Portfolio Demo CLI** | Unified 7-module automated demonstration runner validating senior QE architecture across 5 domains | [`qa-engine/portfolio_demo.py`](qa-engine/portfolio_demo.py) |
| **Executive Sign-Off** | AI-generated GO/NO-GO release governance report with risk analysis table | [`backend/app/routers/qa/pipeline.py`](backend/app/routers/qa/pipeline.py) |

---

## 🧪 Test Pyramid

The capability catalog contains **5,325 collected entries** across 12 layers. The [committed execution snapshot](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/50133650596) records **5,297 passing test results** from its own tested revision. The catalog tracks capabilities and the snapshot records execution outcomes.

```
tests/
├── unit/             # Multi-domain registry, portfolio runner, data factories, pure validation
├── api/              # SUT endpoints, quality gate REST APIs, QA platform routers
├── ui/               # Playwright TypeScript E2E suite with Page Object Models
├── contract/         # OpenAPI schema compliance & contract testing
├── database/         # PostgreSQL schema invariants, foreign keys, atomic mutations
├── ai/               # LLM provider fallback, 10-dimensional RAG evaluation audit
├── agents/           # Specialist agent benchmarking, tool guardrails, report generation
├── security/         # DAST vulnerabilities, SQL injection, XSS, PCI DSS masking
├── performance/      # Concurrent p95 latency thresholds (<250ms), load test suite
├── domains/          # Multi-domain pack isolation: Airline, Healthcare, FinTech, E-Commerce, Telecom
└── regression/       # PR diff impact analysis, multi-domain patterns, tag registry
```

### Running Tests & Portfolio Demonstration Locally:

```bash
# 1. Run Master Autonomous Orchestrator Closed-Loop (All phases & Quality Gate)
python qa-engine/orchestrator.py

# 2. Run Complete Portfolio Demonstration (7 QE Modules, <300ms)
python qa-engine/portfolio_demo.py

# 3. Run All Backend Pytest Automated Tests
pytest -q

# 4. Run Targeted Domain or Layer Test Suites
pytest tests/domains/airline/ -v
pytest tests/domains/healthcare/ -v
pytest tests/domains/fintech/ -v
pytest tests/domains/ecommerce/ -v
pytest tests/domains/telecom/ -v
pytest tests/ai/test_rag_comprehensive_audit.py -v
pytest tests/security/ -v
pytest tests/database/ -v

# 5. Run Playwright E2E UI Suite (Headless)
npx playwright test
```

---

## 🚀 Quickstart

### Option 1: Docker Compose (Full-Stack 3-Tier)
Spins up PostgreSQL 18, FastAPI Backend, and Nginx-served React Frontend:

```bash
docker compose -f docker/compose.portfolio.yaml up --build -d
```
- **Web Dashboard**: http://localhost:3000
- **API Swagger Docs**: http://localhost:8000/docs
- **Health Endpoint**: http://localhost:8000/health (liveness) and http://localhost:8000/health/ready (readiness, checks the database; see [docs/SLO.md](docs/SLO.md))

### Option 2: Local Developer Mode

```bash
# 1. Start Backend (falls back automatically to in-memory SQLite if DATABASE_URL is unset)
cd backend
python -m venv .venv
source .venv/bin/activate  # Or .venv\Scripts\activate on Windows
pip install -r requirements.txt
PYTHONPATH=.:../qa-engine:../ai-engine uvicorn app.main:app --reload --port 8000

# 2. Start Frontend
cd ../frontend
npm install
npm run dev
# App runs at http://localhost:5173
```

---

## 🌐 Production Deployment

The active production topology is a **unified Vercel deployment** serving the React frontend and FastAPI API from the same project, backed by Neon PostgreSQL. The canonical production alias is:

**https://qa-intelligence-hub-flax.vercel.app**

Verified release baseline ([PR #30](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/pull/30), deployed December 5; live checks repeated December 9, 2026):
- **Release SHA:** `9a5d55e2b0f2713afe8f75a5f06472e6da3b1cab`. Check the live [serving revision](https://qa-intelligence-hub-flax.vercel.app/qa/release/serving-revision) for the deployed SHA.
- **Release CI:** [GitHub Actions run #47537805885](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/47537805885) passed frontend, backend, Playwright E2E, security, and checkpoint jobs. **568 Pytest + 82 Playwright = 650/650 passed**, zero failures or skips.
- **AI mode:** `HERMETIC_OFFLINE_MOCK`; live providers were not part of this release check (the live Gemini eval runs separately, as described above).
- **Live checks:** The production health endpoint returned healthy, and the serving-revision endpoint returned the exact verified SHA.

This baseline report is not external OWASP or PCI DSS certification. Mutating E2E tests remain restricted to isolated environments.

### Current repository evidence

- **Committed Test Explorer snapshot**. [December 17 CI](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/50133650596) recorded 5,132 Pytest and 165 Playwright passes on `c5d9e72`, with zero failed or skipped tests. CI generated the snapshot from JUnit XML and Playwright JSON.
- **Capability catalog**. At `9936b1b`, the catalog contains 5,325 entries, with 5,236 VERIFIED and 89 UNVERIFIED against the committed snapshot.

Legacy deployment references elsewhere in the repository are historical or alternate deployment configurations; they are not the authoritative current topology.

Complete deployment runbook and environment-variable reference: [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md).

## 📖 Engineering Documentation

- [Documentation index (every doc, grouped)](docs/README.md)
- [Architecture & Data Flow Diagrams](docs/ARCHITECTURE.md)
- [Production Deployment Runbook](docs/DEPLOYMENT.md)
- [Domain Pack Extension Guide](docs/domain-extension-guide.md)
- [Project Roadmap & Milestones](docs/ROADMAP.md)
- [Public API Security & Permission Inventory](docs/SECURITY_ENDPOINT_INVENTORY.md)
- [Agent guide: how to run, test and contribute](AGENTS.md)
- [Engineering Principles](docs/ENGINEERING_PRINCIPLES.md)
