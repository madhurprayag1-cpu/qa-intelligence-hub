# Production Deployment Runbook

This guide documents the deployment architectures, configuration requirements, and operational procedures for the **QA Intelligence Hub** across local Docker environments and public cloud targets in accordance with [AGENTS.md Section 32, 33, and 34](../AGENTS.md).

For production incidents, severity levels and Vercel rollback steps, see [INCIDENT_RUNBOOK.md](INCIDENT_RUNBOOK.md).

---

## 1. Architecture & Deployment Topologies

### Active production topology: unified Vercel + Neon

The current production configuration serves the React/Vite frontend and FastAPI serverless API from the **same Vercel project and origin**, with Neon PostgreSQL as the managed database. The root `vercel.json` defines the frontend routing and API function.

```
Browser
  │ HTTPS — same origin
  ▼
Vercel project: qa-intelligence-hub
  ├── React 19 + Vite SPA (CDN)
  └── FastAPI serverless function (api/index.py)
           │
           ▼
      Neon PostgreSQL
```

1. **Frontend**: React + TypeScript + Vite, built into `frontend/dist` and served by Vercel.
2. **Backend**: FastAPI serverless entry point at `api/index.py`, with application modules from `backend/`, `qa-engine/`, and `ai-engine/`.
3. **Database**: Managed Neon PostgreSQL, configured through Vercel environment variables and migrated through Alembic.

The local Docker Compose topology described below is a separate developer/demo option; it is not the production topology.

## 2. Option A: Full-Stack Local Docker Compose

For local evaluation, reproducible demos, and offline testing without cloud credentials:

```bash
# 1. Clone repository
git clone https://github.com/madhurprayag1-cpu/qa-intelligence-hub.git
cd qa-intelligence-hub

# 2. Launch PostgreSQL, Backend API, and Nginx-served Frontend
docker compose -f docker/compose.portfolio.yaml up --build -d

# 3. Verify running containers
docker compose -f docker/compose.portfolio.yaml ps
```

### Exposed Endpoints:
- **Frontend Dashboard**: `http://localhost:3000`
- **Backend OpenAPI Docs**: `http://localhost:8000/docs`
- **PostgreSQL Database**: `localhost:5432` (configure disposable local `POSTGRES_USER` and `POSTGRES_PASSWORD` environment variables before starting Compose)
- **Health Check (liveness)**: `http://localhost:8000/health`
- **Readiness (verifies database)**: `http://localhost:8000/health/ready` (see [SLO.md](SLO.md))

---

## 3. Option B: Cloud Production Deployment (Unified Vercel + Neon $0 Free Tier)

### Tier 1: Database (Neon Serverless PostgreSQL Free Tier — $0 / No Credit Card)
1. Sign up at [neon.tech](https://neon.tech) with your GitHub account.
2. Create project `qa-intelligence-hub`.
3. Copy your pooled connection string:
   ```text
   postgresql://<user>:<password>@<endpoint>-pooler.<region>.aws.neon.tech/neondb?sslmode=require
   ```
4. Run one-time local database seed from PowerShell:
   ```powershell
   $env:DATABASE_URL="postgresql+psycopg://<your-neon-pooler-connection-string>"
   cd backend
   python -m app.db.init_db
   Remove-Item Env:\DATABASE_URL
   ```

> [!NOTE]
> **Multi-Domain Database Schema & Migrations**: Multi-domain SUT persistence tables (E-Commerce catalog, orders, returns; FinTech accounts, transactions, KYC; Healthcare patients, practitioners, observations, appointments; Telecom plans, subscribers, SIM swaps, CDRs) are managed via Alembic migration `d4e5f6a7b8c9_add_multidomain_sut_tables.py` (building upon previous revisions through `c2b674d52e19`). Run `alembic upgrade head` to apply all migrations. Domain-scoped vector chunks utilize the `rag_document_chunks.metadata_json` column.

### Tier 2 & 3: Unified Full-Stack Deployment on Vercel Hobby ($0 / No Credit Card)
Deploy both the Vite React SPA frontend and the FastAPI Python serverless backend under a single project using the root [`vercel.json`](../vercel.json):
1. Import repository `madhurprayag1-cpu/qa-intelligence-hub` on [vercel.com](https://vercel.com).
2. Keep **Root Directory** as repository root `./`.
3. Add Environment Variables in Vercel project settings:
   - `DATABASE_URL` = `<your-neon-pooled-connection-string>`
   - `AI_PROVIDER` = `gemini` (or `mock`)
   - `GEMINI_API_KEY` = `<your-gemini-key>` *(optional)*
   - `VITE_API_BASE_URL` = optional; in production the frontend resolves to the same-origin Vercel host when this variable is absent
4. Click **Deploy**. Vercel compiles both the frontend into `frontend/dist` and the Python serverless function at `api/index.py`.

**Only production builds run on Vercel.** The Ignored Build Step ([`scripts/vercel-ignore-build.sh`](../scripts/vercel-ignore-build.sh), `ignoreCommand` in `vercel.json`) builds when `VERCEL_ENV` is `production` (case and spaces ignored) and skips every `preview` build, pull requests and dependabot branches alike, with the log line `ignore-build: preview build of <branch> skipped`. GitHub CI still tests every pull request. A missing or any other `VERCEL_ENV` value builds, so a production deploy is never skipped by mistake. This keeps the Hobby plan's build count to one per `main` deploy.

---

## 4. Environment Variables Reference

| Variable | Required | Default / Example | Purpose |
|---|---|---|---|
| `DATABASE_URL` | Optional (falls back to in-memory SQLite) | `postgresql+psycopg://user:pass@host:5432/db` | Database connection string |
| `AI_PROVIDER` | No | `gemini` (or `claude`, `openai`, `mock`) | Active AI engine provider |
| `GEMINI_API_KEY` | If provider is `gemini` | `AIzaSy...` | Google Gemini API key |
| `ANTHROPIC_API_KEY` | If provider is `claude` | `sk-ant-...` | Anthropic Claude API key |
| `OPENAI_API_KEY` | If provider is `openai` | `sk-...` | OpenAI API key |
| `VITE_API_BASE_URL` | No (Frontend only) | Local fallback only | Optional API base; production uses same-origin when absent |
| `QA_DOMAIN` | No | `airline` (or `healthcare`, `fintech`, `ecommerce`, `telecom`) | Active domain pack (default: `airline`) |
| `QA_ORCHESTRATOR_RUN_ENABLED` | No | `true` (default) or `false` | `false` turns off `POST /qa/orchestrator/run` (starts the live test orchestrator): it answers 503 and starts no run |
| `PORT` | Auto (Render/Cloud) | `8000` | HTTP listening port for Uvicorn |

> [!CAUTION]
> **Security Reminder ([AGENTS.md Section 21](../AGENTS.md#L457-L491))**:
> Never commit `.env` files or API secrets into git. All secrets must be injected through Vercel/Render project settings or CI/CD GitHub Action Secrets.

---

## 5. Post-Deployment Smoke Verification

### Production: read-only HTTP smoke checks

Use the canonical production alias and only GET requests. These checks must not create bookings, execute payments, write quality-gate history, or mutate production data. The automated version is `.github/workflows/post-deploy-smoke.yml` ([POST_DEPLOY_SMOKE.md](POST_DEPLOY_SMOKE.md)); after a promotion, run it as described in section 7.

```bash
BASE_URL="https://qa-intelligence-hub-flax.vercel.app"

curl --fail --silent --show-error "$BASE_URL/" >/dev/null
curl --fail --silent --show-error "$BASE_URL/health" | jq .
curl --fail --silent --show-error --max-time 10 "$BASE_URL/health/ready" | jq -e '.checks.database.status == "up"'
curl --fail --silent --show-error "$BASE_URL/qa/release/serving-revision" | jq .
curl --fail --silent --show-error "$BASE_URL/openapi.json" | jq -e '.openapi == "3.1.0"'
curl --fail --silent --show-error "$BASE_URL/qa/catalog/summary" | jq .
curl --fail --silent --show-error "$BASE_URL/qa/layers" | jq .
curl --fail --silent --show-error "$BASE_URL/qa/layers?include_all=true" | jq .
curl --fail --silent --show-error "$BASE_URL/qa/ai/providers/status" | jq .
curl --fail --silent --show-error "$BASE_URL/airports" | jq .
curl --fail --silent --show-error "$BASE_URL/flights" | jq .
curl --fail --silent --show-error "$BASE_URL/fintech/defects" | jq length
curl --fail --silent --show-error "$BASE_URL/healthcare/practitioners" | jq length
curl --fail --silent --show-error "$BASE_URL/telecom/plans" | jq length
curl --fail --silent --show-error "$BASE_URL/ecommerce/products" | jq length
curl --fail --silent --show-error "$BASE_URL/qa/evidence/latest?limit=1" | jq '{run_id, total_tests}'
```

`/qa/runtime/metrics` and `/qa/production/incidents` are hidden in production (404 by design, see [SECURITY_ENDPOINT_INVENTORY.md](SECURITY_ENDPOINT_INVENTORY.md)); do not use them as smoke checks.

Compare `serving_sha` from `/qa/release/serving-revision` with the exact Git SHA for the production Vercel deployment. A READY deployment alone is not sufficient for certification. Record the endpoint status codes, serving SHA, deployment ID, and smoke timestamp. Runtime metrics are process-instance scoped, not durable monitoring.

### End-to-end verification: isolated test environment only

Run Playwright E2E and any POST/PUT/DELETE workflow tests against the CI database, local Docker environment, or a dedicated staging environment—not production. The production smoke sequence must remain read-only.

```bash
BASE_URL="http://127.0.0.1:8000" npx playwright test tests/ui/qa_platform_e2e.spec.ts
```

---

## 6. Platform Demonstration & Walkthrough Guide (5-Minute Tour)

When demonstrating or validating the platform end-to-end, follow this structured walkthrough narrative:

### Step 1: System Under Test (SUT) — Realistic Domain & Data Architecture
- Open the **Flight Search & Booking** view.
- Select route preset `ATH → SKG` (Athens to Thessaloniki).
- Highlight real-time seat inventory calculation (€89.00 / 142 seats available).
- Enter passenger details (`John Doe`, `john.doe@example.com`).
- Select **3D Secure Credit Card** and click **Reserve Flight**.
- Complete the simulated **Access Control Server (ACS) challenge** to demonstrate SCA (Strong Customer Authentication) compliance.
- Copy the generated booking reference (e.g. `QAH-ATHSKG-...`).

### Step 2: Booking Management & Payment Audit Lookup
- Navigate to **Manage & Track Bookings**.
- Paste the booking reference.
- Demonstrate full booking retrieval: passenger name, flight number, confirmed status, and payment transaction metadata.

### Step 3: Intentional Defect Engineering (29 Defect Switches across 5 Domains)
- Switch to the **QA Intelligence Hub** platform view -> **Defect Engineering** sub-tab.
- Explain how the platform documents 29 engineered defects across Airline (5), Healthcare (6), FinTech (6), E-Commerce (6), and Telecom (6):
  - Airline: Overbooking race, fare calculation drift, stale inventory, gateway timeout, schema violation.
  - Healthcare: MRN collision, HIPAA unmasked PII, dosage calculation overflow, stale vitals, FHIR schema violation, clinical hallucination.
  - FinTech: Overdraft balance race, currency precision loss, OFAC sanctions filter bypass, idempotency duplicate debit, ISO 20022 contract mismatch, unmasked account number leakage.
  - E-Commerce: Overselling race, promo stacking exploit, price tampering, order state desync, stale cart hold, refund double credit.
  - Telecom: SIM swap race, CDR overage miscalculation, unauthorized roaming leak, double billing CDR race, invalid state transition, unmasked MSISDN/IMSI CPNI leak.
- Toggle a defect on and demonstrate automated detection in tests.

### Step 4: AI Quality, RAG & Root Cause Analysis (RCA)
- Navigate to the **AI & RCA Assistant** sub-tab.
- Ask domain policy questions: `"What payment methods are supported?"` or `"What happens if 3DS fails?"`.
- Demonstrate:
  - Grounded context retrieval with chunk citations (`[AIRLINE-POLICY-01 / #chunk_0]`).
  - Real-time hallucination evaluation and groundedness scoring.
  - **DefectRCAAgent**: Run log analysis on a 3DS timeout signature to showcase automated error classification and recommended code remediation.

### Step 5: Multi-Signal Release Quality Gate Governance
- Navigate to the **Release Quality Gate** sub-tab.
- Explain multi-signal policy evaluation: combines test pass rate, critical defects, security findings, and AI groundedness metrics into an authoritative pass/block decision (`PRODUCTION_STRICT`, `STAGING_STANDARD`, `DEV_PR_FAST`).
- Inspect the persistent audit history table populated from PostgreSQL.

### Step 6: 11-Layer Test Pyramid Execution
- Showcase the local/CI automated test runner:
  ```powershell
  pytest -q
  # 367 passed in ~10s across unit, api, database, contract, regression, ai, rag, security, performance, agents, and multi-domain packs (427 total tests with Playwright E2E)
  ```
- Highlight engineering quality: explain why tests are fast, deterministic, and isolated.

### Step 7: Complete Portfolio Demonstration CLI (<300ms)
- Run the all-in-one portfolio demonstration:
  ```powershell
  python qa-engine/portfolio_demo.py
  # Orchestrates all 7 QE capabilities (Domains, Factories, Defects, RAG, Agents, Selector, Quality Gate)
  ```


## 7. Promoting to production (8 PM)

The 8 PM promotion runs outside this repo. It must use these two gates, in
this order, for the exact commit it promotes. Never promote when step 2 does
not exit 0.

Merges to `main` build a Production-target deployment on Vercel, but the
production domain is not assigned to it: it keeps serving the last promoted
build until this 8 PM promotion. So the post-deploy smoke that Vercel's
`deployment_status` event starts checks the production domain and only
**warns** (revision drift) when it does not serve the merged commit; it does
not fail on that. The revision is asserted only by the post-promotion gate in
step 4.

1. Pick the commit. Use the full 40-character SHA of the deployment you will
   promote (for the tip of `main`):

   ```bash
   REPO=madhurprayag1-cpu/qa-intelligence-hub
   SHA="$(gh api "repos/$REPO/commits/main" --jq .sha)"
   ```

   Confirm the Vercel deployment you promote was built from this same SHA.

2. **Before promoting: require green CI on that SHA.**

   ```bash
   GITHUB_TOKEN="$(gh auth token)" python scripts/check_sha_green.py --repo "$REPO" --sha "$SHA"
   ```

   It checks that `backend`, `frontend`, `e2e`, `checkpoint`,
   `sbom-and-scan (backend)` and `sbom-and-scan (frontend)` each have a
   completed, successful GitHub Actions check run on `$SHA` (the newest run
   of each check decides). The token needs read access to checks.
   - Exit `0`: promote.
   - Exit `1`: a required check is missing, pending, skipped or failed. Do not promote; fix `main` first.
   - Exit `2`: bad SHA, missing token or a GitHub API error. Do not promote.

3. Promote the deployment built from `$SHA` (outside this repo).

4. **After promoting: smoke the promoted revision.** Dispatch the smoke with
   the expected revision (needs a token that can write repository contents):

   ```bash
   gh api --method POST "repos/$REPO/dispatches" \
     -f event_type=post-deploy-smoke \
     -f "client_payload[expected_revision]=$SHA"
   ```

   Same result by hand: `gh workflow run post-deploy-smoke.yml --repo "$REPO" --ref main -f expected_revision="$SHA"`.
   The run waits up to about 2 minutes for `/health` to report `$SHA`, then
   runs the read-only checks, and fails if the build that answered them is
   not `$SHA`. Follow it with:

   ```bash
   RUN_ID="$(gh run list --repo "$REPO" --workflow post-deploy-smoke.yml --event repository_dispatch --limit 1 --json databaseId --jq '.[0].databaseId')"
   gh run watch "$RUN_ID" --repo "$REPO" --exit-status
   ```

   If it fails, roll back as described in [INCIDENT_RUNBOOK.md](INCIDENT_RUNBOOK.md).

## 8. Revision-Bound Release Verification

Every production release must bind the Git SHA, CI run, Vercel deployment, and actual serving revision before certification.

The live API exposes a read-only verification endpoint:

`GET /qa/release/serving-revision`

Required release evidence:

- exact Git merge SHA;
- successful main-branch CI run for that SHA;
- Vercel production deployment for that SHA;
- live `serving_sha` equal to the expected SHA;
- read-only production smoke checks pass;
- no required evidence is missing, stale, or contradictory.

A deployment marked READY by Vercel without a matching live serving revision is **not** sufficient for production certification.


### Automated database migration policy

Vercel **production** builds run `alembic upgrade head` (through `backend/vercel_migrate.py`) before building the application, so new additive lifecycle tables are present in production. Preview builds skip migrations and log why: the gate runs them only when `VERCEL_ENV` is `production` (case and surrounding spaces ignored), and skips when it is unset or anything else, so a preview build can never migrate a database it shares with production. Give Preview its own `DATABASE_URL` (a test database) in Vercel. Builds do not migrate that database, so apply migrations to it yourself with `alembic upgrade head` run from `backend/` with its `DATABASE_URL` set. Migrations must remain forward-only and backward-safe; destructive or data-loss migrations require explicit human approval before deployment. The CI backend job already applies all migrations from an empty PostgreSQL database as a required gate.

The same job also blocks on:

- **Schema drift**: `alembic check` right after `alembic upgrade head` fails when the ORM models (`Base.metadata`) and the migrated schema disagree.
- **Migration round trip** (`tests/database/test_migration_roundtrip.py`, PostgreSQL only, on a throwaway database): every revision must upgrade, downgrade one step and upgrade again; `head -> base -> head` must restore an identical schema and leave no tables at `base`; and `alembic check` must report no drift.

A migration whose `downgrade()` fails or loses schema objects therefore cannot merge, which keeps rollback possible.
