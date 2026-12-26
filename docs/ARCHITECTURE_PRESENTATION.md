# QA Intelligence Hub — Architecture Presentation

**Audience:** Senior SDET, Quality Engineering Architect, AI Quality Engineering.  
**Format:** slide-by-slide Markdown deck outline with speaker notes.

## Slide 1 — QA Intelligence Hub
A portfolio Quality Engineering platform with five demo domains: synthetic SUT, API/UI/database testing, AI/RAG evaluation, security, performance, regression, evidence, and CI/CD.

*Speaker note:* A portfolio engineering system connecting the test lifecycle through shared contracts and verifiable evidence.

## Slide 2 — Problem and design principles
- QA evidence is fragmented across application layers, domain systems, AI evaluations, and delivery.
- Pass rate alone cannot represent coverage, groundedness, security, or provenance.
- AI output requires independent evaluation.
- Prefer a modular system with explicit contracts over unrelated demos.

## Slide 3 — High-level architecture

```mermaid
flowchart TB
  UI[React + TypeScript UI on Vercel]
  SUT[FastAPI Synthetic SUT, Vercel function]
  CORE[QA Engine: registry, runner, regression, gate]
  AI[AI Engine: provider interface, RAG, rule-based assistants]
  DOM[Domain Packs: Airline, Healthcare, FinTech, E-commerce, Telecom]
  DB[(Neon PostgreSQL)]
  CI[GitHub Actions and revision-bound evidence]
  UI --> SUT
  UI --> CORE
  SUT --> DB
  CORE --> DOM
  CORE --> AI
  CORE --> CI
  AI --> DOM
```

*Speaker note:* The SUT is synthetic. The QA core and AI engine serve all five domain packs. CI uses its own PostgreSQL container, not the Neon database.

## Slide 4 — Modular core and domain isolation
- One harness (registry, test tooling, RAG, gate) serves every pack.
- Five domain packs contain industry-specific rules and synthetic data.
- A new domain extends the pack contract and needs small edits in listed core files: the registry list, the supported domains in the backend settings, and the lists that sort test results. There is no auto-discovery.

## Slide 5 — Test engineering
- Pytest for API, database, integration, domain, security, and platform behavior.
- Playwright/TypeScript for selected browser journeys.
- Changed-file regression mapping for faster feedback.
- JUnit, coverage and RAG reports, and the ZAP scan, are separate evidence.

*Speaker note:* Impact analysis prioritizes tests; it does not waive mandatory full regression.

## Slide 6 — AI and RAG quality
- Provider interfaces isolate application logic from vendors.
- Ingestion and query planes separate indexing from retrieval/generation.
- Evaluation covers relevance, groundedness, citations, unsupported requests, and refusal behavior.
- CI uses the offline mock provider. An opt-in nightly run evaluates a live Gemini model outside the release gate.

## Slide 7 — Rule-based QA assistants
- Five assistants: RCA, locator suggestion, payload pattern checker, requirement template, release summary.
- They follow fixed rules and call no model.
- Their output is a suggestion: stored example patches are not applied, and the summary is not a release approval.
- A hand-written JSON-RPC tool server (MCP-style, stdio) offers 7 tools and checks the input of each.

## Slide 8 — Security and release governance
- OWASP ZAP dynamic scan of a throwaway API, and CodeQL static analysis.
- Dependabot dependency/workflow update proposals.
- `PRODUCTION_STRICT` quality gate.
- Zero failed or skipped mandatory tests; evidence bound to the exact commit.

## Slide 9 — Demonstration and CI evidence
- Seven-module deterministic portfolio runner.
- CI validates backend, frontend, Playwright, security, and release checkpoint.
- Open the latest green CI run on `main` and read the test count and commit from it. A count belongs to that run only.
- Backend coverage 90.08% (floor 82) and mutation score 80.1% on ten critical modules: local full runs of December 25, 2026 ([QUALITY_METRICS.md](QUALITY_METRICS.md)).

## Slide 10 — Limitations and next steps
- Verify live deployment and serving revision at presentation time.
- Two of the 29 defect switches are planned and do nothing yet.
- Raise the coverage and mutation floors as tests improve; the weakest mutation scores are `flaky_tests.py` and `cli_gate.py`.
- Remove the fixed domain lists so that a pack can register without core edits.
- Add live-model results only from recorded evaluation runs.

*Speaker note:* Distinguish shipped, mock, historical, planned, and currently verified behavior.
