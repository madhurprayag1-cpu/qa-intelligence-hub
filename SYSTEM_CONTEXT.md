# System Context — QA Intelligence Hub

## Purpose
Provide an auditable quality-engineering platform for UI/API/database tests, security checks, AI/RAG evaluation, release evidence, and risk-based release decisions.

## Who it is for (personas and value)
This is a personal portfolio project, not a commercial product. It has no customers, no paid service and no support commitment. It shows engineering practices (CI gates, revision-bound evidence, security checks); it does not offer a service to anyone. All data is synthetic.

**Problem it addresses:** a hiring reviewer usually cannot see how a QA engineer designs tests, gates a release and proves results. This repo puts that work, and its evidence, in one place that can be run and checked.

Roles come from `backend/app/core/auth.py` (`DEMO_USERS`: `passenger`, `qa_engineer`, `release_manager`, `admin`). Persona 1 has no role of its own.

| Persona | Job to be done | Screens (UI tab) | Main endpoints |
|---|---|---|---|
| 1. Portfolio reviewer (hiring manager, interviewer) — primary audience | Judge testing depth and honesty of claims in minutes | Public read-only site; "QA Architecture & Quality Gates" → Test Explorer, Run Explorer, QA Value, Architecture Overview | `/health`, `/qa/release/serving-revision`, `/qa/catalog*`, `/qa/runs*`, `/qa/evidence/latest`; offline: `qa-engine/portfolio_demo.py`, `docs/DEMO_WALKTHROUGH.md` |
| 2. Passenger / domain end user (`passenger`) — synthetic actor of the system under test | Search, book, pay, track or cancel; run the other domain workflows | "Flight Booking & 3DS", "Track Booking", domain workflow tab (healthcare, fintech, e-commerce, telecom) | `/search/flights`, `/bookings*`, `/payments*`, `/healthcare/*`, `/fintech/*`, `/ecommerce/*`, `/telecom/*` (record reads are ownership-checked) |
| 3. QA engineer (`qa_engineer`) | Explore tests, simulate regression impact, inject defects, triage failures with rule-based assistants | Test Runner & Impact Simulator, Defect Engineering, AI & Rule-based Assistants, Locator Suggestion & Benchmark | `/qa/regression/impact`, `/defects`, `/ai/rca`, `/ai/rag/query`, `/qa/self-heal/selector`; staff-only (`qa_engineer`): `/qa/test-runner/execute` (simulated), `/qa/performance/stress-test`, `/qa/orchestrator/run`, `/telecom/reset`, `/qa/requirements/analyze`, `/qa/requirements/{id}/engineering-plan`, `/qa/production/observations`, `/ai/security/audit`, `/ai/security/scan-suite`, `/ai/rag/knowledge` (POST), `/ai/rca/remediate`, `/fintech/transfers/swift` |
| 4. Release manager (`release_manager`) | Decide go/no-go from evidence; sign an emergency override | Quality Gate Simulation (typed numbers; the release gate runs in CI) | `/quality-gate/evaluate` and `/qa/production/incidents/{id}/resolve` (`qa_engineer` or `release_manager`), `/quality-gate/runs*`, `/quality-gate/policies`; `/quality-gate/override` (`release_manager` or `admin`, API only) |
| 5. Admin (`admin`) | Operate the demo; see all records | None dedicated | Passes every `require_roles` check; sees all domain records; the only role that may create e-commerce products (`POST /ecommerce/products`) |

**Facts that limit these personas (as of this revision):**
- Identity comes only from a bearer token (roadmap P1-6). Every write and every sensitive read needs one; a caller without a token gets 401. `X-User-Role` / `X-User-Id` headers never create or change an identity, in any runtime.
- The UI starts every browser user as the `passenger` demo identity (`POST /auth/demo-session`). When a staff-only action answers 401/403 (quality-gate evaluate, test runner, in-process benchmark, payload pattern checker, scripted pipeline runner, SWIFT transfer), the UI shows an inline "Sign in as QA engineer" form that calls `/auth/login` and then re-runs the action. The demo login works only locally and in CI (`/auth/login` returns 403 in production); after it, the browser session is the QA engineer.
- Staff roles (`admin` always passes `require_roles`): `qa_engineer` for the telecom reset, orchestrator, stress test, test runner, requirements analysis and engineering plan, observations ingest, the 4 AI admin routes and SWIFT transfers; `qa_engineer` or `release_manager` for quality-gate evaluate and incident resolve; `release_manager` or `admin` for the quality-gate override (its response is not stored); `admin` for product create. Any valid token may read incidents, requirements and runtime metrics.
- The public deployment is read-only (`/health` reports `public_demo_read_only`); write forms are disabled there. In production the API answers 403 to every write method except a fixed list of calculation and query `POST` paths, and 404 to sensitive record reads, with or without a token (`backend/app/core/production_safety.py`).
- `staff`, `practitioner` and `practitioner_assigned` appear in domain access checks but are not demo users. Tests create `practitioner` only, as a signed test token.

**Out of scope:** real users, sign-up or production authentication; real customer, patient or payment data; live AI providers (the app, its tests and the release gate use `HERMETIC_OFFLINE_MOCK` by default; [docs/LLM_EVAL.md](docs/LLM_EVAL.md) describes a separate opt-in evaluation of a live model); multi-tenant use; any SLA or commercial offer.

## Architecture and stack
- Frontend: React 19, TypeScript, Vite.
- API: Python 3.13, FastAPI, Pydantic; PostgreSQL in CI.
- UI automation: Playwright Test (TypeScript); API/backend tests: pytest.
- CI: GitHub Actions; hosting for the frontend and the API: Vercel.
- AI: provider abstraction; deterministic `HERMETIC_OFFLINE_MOCK` is the documented default unless explicitly configured otherwise.
- Existing quality-gate and evidence tooling is authoritative; do not create duplicate systems without an approved reason.

## Engineering principles
1. Inspect existing patterns before changing architecture.
2. Keep business logic modular and contracts explicit.
3. Preserve backward compatibility unless a migration is deliberate and tested.
4. Use reproducible, deterministic tests; isolate external services.
5. Evidence must identify the source revision and execution environment.
6. Never claim a test, scan, deployment, or compliance check passed without current evidence.

## AI responsibilities
AI may propose test cases, analyze sanitized evidence, explain likely causes, and draft patches. Generated changes must be validated by deterministic checks and reviewed before merge. AI output is advisory, not proof.

## Change workflow
Audit → scoped branch → minimal change → tests and security checks → review → merge through protected process → verify deployed revision. Never deploy from an unverified worktree.
