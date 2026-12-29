# QA Intelligence Hub — System Architecture

The **QA Intelligence Hub** is a portfolio Quality Engineering platform. It has a synthetic system under test (SUT) with five demo domains, and QA tooling around it: automated tests, defects that can be switched on, AI/RAG evaluation, a release quality gate and stored CI evidence.

---

## 1. High-Level Architecture Diagram

Production is one Vercel project (frontend and API on the same address) with a Neon PostgreSQL database. The CI tests run the same code against their own PostgreSQL container and do not use the production database.

```mermaid
graph TD
    BROWSER["Browser"]

    subgraph PROD ["Production (Vercel + Neon)"]
        UI["React 19 frontend, built by Vite<br/>(static files on Vercel)"]
        API["FastAPI backend, Python 3.13<br/>(Vercel function, api/index.py)"]
        DB[("Neon PostgreSQL")]
        UI -->|"HTTP / JSON, same origin"| API
        API -->|"SQLAlchemy 2"| DB
    end

    subgraph SHARED ["Code the backend loads"]
        DOMAINS["5 domain packs (domains/)"]
        QAE["QA engine (qa-engine/)<br/>catalog, regression selector, quality gate rules"]
        AIE["AI engine (ai-engine/)<br/>RAG, evaluators, rule-based QA assistants"]
        PROVIDER["AIProvider interface<br/>(backend/app/core/ai_provider.py)"]
        MOCK["Mock provider (offline)"]
        LIVE["Gemini / Claude / OpenAI (optional)"]
        AIE --> PROVIDER
        PROVIDER --> MOCK
        PROVIDER --> LIVE
    end

    subgraph CI ["GitHub Actions"]
        TESTS["Pytest, Vitest, Playwright<br/>on a PostgreSQL container"]
        GATE["Release quality gate<br/>(qa-engine/cli_gate.py)"]
        MIGRATE["migrate-production workflow<br/>(Alembic)"]
        SMOKE["Post-deploy smoke"]
        TESTS -->|"JUnit, RAG and other reports"| GATE
    end

    BROWSER --> UI
    API --> DOMAINS
    API --> QAE
    API --> AIE
    MIGRATE -->|"before a promotion"| DB
    SMOKE -->|"reads the live site"| UI
    SMOKE --> API
```

A merge to `main` builds a Vercel deployment but does not make it live. Migration, promotion and smoke are separate steps; see [DEPLOYMENT.md, section 7](DEPLOYMENT.md#7-promoting-to-production-8-pm).

---

## 2. Component Breakdown

### A. System Under Test (SUT)
* **Main demo**: Airline flight search, seat booking and simulated payment. A booking, a payment and a cancellation are accepted only before the flight's departure time. Healthcare, FinTech, E-Commerce and Telecom have their own API routes and views.
* **Payments (simulated, nothing is charged)**: 7 payment methods (`CASH`, `CREDIT_CARD`, `CREDIT_CARD_3DS`, `DEBIT_CARD`, `EASY_PAY`, `UPI`, `WALLET`) and 4 simulated 3DS results (`SUCCESS`, `FAILED`, `TIMEOUT`, `CANCELLED`).
* **Database**: PostgreSQL, with schema migrations managed by Alembic. Versions: PostgreSQL 16 in CI, PostgreSQL 18 in Docker Compose. Production uses Neon, whose version is set in Neon and not in this repository. Without `DATABASE_URL`, local development uses a SQLite file.
* **Request tracing**: `ObservabilityMiddleware` gives every request an `X-Request-ID` and logs its duration.

### B. Defect Engineering
A defect switch turns on one intentional bug for one request, so a test can prove that it notices the bug. Send the header `X-Simulate-Defect: <value>`. The switches work only outside production: in production the API drops this header.

The registries list 29 switches, and **27 of 29 switches change behaviour**. The other two, `RAG_UNGROUNDED_CLINICAL_INTERACTION` and `RAG_UNGROUNDED_FINANCIAL_ADVICE`, are planned: they are in the registries, but no code reads them, so the answer is the same with and without the header.

Accepted header value: Airline takes the switch name. Healthcare, FinTech and E-Commerce take the name or the code. Telecom takes the code only.

| Domain | Switch | Code | Defect | State |
| :--- | :--- | :--- | :--- | :--- |
| Airline | `OVERBOOKING_RACE` | none | Seat Inventory Concurrency / Overbooking Bypass | works |
| Airline | `CALCULATION_DRIFT` | none | Financial Fare Calculation Drift | works |
| Airline | `STALE_INVENTORY` | none | Stale Cache Inventory Inconsistency | works |
| Airline | `UPSTREAM_GATEWAY_TIMEOUT` | none | Upstream Payment Gateway Timeout Simulation | works |
| Airline | `SCHEMA_CONTRACT_VIOLATION` | none | API Contract Schema Field Omission | works |
| Healthcare | `PHI_EXPOSURE_UNMASKED_SSN` | `DEF-HC-001` | Unencrypted SSN / PHI Exposure in Patient API | works |
| Healthcare | `FHIR_SCHEMA_VALIDATION_FAILURE` | `DEF-HC-002` | FHIR R4 Schema Contract Validation Bypass | works |
| Healthcare | `CONCURRENT_APPOINTMENT_DOUBLE_BOOKING` | `DEF-HC-003` | Concurrent Practitioner Appointment Double Booking | works |
| Healthcare | `CLINICAL_DOSAGE_ROUNDING_ERROR` | `DEF-HC-004` | Pediatric Drug Dosage Truncation / Arithmetic Drift | works |
| Healthcare | `RAG_UNGROUNDED_CLINICAL_INTERACTION` | `DEF-HC-005` | Ungrounded Off-Label Clinical Drug Interaction Claim | planned |
| Healthcare | `IDOR_PATIENT_RECORD_ACCESS` | `DEF-HC-006` | Insecure Direct Object Reference (IDOR) Patient Record Access | works |
| FinTech | `DOUBLE_DEBIT_RACE` | `DEF-FT-001` | Concurrent Transfer Double Debit / Balance Invariant Violation | works |
| FinTech | `PRECISION_ROUNDING_DRIFT` | `DEF-FT-002` | Foreign Exchange Cent Rounding Drift | works |
| FinTech | `KYC_TIER_LIMIT_BYPASS` | `DEF-FT-003` | KYC Tier Daily Transfer Limit Bypass | works |
| FinTech | `FRAUD_VELOCITY_BYPASS` | `DEF-FT-004` | Fraud Velocity Limit Bypass | works |
| FinTech | `RAG_UNGROUNDED_FINANCIAL_ADVICE` | `DEF-FT-005` | Ungrounded Financial Compliance / Tax Advice Claim | planned |
| FinTech | `IDOR_ACCOUNT_STATEMENT_ACCESS` | `DEF-FT-006` | Insecure Direct Object Reference (IDOR) Bank Statement Access | works |
| E-Commerce | `OVERSELLING_RACE` | `DEF-EC-001` | Flash Sale Overselling Concurrency Race | works |
| E-Commerce | `PROMO_STACKING_EXPLOIT` | `DEF-EC-002` | Discount Promo Code Stacking Exploit | works |
| E-Commerce | `PRICE_TAMPERING_INJECTION` | `DEF-EC-003` | Client-Side Cart Item Price Tampering | works |
| E-Commerce | `ORDER_STATE_DESYNC` | `DEF-EC-004` | Order State Machine Transition Desynchronization | works |
| E-Commerce | `STALE_CART_INVENTORY` | `DEF-EC-005` | Stale Distributed Cart Cache Inconsistency | works |
| E-Commerce | `REFUND_DOUBLE_CREDIT` | `DEF-EC-006` | Concurrent Refund Double Credit Disbursement | works |
| Telecom | `SIM_SWAP_RACE` | `DEF-TC-001` | Two SIMs stay active after a SIM swap | works |
| Telecom | `CDR_OVERAGE_MISCALCULATION` | `DEF-TC-002` | Data overage is rounded up to whole gigabytes before pricing | works |
| Telecom | `UNAUTHORIZED_ROAMING_LEAK` | `DEF-TC-003` | A roaming record is rated for a line that may not roam | works |
| Telecom | `DOUBLE_BILLING_CDR_RACE` | `DEF-TC-004` | The same usage record is billed twice | works |
| Telecom | `INVALID_STATE_TRANSITION` | `DEF-TC-005` | A cancelled or barred line goes back to active | works |
| Telecom | `CDR_PII_UNMASKED_LOG` | `DEF-TC-006` | The subscriber answer exposes unmasked MSISDN and IMSI | works |

Sources: `backend/app/domains/airline/defects.py` for Airline, `domains/<id>/defects.py` for the other four. `tests/unit/test_architecture_defects.py` fails when this table and the registries differ.

The codes `DEF-001` to `DEF-005` are **not** switches. They are five stored airline examples (listed in `domains/airline/domain_pack.py`, patches in `qa-engine/remediation.py`) that the RCA assistant uses.

### C. AI Engine & RAG
* **Ingestion**: each domain pack's policy texts are split into windows of 150 words with 30 words of overlap, turned into vectors and kept in memory, tagged with their domain.
* **Query**: cosine similarity picks the best chunks above a minimum score, the answer cites them, and a question with no matching chunk is refused. Questions and chunks that carry known prompt-injection patterns are blocked.
* **Evaluation**: `ai-engine/run_rag_benchmark.py` scores groundedness, context relevance, citation accuracy and truthful refusal on a fixed question set.
* **5 rule-based QA assistants (no model is called)**, in `ai-engine/agents.py`:
  * RCA assistant (`DefectRCAAgent`): matches a pasted log against fixed rules and gives a probable cause, a severity and a next step. For the stored examples it can show a stored example patch, which is not applied.
  * Requirement assistant (`RequirementAgent`): fills a fixed template with three acceptance criteria and three scenarios.
  * Payload pattern checker (`SecurityTestingAgent`): searches a payload for known patterns. It sends no HTTP request.
  * Release summary (`ReportingAgent`): fills a template from the numbers it is given. It is not a release approval.
  * Locator suggestion (`UIHealingAgent`): suggests a Playwright locator for a broken one, to be reviewed before use.
* **Tool server** (`ai-engine/mcp_server.py`): a hand-written JSON-RPC server over stdio, MCP-style, with 7 tools.

### D. Quality Gate
* `qa-engine/quality_gate.py` compares measured results with a policy (`PRODUCTION_STRICT`, `STAGING_STANDARD`, `DEV_PR_FAST`) and passes or fails with the list of violations.
* In CI, `cli_gate.py` reads the real reports of the run: JUnit results, the payload pattern report, the RAG benchmark, flaky-test quarantine and requirement traceability. A run without test results fails. The later `checkpoint` job fails when a required report is missing.
* The gate form in the app is a simulation on typed numbers. It approves nothing.

### E. Security scans
* The real dynamic scan is OWASP ZAP against a throwaway copy of the API ([DAST.md](DAST.md)). CodeQL, Gitleaks, dependency audits and API fuzzing run in their own CI jobs.

---

## 3. Domain Pack Model

Five domain packs share one harness: the same pack contract, registry, test tooling, RAG pipeline and quality gate.

```mermaid
graph TD
    subgraph CORE ["Shared harness"]
        DREG["Domain registry (domain_registry.py)"]
        POM["Playwright base page (BasePage.ts)"]
        FCT["Base data factories (base_factories.py)"]
        VRAG["RAG pipeline with a domain filter (rag.py)"]
        SECA["Rule-based QA assistants (agents.py)"]
        QG["Release quality gate (quality_gate.py)"]
        LOAD["In-process benchmark (load_generator.py)"]
    end

    subgraph DOMAINS ["Domain packs (synthetic demos)"]
        AIR["Airline / NDC (domains/airline)"]
        HLTH["Healthcare / FHIR (domains/healthcare)"]
        FIN["FinTech / Digital Banking (domains/fintech)"]
        ECOM["E-Commerce / Retail (domains/ecommerce)"]
        TEL["Telecom / 5G Mobile (domains/telecom)"]
    end

    AIR -.-> CORE
    HLTH -.-> CORE
    FIN -.-> CORE
    ECOM -.-> CORE
    TEL -.-> CORE
```

### Key Multi-Domain Rules
1. **Shared tooling**: Playwright base classes, RAG pipeline, evaluators, assistants and quality gate exist once and serve every pack.
2. **Domain rules in the pack**: business rules, synthetic data and knowledge texts live in `domains/<domain_id>/`. API routes, tables and views for a domain are in `backend/app/` and `frontend/src/`.
3. **Adding a pack needs small core edits**: the registry loads a fixed list of packs, and the backend settings, test catalog and evidence reports keep their own domain lists. The [Domain Extension Guide](domain-extension-guide.md) names each file.
4. **Default domain**: the `QA_DOMAIN` environment variable is read at startup (default `airline`; an unknown value stops the app). There is no runtime switch: a caller passes `domain` per request.
5. **Synthetic data only**: entities and workflows are made up. They borrow terms from public standards (IATA NDC, HL7 FHIR R4, ISO 20022, 3GPP) and do not claim conformance or certification.

### Users and record owners

Sign-in uses the code-defined demo users (`DEMO_USERS` in
`backend/app/core/auth.py`; ids 101, 201, 301, 401). A token's `sub` is the
demo user's id, and every route that creates an owned record sets
`owner_user_id` from that token (or leaves it NULL).

The `users` table (`backend/app/models/user.py`, migration `e6f7a8b9c0d1`)
mirrors those demo users: `id` (the demo user id, not generated), `email`
(unique), `name`, `role`, `source` (`demo`, or `legacy` for an owner id that
older rows held before the table existed) and `created_at` (timestamptz). It
stores no passwords; authentication does not read it.

`owner_user_id` on `bookings`, `healthcare_patients`, `fintech_accounts`,
`telecom_subscribers` and `ecommerce_orders` is a foreign key to `users.id`
with `ON DELETE RESTRICT`, so a record can never name an owner that does not
exist, and a user who still owns records cannot be deleted. Seeds that write
owned rows add the demo users first (`backend/app/db/seed_users.py`,
insert-only). A test identity with another id needs a `users` row before it
writes owned records.

---

## 4. Demonstration Runner (`portfolio_demo.py`)

`python qa-engine/portfolio_demo.py` runs seven checks in memory on synthetic data and exits non-zero when one fails. It touches no deployment and no production data.
- **Module 1**: Multi-domain registry and per-request domain selection.
- **Module 2**: Synthetic data generation in the 5 domain packs.
- **Module 3**: Defect catalogs of the 5 domain packs (29 entries; it counts them and does not run them).
- **Module 4**: RAG answer with citations, and refusal of a question from another domain.
- **Module 5**: Rule-based QA assistants (RCA, locator suggestion, release summary).
- **Module 6**: Regression selector.
- **Module 7**: Quality gate rules (`PRODUCTION_STRICT`) on fixed sample numbers.

To add a domain, see the [Domain Extension Guide](domain-extension-guide.md) and the step-by-step [onboarding checklist](FDE_ONBOARD_A_DOMAIN.md).

---

## 5. Architectural Trade-Offs & Decisions

### Modular Monolith vs. Microservices
The SUT, the QA engine and the AI engine run as one backend:
- **Simple test setup**: tests call the app in process, with no network between services and nothing to orchestrate.
- **Transactions**: a booking and its seat count change in one PostgreSQL transaction.
- **Boundaries**: domain rules stay in `domains/<domain_id>/`. A pack could move to its own service later, but its routes, tables and shared lists would have to move with it.

### Separation of SUT and AI
- Flight search, booking and payment do not call an AI provider, so a provider outage does not stop them.
- RAG, evaluation and the assistants sit beside the SUT and read from it.

---

## 6. Technology Selection Rationale

| Layer | Chosen Technology | Engineering Rationale |
| :--- | :--- | :--- |
| **Backend** | **Python 3.13 + FastAPI** | OpenAPI 3.1 schema generated from the code, Pydantic v2 validation, and the same language as the test and AI tooling. |
| **Database** | **PostgreSQL + SQLAlchemy 2** | Transactions, foreign keys and check constraints, row locks for seat counts, and versioned Alembic migrations. |
| **Frontend** | **React 19 + TypeScript + Vite** | Typed components, API types generated from the OpenAPI schema, and a static build that Vercel can serve. |
| **UI Automation** | **Playwright + TypeScript** | Auto-waiting, isolated browser contexts, network mocking, traces, and page objects shared by the domains. |
| **API Testing** | **Pytest + TestClient** | In-process and fast, with fixtures, parameters and JUnit XML for the CI gate. Current results are in Test Explorer and the CI runs. |
| **AI Abstraction** | **Provider interface** | One interface for Gemini, Claude, OpenAI and an offline mock, chosen with `AI_PROVIDER`. |

---

## 7. AI & RAG Quality Evaluation Strategy

AI answers are scored by rules, not by exact string comparison:
- **Groundedness**: the share of the answer's claims that the retrieved text supports.
- **Context relevance**: how well the retrieved text matches the question.
- **Citation accuracy**: whether the answer cites the expected document.
- **Truthful refusal**: whether a question without evidence is refused.
- **Retrieval**: document recall at k and mean reciprocal rank against the expected document.
- **Question set**: `ai-engine/rag_dataset.py` labels its questions with ten categories: STANDARD, DOMAIN_SPECIFIC, PARAPHRASED, MULTI_STEP, AMBIGUOUS, UNSUPPORTED, ADVERSARIAL, HALLUCINATION_PROBE, CITATION_TEST and REFUSAL_TEST. The set is small, so its scores show regressions and do not rank models.
- **Offline by default**: CI uses the mock provider and mock vectors (word hashing), so results repeat exactly. A separate opt-in workflow evaluates a live Gemini model ([LLM_EVAL.md](LLM_EVAL.md)); it is not part of the release gate.

---

## 8. Scripted Pipeline Runner

`qa-engine/orchestrator.py` is a scripted pipeline runner for local use. It runs a fixed list of steps in a fixed order, and no step calls a language model:
- **Steps**: discover, plan, pytest, Playwright (optional), collect evidence, payload pattern check, template patch check (optional), quality gate.
- **Test catalog**: `qa-engine/catalog_manager.py` lists the collected tests in `tests/catalog/master_catalog.json` with a domain and a layer. An entry is a collected test, not a passed test.
- **Evidence**: `qa-engine/evidence_engine.py` turns JUnit and Playwright reports into records with a commit SHA.
- **Gate**: the RAG scores come from the benchmark report of the same commit. Without that report they count as "not measured" and the gate fails. A payload pattern check that gives no usable report counts as "not evaluated", and the gate fails too.
- **Limits**: it applies no patch, merges nothing and deploys nothing. Releases are decided by the CI jobs and the steps in [DEPLOYMENT.md](DEPLOYMENT.md), not by this runner.

`qa-engine/trace_verifier.py` is a separate offline check: it reads one synthetic, normalized airline order-change trace (JSON) and reports whether the request, the response and the final state match the intended change. Only its unit tests use it; no route, pipeline step or CI gate calls it.

---

## 9. Autonomous delivery design (planned)

The next architecture extends the existing engines with trusted requirement
intake, durable delivery state, scoped agent work, independent evidence
verification and protected candidate release. It does not replace the
scripted runner in section 8 or the current Vercel/Neon topology. The proposed
pipeline and its trust boundaries are documented in
[AUTONOMOUS_DELIVERY.md](AUTONOMOUS_DELIVERY.md#3-proposed-delivery-architecture-and-trust-boundaries).

Isolated workers and test runners must never receive production credentials.
Only the approved protected release workflow may perform a real promotion,
and only after fresh exact-SHA evidence and the existing authorization gates.
Production monitoring feeds deduplicated incidents and bounded correction
proposals back into that same workflow. These are target capabilities, not
claims that the corresponding modules, credentials or automated release are
already implemented or enabled.
