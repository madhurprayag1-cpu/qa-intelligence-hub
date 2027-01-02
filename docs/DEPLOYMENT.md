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

# 2. Set the local database credentials (Compose refuses to start without them).
#    The password goes into a database URL: use letters, digits, - and _ only.
export POSTGRES_USER=qahub_local
export POSTGRES_PASSWORD=local_demo_only_change_me

# 3. Launch PostgreSQL, Backend API, and Nginx-served Frontend, and wait until they are up
docker compose -f docker/compose.portfolio.yaml up --build --wait

# 4. Verify running containers
docker compose -f docker/compose.portfolio.yaml ps
```

These are throwaway local credentials: never reuse them. For PowerShell, see [DEMO_WALKTHROUGH.md](DEMO_WALKTHROUGH.md#local-reproducible-setup).

### Exposed Endpoints:
- **Frontend Dashboard**: `http://localhost:3000`
- **Backend OpenAPI Docs**: `http://localhost:8000/docs`
- **PostgreSQL Database**: `localhost:5432`, with the `POSTGRES_USER` and `POSTGRES_PASSWORD` set above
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
   - `JWT_SECRET` = `<at least 32 random characters>` (the API does not start in production without it)
   - `AI_PROVIDER` = `gemini` (or `mock`, the default)
   - `GEMINI_API_KEY` = `<your-gemini-key>` *(optional)*
   - `VITE_API_BASE_URL` = optional; in production the frontend resolves to the same-origin Vercel host when this variable is absent
4. Click **Deploy**. Vercel compiles both the frontend into `frontend/dist` and the Python serverless function at `api/index.py`.

**Only main may create an automatic Git deployment.** The root `vercel.json` sets `git.deploymentEnabled` to `{"**": false, "main": true}`. Vercel's documented matching rule allows a deployment when a matching rule is true; `main` remains enabled while other branches are excluded, including nested agent, feature, QA and Dependabot branches. GitHub CI still tests each pull request. The existing Ignored Build Step ([`scripts/vercel-ignore-build.sh`](../scripts/vercel-ignore-build.sh)) remains a defense in depth: production builds and unknown environments are not skipped, while preview builds are skipped. A canceled build can still consume a deployment-creation quota, so branch exclusions must already be present in the commit being pushed. Verify actual deployment creation records rather than assuming the first push or an older branch inherited the new policy.

**Free-tier release cadence.** Consolidate routine approved changes into one independently reviewed, fully verified integration PR and merge it to `main` at most once per local calendar day (Asia/Kolkata); keep intermediate work on excluded branches with GitHub CI. Do not queue extra routine main merges simply to obtain a Vercel candidate. An urgent critical fix may use a separately owner-approved emergency main merge, but all exact revision, CI, independent semantic evidence, protected release, migration safety, smoke and rollback requirements remain mandatory. The daily cadence is an operational batching rule, not an enforced Vercel scheduler. Existing push-triggered release workflows still depend on the exact main production-target candidate; do not disable main auto-builds or enable automatic promotion before a separately validated and authorized exact-SHA controlled build path exists. If quota or any gate is unavailable, pause and report; never retry blindly, substitute an older build, resume staging, or upgrade the plan. See [Vercel Git configuration](https://vercel.com/docs/project-configuration/git-configuration) and [build management](https://vercel.com/docs/builds/managing-builds).

---

## 4. Environment Variables Reference

| Variable | Required | Default / Example | Purpose |
|---|---|---|---|
| `DATABASE_URL` | Locally optional (default: the SQLite file `backend/qa_intelligence.db` when started from `backend/`); a deployed app must have a PostgreSQL URL | `postgresql+psycopg://user:pass@host:5432/db` | Database connection string |
| `JWT_SECRET` | In production | At least 32 random characters; locally a temporary one is made at startup | Signs the login tokens |
| `AI_PROVIDER` | No | `mock` (default), `gemini`, `claude` or `openai` | Active AI engine provider |
| `GEMINI_API_KEY` | If provider is `gemini` | `AIzaSy...` | Google Gemini API key |
| `ANTHROPIC_API_KEY` | If provider is `claude` | `sk-ant-...` | Anthropic Claude API key |
| `OPENAI_API_KEY` | If provider is `openai` | `sk-...` | OpenAI API key |
| `VITE_API_BASE_URL` | No (Frontend only) | Local fallback only | Optional API base; production uses same-origin when absent |
| `QA_DOMAIN` | No | `airline` (or `healthcare`, `fintech`, `ecommerce`, `telecom`) | Active domain pack (default: `airline`) |
| `QA_ORCHESTRATOR_RUN_ENABLED` | No | `true` (default) or `false` | `false` turns off `POST /qa/orchestrator/run` (starts the live test orchestrator): it answers 503 and starts no run |
| `PORT` | Auto (Render/Cloud) | `8000` | HTTP listening port for Uvicorn |

> [!CAUTION]
> **Security Reminder ([ENGINEERING_PRINCIPLES.md section 21](ENGINEERING_PRINCIPLES.md#21-security))**:
> Never commit `.env` files or API secrets into git. All secrets must be injected through Vercel/Render project settings or CI/CD GitHub Action Secrets.

---

## 5. Post-Deployment Smoke Verification

### Production: read-only HTTP smoke checks

Use the canonical production alias and only GET requests. These checks must not create bookings, execute payments, write quality-gate history, or mutate production data. The automated version is `.github/workflows/post-deploy-smoke.yml` ([POST_DEPLOY_SMOKE.md](POST_DEPLOY_SMOKE.md)); after a promotion, run it as described in section 7. Its regular checks are GET requests too; its last step, the same-IP rate-limit check below, also sends `POST` requests with body `[]` that the API rejects with 422 before any handler runs.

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

### Automated same-IP rate-limit check (runs last in the post-deploy smoke)

The post-deploy smoke workflow sets `SMOKE_RATE_LIMIT_CHECKS=true`, so after every other check (and the revision check) `qa-engine/deploy_smoke.py` runs the `rate_limit_checks` of the `production` profile in `.qa/deploy-smoke.json`. All requests come from the one GitHub runner, one after another. They prove the app-level limits of `backend/app/core/rate_limit.py` (fixed window = calendar minute, shared across instances):

| Check | Requests (one window) | Must see |
|---|---|---|
| `ai-rate-limit-same-ip` | 21 × `GET /ai/providers` | requests 1-20 answer 200, request 21 answers 429 with `Retry-After` 1-60 |
| `qa-post-rate-limit-same-ip` | 31 × `POST` with body `[]`, rotating `/qa/self-heal/selector`, `/qa/regression/impact`, `/qa/reporting/release-report` | requests 1-30 answer 422, request 31 answers 429 with `Retry-After` 1-60 |

- **Window placement.** Each burst waits for the runner clock to reach second 2 of a minute, then sends its requests; it must end at least 1 s before the next minute. The limiter's own clock is checked too: its `Retry-After` (= whole seconds to its window end) must show at least as much of the window gone as the burst took, else the first requests may sit in the previous window. Only when no 429 came back are the edge `Date` headers used (two different minutes = window roll); with a 429 they are informational, because run 49848589234 saw them span two minutes while runner clock and `Retry-After` both placed the burst in one window. A burst that crosses a window boundary, meets a bucket that already had hits (429 before the last request), or gets a network error or 5xx, is INCONCLUSIVE and is repeated once in the next minute; a second INCONCLUSIVE fails the check. A burst stops at the first unexpected status.
- **Why the POST burst writes nothing.** The `/qa` limiter is a router dependency; FastAPI resolves it before it validates the body, so each request is counted, then rejected with 422 because a JSON array is not a valid body for any of the three routes. The route handler never runs. The only write is the limiter's own counter row (hashed client key + count), which every limited request writes, including `GET /ai/providers`. Proven by `tests/unit/test_deploy_smoke_rate_limit_routes.py` (row counts of every table except `rate_limit_counters` unchanged; handlers not entered; 31 requests counted). Other `POST /qa` routes are refused with 403 by the production guard before routing and are never counted, so they cannot prove the limit. Malformed JSON is rejected before dependencies run and is also not counted, which is why the body is valid JSON.
- **Why three paths.** The production guard also has an in-process limit of 30 POSTs per path per instance (`Retry-After: 60`). Rotating three paths keeps each path at 11 or fewer, so the 429 on request 31 can only come from the shared limiter.
- **Expected limits live in one place: the config entry.** Each `rate_limit_checks` entry holds `limit` and `window_seconds` and, under `settings`, the API setting each must equal (`RATE_LIMIT_AI_PER_MINUTE`, `RATE_LIMIT_QA_POST_PER_MINUTE`, `RATE_LIMIT_WINDOW_SECONDS`; `RateLimitSettings` in `backend/app/core/rate_limit.py`). The API sends no limit header (only `Retry-After` on a 429), so the smoke cannot read the deployed value. **If production sets any `RATE_LIMIT_*` variable, change the matching entry to the same value in the same change.** A unit test keeps the entries equal to the code defaults. On a mismatch the check fails and names the entry and the settings: a lower production limit gives the first 429 at the same earlier request in two fresh windows (`limit mismatch: ... production allows N per 60 s, not 20`); a higher limit gives no 429 at `limit + 1`. A longer production window is **not always detected**: it fails only in the minutes where its `Retry-After` is above `window_seconds` or outside the expected range below, and passes in the others (verifier VER-4: with the repo fakes `FakeClock` + `FixedWindowServer` of `tests/unit/test_deploy_smoke_rate_limit.py`, a fresh limiter each minute and the burst at second 2, a 90 s window passed in 2 of 6 consecutive minutes; a 120 s window passes in 3 of 6). A longer window with the same limit is the stricter side (fewer requests per minute); the looser cases (no limiter, a higher limit, a shorter window that divides the minute such as 30 s) fail every time. The window length is also checked from the limiter's clock: `Retry-After` must equal `ceil(window_end - now)` for `window_seconds`, taken on the runner clock between sending the last request and receiving its 429, within ±3 s (`RATE_LIMIT_RETRY_AFTER_TOLERANCE_S`, for clock skew; the six live bursts so far were 0-1 s off). A shorter production window, for example 30 s, gives about 23-28 where 60 s gives about 52-54, so the check fails at once with `window mismatch: ... production does not use a 60 s window` and names the entry and `RATE_LIMIT_WINDOW_SECONDS`. This runs after the window-roll check, so a roll stays INCONCLUSIVE and is retried.
- **Only against a build that contains the limiter.** The profile's `rate_limit_min_revision` is `d57f04d` (W21, #251, which added the limiter). The checks run only when `git merge-base --is-ancestor` shows that the revision `GET /health` reports contains it (the workflow checks out the full history for this). A proven older build (for example production before the 8 PM promotion of a W21 build) gets one non-blocking `rate-limit-checks` warning ("SKIPPED: production serves ..., which does not contain the rate limiter") and a workflow notice, never a pass. When git cannot tell (served revision unknown, commit not in the checkout, shallow clone), the checks run: fail closed.
- **A failure fails the smoke job** (and alerts like any other check). The step summary shows, per window, the status counts, the second of the minute the burst started, and the `Retry-After` value with the range the configured window gives.

Run it by hand against production (after this change is on `main`): `gh workflow run post-deploy-smoke.yml --repo "$REPO" --ref main` (profile `production`, empty URL = production domain), or the REST call `POST /repos/{owner}/{repo}/actions/workflows/post-deploy-smoke.yml/dispatches` with `{"ref": "main"}`. Locally: add `--rate-limit-checks` to the `deploy_smoke.py` command. Do not run it twice in parallel from the same IP: both runs share one budget, so each would see an early 429 (INCONCLUSIVE, then FAIL).

### End-to-end verification: isolated test environment only

Run Playwright E2E and any POST/PUT/DELETE workflow tests against the CI database, local Docker environment, or a dedicated staging environment—not production. The production smoke sequence must not change production data: its only POSTs are the rate-limit burst's requests with body `[]`, rejected with 422 before the handler runs, and its only write is the limiter's own counter row (see above).

```bash
BASE_URL="http://127.0.0.1:8000" npx playwright test tests/ui/qa_platform_e2e.spec.ts
```

---

## 6. Platform Demonstration & Walkthrough Guide (5-Minute Tour)

The public site is a read-only demo: searching and browsing work, and steps that save data are switched off there. Use the local stack from section 2 for the steps marked **local**. Labels below are the ones in the app.

### Step 1: System Under Test, flight search and booking
- Open **Flight Booking & 3DS** (the start page) and search a route, for example `ATH → SKG`.
- Show the fares and seats that the API returns.
- **Local:** book a seat with made-up passenger details and `CREDIT_CARD_3DS`, answer the simulated 3DS challenge, and copy the booking reference. No real payment is made.

### Step 2: Booking tracker
- Open **Track Booking**.
- **Local:** look up the reference: passenger, flight, status and payment details. In the public demo saved bookings are hidden.

### Step 3: Intentional defects (5 domains)
- Open **QA Architecture & Quality Gates** -> **Defect Engineering**. It shows the airline defects with their trigger header. `GET /healthcare/defects`, `GET /fintech/defects` and `GET /ecommerce/defects` list theirs.
- 27 of 29 switches change behaviour. The two `RAG_UNGROUNDED_...` switches are planned and do nothing yet. The full table with codes is in [ARCHITECTURE.md](ARCHITECTURE.md#b-defect-engineering).
  - Airline: `OVERBOOKING_RACE`, `CALCULATION_DRIFT`, `STALE_INVENTORY`, `UPSTREAM_GATEWAY_TIMEOUT`, `SCHEMA_CONTRACT_VIOLATION`
  - Healthcare: `PHI_EXPOSURE_UNMASKED_SSN`, `FHIR_SCHEMA_VALIDATION_FAILURE`, `CONCURRENT_APPOINTMENT_DOUBLE_BOOKING`, `CLINICAL_DOSAGE_ROUNDING_ERROR`, `RAG_UNGROUNDED_CLINICAL_INTERACTION` (planned), `IDOR_PATIENT_RECORD_ACCESS`
  - FinTech: `DOUBLE_DEBIT_RACE`, `PRECISION_ROUNDING_DRIFT`, `KYC_TIER_LIMIT_BYPASS`, `FRAUD_VELOCITY_BYPASS`, `RAG_UNGROUNDED_FINANCIAL_ADVICE` (planned), `IDOR_ACCOUNT_STATEMENT_ACCESS`
  - E-Commerce: `OVERSELLING_RACE`, `PROMO_STACKING_EXPLOIT`, `PRICE_TAMPERING_INJECTION`, `ORDER_STATE_DESYNC`, `STALE_CART_INVENTORY`, `REFUND_DOUBLE_CREDIT`
  - Telecom: `SIM_SWAP_RACE`, `CDR_OVERAGE_MISCALCULATION`, `UNAUTHORIZED_ROAMING_LEAK`, `DOUBLE_BILLING_CDR_RACE`, `INVALID_STATE_TRANSITION`, `CDR_PII_UNMASKED_LOG`
- **Local:** call the same request with and without the header and compare the answers. The production API drops the header.
  ```bash
  curl -s "http://localhost:8000/search/flights?origin=ATH&destination=SKG"
  # Same search with the switch on: available_seats becomes 999
  curl -s -H "X-Simulate-Defect: STALE_INVENTORY" "http://localhost:8000/search/flights?origin=ATH&destination=SKG"
  ```

### Step 4: AI and rule-based assistants
- Open the **AI & Rule-based Assistants** sub-tab.
- **RAG Policy Assistant:** ask `"What is the standard checked baggage allowance?"` and show the citation and the groundedness score. Then ask `"How do I bake sourdough bread?"` and show the refusal.
- **RCA assistant:** paste a 3DS timeout log. It matches the log against fixed rules (no model is called) and gives a probable cause, a severity and a next step.
- **Payload pattern checker** (**local**): it looks for known patterns in a payload and sends no HTTP request. The real dynamic scan is OWASP ZAP in CI ([DAST.md](DAST.md)).

### Step 5: Release quality gate
- Open the **Quality Gate Simulation** sub-tab. It shows what a policy (`PRODUCTION_STRICT`, `STAGING_STANDARD`, `DEV_PR_FAST`) would decide for typed numbers. It is a simulation, not a release approval.
- The real gate runs in CI on the reports of the run: show the **CI** workflow summary on GitHub.

### Step 6: Test results
- Open **Test Explorer** for the stored results of a CI run, with its run ID and commit.
- Run a fast part of the suite locally (setup: [CONTRIBUTING.md](../CONTRIBUTING.md)):
  ```bash
  PYTHONPATH=backend:qa-engine:ai-engine python -m pytest tests/domains -q
  ```
- Take the test count from the run you show, not from a document.

### Step 7: Demonstration CLI
- Run `python qa-engine/portfolio_demo.py`: seven in-memory checks on synthetic data (domains, factories, defect lists, RAG, assistants, regression selector, gate rules).

## 7. Promoting to production (8 PM)

The 8 PM promotion runs outside this repo. It must run these steps, in this
order, for the exact commit it promotes. Never promote when step 2 does not
exit 0 or step 3 does not succeed.

Merges to `main` build a Production-target deployment on Vercel, but the
production domain is not assigned to it: it keeps serving the last promoted
build until this 8 PM promotion. A merge to `main` never migrates the
production database: builds do not run migrations. Migrations run only in
step 3, just before the promotion. So the post-deploy smoke that Vercel's
`deployment_status` event starts checks the production domain and only
**warns** (revision drift) when it does not serve the merged commit; it does
not fail on that. The revision is asserted only by the post-promotion gate in
step 5.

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
   - Exit `0`: go on to step 3.
   - Exit `1`: a required check is missing, pending, skipped or failed. Do not promote; fix `main` first.
   - Exit `2`: bad SHA, missing token or a GitHub API error. Do not promote.

3. **Before promoting: migrate the production database to that SHA.** Run the
   `migrate-production` workflow with the same SHA and `mode=apply`, and wait
   for it to succeed:

   ```bash
   gh workflow run migrate-production.yml --repo "$REPO" --ref main -f sha="$SHA" -f mode=apply
   sleep 5
   RUN_ID="$(gh run list --repo "$REPO" --workflow migrate-production.yml --limit 1 --json databaseId --jq '.[0].databaseId')"
   gh run watch "$RUN_ID" --repo "$REPO" --exit-status
   ```

   The workflow must be dispatched from `main` (`--ref main`) with a SHA that
   is on `main`. It checks out `$SHA`, checks again that it is green
   (`scripts/check_sha_green.py`), then runs `backend/vercel_migrate.py --apply`
   against the secret `PRODUCTION_DATABASE_URL` (`production-db` environment). Its log shows
   `[QAH] Database revision: <current> -> <head>` and then
   `[QAH] Database migrated to <head>.`; a database already at head logs
   `[QAH] Database is already at the target revision; nothing to apply.` and
   the run still succeeds.
   - Run succeeds: promote (step 4).
   - Run fails, is cancelled, or the secret `PRODUCTION_DATABASE_URL` is
     missing: **do not promote**. Report the run link to the owner. The
     upgrade runs in one transaction, so a failed upgrade is rolled back and
     the currently promoted build keeps serving on the unchanged schema.

4. Promote the deployment built from `$SHA` (outside this repo).

5. **After promoting: smoke the promoted revision.** Dispatch the smoke with
   the expected revision (needs a token that can write repository contents):

   ```bash
   gh api --method POST "repos/$REPO/dispatches" \
     -f event_type=post-deploy-smoke \
     -f "client_payload[expected_revision]=$SHA"
   ```

   Same result by hand: `gh workflow run post-deploy-smoke.yml --repo "$REPO" --ref main -f expected_revision="$SHA"`.
   The run waits up to about 2 minutes for `/health` to report `$SHA`, then
   runs the checks (the GET checks, then the same-IP rate-limit check of
   section 5), and fails if the build that answered them is not `$SHA`. Follow it with:

   ```bash
   RUN_ID="$(gh run list --repo "$REPO" --workflow post-deploy-smoke.yml --event repository_dispatch --limit 1 --json databaseId --jq '.[0].databaseId')"
   gh run watch "$RUN_ID" --repo "$REPO" --exit-status
   ```

   If it fails, roll back as described in [INCIDENT_RUNBOOK.md](INCIDENT_RUNBOOK.md).
   A rollback changes code only; the schema stays migrated, which is safe
   because migrations are backward compatible (see the migration policy in
   section 8).

### What the nightly deploy routine must run

Stop at the first step that fails. Do not promote after a failure.

```bash
REPO=madhurprayag1-cpu/qa-intelligence-hub
SHA="$(gh api "repos/$REPO/commits/main" --jq .sha)"

# 1. CI is green on SHA
GITHUB_TOKEN="$(gh auth token)" python scripts/check_sha_green.py --repo "$REPO" --sha "$SHA"

# 2. Migrate production to SHA, and wait for success
gh workflow run migrate-production.yml --repo "$REPO" --ref main -f sha="$SHA" -f mode=apply
sleep 5
RUN_ID="$(gh run list --repo "$REPO" --workflow migrate-production.yml --limit 1 --json databaseId --jq '.[0].databaseId')"
gh run watch "$RUN_ID" --repo "$REPO" --exit-status

# 3. Promote the Vercel deployment built from SHA (outside this repo)

# 4. Smoke the promoted revision
gh api --method POST "repos/$REPO/dispatches" \
  -f event_type=post-deploy-smoke \
  -f "client_payload[expected_revision]=$SHA"
sleep 5
RUN_ID="$(gh run list --repo "$REPO" --workflow post-deploy-smoke.yml --event repository_dispatch --limit 1 --json databaseId --jq '.[0].databaseId')"
gh run watch "$RUN_ID" --repo "$REPO" --exit-status
```

Before `gh run watch`, check that the run listed is the one just started
(`gh run list ... --json databaseId,headSha,createdAt`), so an older run is
never watched by mistake.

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

### Test results for the exact live version

After CI passes on a main commit, `publish-release-results.yml` saves that run's test results as `results/<commit>.json.gz.b64` on the data-only branch `test-results-data` (newest 40 kept). It runs only for successful same-repository CI push runs on main, its write job installs no package, and it never pushes to main or forces a push.

- The live API loads the file named after its own commit (`APP_REVISION`, else `VERCEL_GIT_COMMIT_SHA`) from `raw.githubusercontent.com` and uses it only if the commit, run and counts inside match (`backend/app/core/release_results.py`). Otherwise the Test Explorer falls back to the stored results and says so: a calm note for results under 7 days old, a stronger warning for older or unmatched ones. `PUBLISHED_RESULTS_DISABLED=1` switches the lookup off.
- `release-production.yml` waits up to 15 minutes for the file of the release commit. A present file that is invalid, for another commit or records a failure stops the release. A file that never appears only warns (the site shows its stored results with a note), so a blocked data branch cannot hold a release. Set the repository variable `RESULTS_PUBLISH_REQUIRED` to `true` to make a missing file stop the release too, or to `false` to skip this step.
- Owner step if the first publish fails with "Could not push": a branch ruleset blocks the new branch. Allow `github-actions[bot]` to create and update only `test-results-data`; keep main protected.


### Automated database migration policy

**Builds never migrate.** Vercel builds (production and preview) only build
the app; `vercel.json` `buildCommand` does not run `backend/vercel_migrate.py`.
A merge to `main` therefore never changes the production database.

**Production migrations run only through the `migrate-production` workflow**
(`.github/workflows/migrate-production.yml`), started by the nightly 8 PM
deploy in section 7, step 3, before it promotes. It is `workflow_dispatch`
only, with two inputs:

- `sha`: the full 40-character commit to migrate to (the one about to be promoted). The workflow checks it out and refuses it unless `scripts/check_sha_green.py` says it is green.
- `mode`: `apply` (default) runs `vercel_migrate.py --apply`, which upgrades to that commit's Alembic head with all its guards (PostgreSQL only, one transaction, advisory lock, lock and statement timeouts, refuses an unknown or newer revision). `check` runs `vercel_migrate.py --check`, a read-only dry report that prints `[QAH] Database revision: <current> -> <head>` (or `[QAH] Database revision: <head> (up to date)`) and changes nothing.

Run a dry report at any time:

```bash
gh workflow run migrate-production.yml --repo madhurprayag1-cpu/qa-intelligence-hub --ref main -f sha=<SHA> -f mode=check
```

`backend/vercel_migrate.py` with no flag does nothing and prints
`[QAH] migrations skipped: run with --apply`.

**Migrations must be additive and backward compatible.** Step 3 migrates the
database a few minutes before step 4 promotes the new code, so the currently
promoted (older) code runs against the new schema for that time, and again
after any code rollback. Use expand/contract: first add (new tables, new
nullable columns or columns with defaults, `NOT VALID` constraints), ship the
code that uses them, and remove old columns or tables only in a later release
once no promoted code reads them. Destructive or data-loss changes (dropping or
renaming columns or tables, type changes on existing data, deleting rows) need
the owner's explicit approval and run as a separate, owner-approved step, not
in the nightly run.

**One-time setup (owner):** add the secret `PRODUCTION_DATABASE_URL` to the
`production-db` environment (GitHub -> Settings -> Environments ->
`production-db` -> Environment secrets), not as a repository secret; see the
next section. Use the production Neon **direct** (non-pooled) connection string,
not the `-pooler` one used by the app. Until it is set, the workflow fails with
an error naming the secret, and the nightly deploy must not promote.

### Protected environments for database secrets (owner, one time)

The two workflows that hold database credentials run their secret-reading job
in a GitHub environment: `migrate-production.yml` uses `production-db` and
`db-health.yml` uses `db-health`. GitHub creates an environment the first time
a workflow names it, with no rules and no secrets, so until the steps below
are done both jobs keep reading the repository-level secrets and nothing waits.
Moving the secrets into the environments stops any other workflow, on any
branch, from reading them (secrets audit, Dec 2026).

For each environment (Settings -> Environments -> select it, or New environment):

1. **Deployment branches and tags:** choose *Selected branches and tags*,
   *Add deployment branch or tag rule*, ref type *Branch*, pattern `main`.
2. **Environment secrets -> Add secret:** `production-db` gets
   `PRODUCTION_DATABASE_URL`; `db-health` gets `DB_HEALTH_DATABASE_URL`.
3. Optional, `production-db` only: **Required reviewers**, add yourself, then
   *Save protection rules*. Each nightly migration then waits for your
   approval before it runs, so the 8 PM deploy waits too (its `gh run watch`
   has no timeout, so the unattended routine stalls until you approve). Do not add a
   reviewer to `db-health` (a daily scheduled job).
4. Once a run has passed with the environment secret, delete the
   repository-level secret of the same name (Settings -> Secrets and
   variables -> Actions). An environment secret overrides a repository secret
   of the same name, but the repository copy stays readable by every workflow
   until it is deleted.

Preview: give Preview its own `DATABASE_URL` (a test database) in Vercel.
Nothing migrates it automatically, so apply migrations to it yourself with
`alembic upgrade head` run from `backend/` with its `DATABASE_URL` set. The CI
backend job already applies all migrations from an empty PostgreSQL database as
a required gate.

The same job also blocks on:

- **Schema drift**: `alembic check` right after `alembic upgrade head` fails when the ORM models (`Base.metadata`) and the migrated schema disagree.
- **Migration round trip** (`tests/database/test_migration_roundtrip.py`, PostgreSQL only, on a throwaway database): every revision must upgrade, downgrade one step and upgrade again; `head -> base -> head` must restore an identical schema and leave no tables at `base`; and `alembic check` must report no drift.

A migration whose `downgrade()` fails or loses schema objects therefore cannot merge, which keeps rollback possible.

---

## 9. Planned autonomous release mode (not active)

The [Autonomous Software Delivery roadmap](AUTONOMOUS_DELIVERY.md) proposes a
protected release workflow. Until it is independently verified, authorized and
explicitly enabled, the procedure in sections 7 and 8 remains authoritative.
A draft workflow or a successful simulated rollback is not an operator approval.

The future gate must require all actual mandatory CI/security checks and
candidate-bound four-browser zero-flake evidence, not only the six named checks
listed in the current implementation. Missing, skipped, stale, pending,
failed or wrong-revision evidence blocks the release. Recheck the authorized
main SHA and matching immutable READY Vercel build immediately before migration
and again before promotion. Serialize promotions; abort on candidate drift.

Rehearse additive, backward-compatible migrations on isolated synthetic data.
Use a disposable test database and designated staging target; the current preview
build policy does not establish a production-equivalent staging deployment. A
new staging project, database branch, paid resource or credential requires its
own authorized setup. PR validation and deliberately failing smoke/rollback
rehearsals must not use production resources. Real production smoke remains safe
and revision-bound as described in section 5, including the canonical
non-mutating rate-limit rejection checks.

Before any authorized promotion, identify the previous healthy deployment and
verify it is an available rollback target. If same-SHA post-promotion verification
fails, a protected, authorized rollback restores that deployment and verifies
its serving SHA and smoke again. A rollback is a code operation: never perform
an automatic destructive database downgrade. Record a failed rollback as an
incident and stop for escalation.

**One-time operator decisions:** the proposed `production-release` environment,
least-privilege scoped Vercel credential and `AUTO_RELEASE_ENABLED` control need
owner authorization after successful isolated rehearsal. Keep the flag off until
both the gates and authorization are verified. Automatic production release
also requires authentic, fresh same-SHA staging rehearsal via
`--require-staging`; the mock rehearsal is not sufficient and an unconfigured
real staging job fails closed. Do not weaken branch protections,
required reviewers or protected environments. Disable the flag as the emergency
stop; retain evidence and reconcile any release already in progress.
