# QA Intelligence Hub — Architecture Presentation

**Audience:** Senior SDET, Quality Engineering Architect, AI Quality Engineering.  
**Format:** slide-by-slide Markdown deck outline with speaker notes.

## Slide 1 — QA Intelligence Hub
A connected, multi-domain Quality Engineering platform: synthetic SUT, API/UI/database testing, AI/RAG evaluation, security, performance, regression, evidence, and CI/CD.

*Speaker note:* A portfolio engineering system connecting the test lifecycle through shared contracts and verifiable evidence.

## Slide 2 — Problem and design principles
- QA evidence is fragmented across application layers, domain systems, AI evaluations, and delivery.
- Pass rate alone cannot represent coverage, groundedness, security, or provenance.
- AI output requires independent evaluation.
- Prefer a modular system with explicit contracts over unrelated demos.

## Slide 3 — High-level architecture

```mermaid
flowchart TB
  UI[React + TypeScript UI]
  SUT[FastAPI Synthetic SUT]
  CORE[QA Engine: registry, runner, regression, gate]
  AI[AI Engine: provider abstraction, RAG, agents]
  DOM[Domain Packs: Airline, Healthcare, FinTech, E-commerce, Telecom]
  DB[(PostgreSQL)]
  CI[GitHub Actions and revision-bound evidence]
  UI --> SUT
  UI --> CORE
  SUT --> DB
  CORE --> DOM
  CORE --> AI
  CORE --> CI
  AI --> DOM
```

*Speaker note:* The SUT is synthetic. The QA core and AI engine provide reusable capabilities across domain packs.

## Slide 4 — Modular core and domain isolation
- Shared orchestration and policy remain domain-independent.
- Five domain packs contain industry-specific rules and synthetic data.
- A new domain should extend the pack contract, not spread conditionals through core code.

## Slide 5 — Test engineering
- Pytest for API, database, integration, domain, security, and platform behavior.
- Playwright/TypeScript for selected browser journeys.
- Changed-file regression mapping for faster feedback.
- JUnit, coverage, DAST, and RAG reports are separate evidence dimensions.

*Speaker note:* Impact analysis prioritizes tests; it does not waive mandatory full regression.

## Slide 6 — AI and RAG quality
- Provider interfaces isolate application logic from vendors.
- Ingestion and query planes separate indexing from retrieval/generation.
- Evaluation covers relevance, groundedness, citations, unsupported requests, and refusal behavior.
- Documented baseline is offline mock mode; live provider credentials are not configured in that baseline.

## Slide 7 — Specialist QA agents
- Defect RCA, UI healing, security, requirement, and reporting support.
- Tool contracts, observability, and authorization boundaries.
- AI proposals still require deterministic validation and evidence.

## Slide 8 — Security and release governance
- DAST and CodeQL static analysis.
- Dependabot dependency/workflow update proposals.
- `PRODUCTION_STRICT` quality gate.
- Zero failed or skipped mandatory tests; evidence bound to the exact commit.

## Slide 9 — Demonstration and CI evidence
- Seven-module deterministic portfolio runner.
- CI validates backend, frontend, Playwright, security, and release checkpoint.
- December 5 evidence: 568 Pytest + 82 Playwright = 650/650 on SHA `9a5d55e2b0f2713afe8f75a5f06472e6da3b1cab`.
- December 9 main CI run #48298262943 passed on SHA `c051c88afa5b0c767de382efe44833a192d1b994`; do not transfer the older test count to that SHA.

## Slide 10 — Limitations and next steps
- Verify live deployment and serving revision at presentation time.
- Capture genuine screenshots from a verified browser session.
- Establish coverage and mutation baselines before setting thresholds.
- Enable private vulnerability reporting in repository settings where available.
- Configure live AI providers only with approved credentials and provider-backed evaluation.

*Speaker note:* Distinguish shipped, mock, historical, planned, and currently verified behavior.
