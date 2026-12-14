# System Context — QA Intelligence Hub

## Purpose
Provide an auditable quality-engineering platform for UI/API/database tests, security checks, AI/RAG evaluation, release evidence, and risk-based release decisions.

## Who it is for (personas and value)
This is a personal portfolio project, not a commercial product. It has no customers, no paid service and no support commitment. "Production-grade" in the README describes the engineering practices (CI gates, revision-bound evidence, security checks), not a service offered to anyone. All data is synthetic.

**Problem it addresses:** a hiring reviewer usually cannot see how a QA engineer designs tests, gates a release and proves results. This repo puts that work, and its evidence, in one place that can be run and checked.

Roles come from `backend/app/core/auth.py` (`DEMO_USERS`: `passenger`, `qa_engineer`, `release_manager`, `admin`). Persona 1 has no role of its own.

| Persona | Job to be done | Screens (UI tab) | Main endpoints |
|---|---|---|---|
| 1. Portfolio reviewer (hiring manager, interviewer) — primary audience | Judge testing depth and honesty of claims in minutes | Public read-only site; "QA Architecture & Quality Gates" → Test Explorer, Run Explorer, QA Value, Architecture Overview | `/health`, `/qa/release/serving-revision`, `/qa/catalog*`, `/qa/runs*`, `/qa/evidence/latest`; offline: `qa-engine/portfolio_demo.py`, `docs/DEMO_WALKTHROUGH.md` |
| 2. Passenger / domain end user (`passenger`) — synthetic actor of the system under test | Search, book, pay, track or cancel; run the other domain workflows | "Flight Booking & 3DS", "Track Booking", domain workflow tab (healthcare, fintech, e-commerce, telecom) | `/search/flights`, `/bookings*`, `/payments*`, `/healthcare/*`, `/fintech/*`, `/ecommerce/*`, `/telecom/*` (record reads are ownership-checked) |
| 3. QA engineer (`qa_engineer`) | Explore tests, simulate regression impact, inject defects, triage failures with AI help | Test Runner & Impact Simulator, Defect Engineering, AI & RCA Assistant, Self-Healing UI & Stress Benchmarking | `/qa/test-runner/execute` (simulated), `/qa/regression/impact`, `/defects`, `/ai/rca`, `/ai/rag/query`, `/qa/self-heal/selector` |
| 4. Release manager (`release_manager`) | Decide go/no-go from evidence; sign an emergency override | Release Quality Gate | `/quality-gate/evaluate`, `/quality-gate/runs*`, `/quality-gate/policies`; `/quality-gate/override` (API only) |
| 5. Admin (`admin`) | Operate the demo; see all records | None dedicated | Passes every `require_roles` check; sees all domain records |

**Facts that limit these personas (as of this revision):**
- The UI has no login form. It calls `/auth/demo-session`, so every browser user acts as the `passenger` demo identity. Personas 3–5 exist only through the API with local demo login (`/auth/login` returns 503 in production).
- The public deployment is read-only (`/health` reports `public_demo_read_only`); write forms are disabled there.
- Only `/quality-gate/override` checks a role (`release_manager` or `admin`), and its response is not stored. No endpoint requires `qa_engineer`; it gets no extra rights, it only skips the passenger-only ownership checks on bookings and payments.
- `staff` and `practitioner` appear in domain checks but are not demo users; locally they come only from the `X-User-Role` test header, which cannot grant identity in production.

**Out of scope:** real users, sign-up or production authentication; real customer, patient or payment data; live AI providers (`HERMETIC_OFFLINE_MOCK` is used); multi-tenant use; any SLA or commercial offer.

## Architecture and stack
- Frontend: React 19, TypeScript, Vite.
- API: Python 3.13, FastAPI, Pydantic; PostgreSQL in CI.
- UI automation: Playwright Test (TypeScript); API/backend tests: pytest.
- CI: GitHub Actions; frontend hosting/deployment: Vercel.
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
