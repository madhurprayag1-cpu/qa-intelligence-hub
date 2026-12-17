# Post-deploy smoke checks

PR CI tests a local build. It cannot tell whether the app Vercel actually
serves is healthy (bad rewrite, missing bundle, unreachable database, stale or
broken production). `.github/workflows/post-deploy-smoke.yml` checks the
deployed app itself: GET checks first, then (production profile only) a
same-IP rate-limit check that also sends `POST` requests with body `[]`,
which the API rejects with 422 before any handler runs (see
[DEPLOYMENT.md section 5](DEPLOYMENT.md#5-post-deployment-smoke-verification)).

## When it runs

| Trigger | Target | Profile |
|---|---|---|
| `deployment_status` = `success`, environment `Production` | production domain (`vars.SMOKE_PRODUCTION_URL`, default `https://qa-intelligence-hub-flax.vercel.app`) | `production` |
| `deployment_status` for a Preview deployment | skipped (job shows as skipped) | - |
| Every 6 hours (`23 */6 * * *` UTC) | production domain | `production` |
| PRs that change the workflow, `.qa/deploy-smoke.json` or `qa-engine/deploy_smoke.py` | production domain | `production` |
| `repository_dispatch` `post-deploy-smoke` with `client_payload.expected_revision` (sent after the 8 PM promotion) | production domain | `production` |
| Manual (`workflow_dispatch`) | `url` input, or the production domain | `profile` input (`preview` only works for an unprotected URL); optional `expected_revision` input |

It never triggers a deployment and is not a required PR check.

## Promotion gate (8 PM production promotion)

The promotion itself runs outside this repo. Two repo pieces gate it; the
exact commands are in [DEPLOYMENT.md](DEPLOYMENT.md#7-promoting-to-production-8-pm):

1. **Before promoting**: `scripts/check_sha_green.py --sha <SHA>` exits 0 only
   if the required checks `backend`, `frontend`, `e2e`, `checkpoint`,
   `sbom-and-scan (backend)` and `sbom-and-scan (frontend)` all have a
   completed, successful GitHub Actions run on that exact commit (the newest
   run per check decides; missing, pending, skipped or failed blocks). Exit 1:
   do not promote. Exit 2: bad input, token or API error; do not promote.
2. **After promoting**: dispatch this workflow with the promoted SHA as the
   expected revision. The smoke reads `/health` and, while it does not serve
   that SHA, reads it again (8 more reads, 15 s apart: at most about 2
   minutes). Only then do the checks run, and the `/health` response the
   checks themselves get must still report that SHA. Otherwise the run fails
   with a `deployed-revision` result. So the checks never pass on an older
   build that happens to answer on the production domain.

A `repository_dispatch` needs a full 40-character SHA; the manual
`expected_revision` input accepts 7-40 hex characters. Payload values reach
the shell only through environment variables and are validated before use.

## What it checks

Checks live in `.qa/deploy-smoke.json`, one profile per environment. The
`production` profile:

| Check | Path | Catches |
|---|---|---|
| `api-health` | `/health` | API down; wrong environment; production not read-only (`public_demo_read_only` must be `true`); missing `x-request-id`, `nosniff`, `X-Frame-Options: DENY` |
| `spa-shell` | `/` | Broken frontend build: page must render the root element, and every `/assets/*.js`/`*.css` bundle it references must return 200 |
| `unknown-path-404` | `/smoke-check/no-such-page` | Unknown paths answering a soft 200: must return status 404 with the "Page not found" page (`dist/404.html`), not the app shell. Blocking: a soft 200 fails the run |
| `db-backed-airports` | `/airports` | Airline domain: database unreachable or unseeded; API rewrite serving HTML instead of JSON |
| `fintech-defect-catalog` | `/fintech/defects` | FinTech router not mounted or not rewritten to the API |
| `healthcare-practitioners` | `/healthcare/practitioners` | Healthcare router not mounted or not rewritten to the API |
| `telecom-plans` | `/telecom/plans` | Telecom router not mounted or not rewritten to the API |
| `ecommerce-products` | `/ecommerce/products` | E-commerce catalog (database-backed) empty or unreachable |
| `evidence-latest` | `/qa/evidence/latest?limit=1` | QA evidence missing from the deployment: `total_tests` and `filtered_count` must be at least 1 |
| `openapi-contract` | `/openapi.json` | Routes missing from the deployed API |

The domain routes are public reads in the production guard
(`backend/app/core/production_safety.py`, see
[SECURITY_ENDPOINT_INVENTORY.md](SECURITY_ENDPOINT_INVENTORY.md)).
`tests/unit/test_deploy_smoke_routes.py` runs every JSON check of the
`production` profile against the app with that guard on, so a check that
production would hide fails in CI first.

A check with `"blocking": false` still runs, but its failure is reported as a
non-blocking warning and never fails the run. No check in the repository
config uses it now (`test_every_production_check_is_blocking`).
`unknown-path-404` was non-blocking until production served the real 404
page; Post-Deploy Smoke runs 49932862861 and 49935074511 on `main`
(2026-12-16) got 404 from it, so it is blocking again
(`test_unknown_path_check_is_blocking`). Use the flag only for a new check
that `main` gets before the nightly 8 PM promotion ships what it tests, and
remove it after that promotion.

Each check can also set `max_latency_ms`. Budgets include Vercel cold starts.
The `preview` profile is a smaller set without production-only assertions,
for manual runs against an unprotected preview URL.

Retries: network errors and 502/503/504 are retried (3 attempts, linear
back-off) to absorb cold starts. Other statuses fail at once.

## Evidence

The job summary shows a verdict table. The `post-deploy-smoke-evidence`
artifact holds `deploy-smoke.json` with the target, profile, environment,
revision (`deployment.sha` or the dispatched expected revision; `unknown` for
scheduled runs and manual runs without one), `served_revision` (the commit
`/health` reports), `revision_observations` (every `/health` read, in order)
and per-check results.

Exit codes of `qa-engine/deploy_smoke.py`: 0 pass, 1 a check failed,
2 bad input (config, profile, or a URL that is not allowed).

## Safety

- The regular checks are GET only. The rate-limit check (production profile,
  run last) also sends `POST` with body `[]` to `/qa/self-heal/selector`,
  `/qa/regression/impact` and `/qa/reporting/release-report`; the API rejects
  each with 422 before the handler runs, and the burst stops at the first
  other status. The only write is the limiter's own counter row, which every
  rate-limited request writes, GET included.
- The base URL must be `https` and its host must fully match one of
  `allowed_host_patterns`: this project's production domain, per-deployment
  URLs and branch aliases (team scope `qa-intelligence-hub`), not any
  `*.vercel.app`. A forged URL cannot point the job at another host.
- The production target is a fixed domain, never a URL from the event payload.
- Asset checks require a JS/CSS content type, so a missing bundle answered
  with an HTML page (the 404 page or the app shell) fails. A body shorter than its
  `Content-Length` fails, so a truncated bundle is not reported healthy.
- Redirects are not followed.
- Event values reach the shell only through environment variables.

## Why previews are not smoke-tested

The Vercel project has Deployment Protection on every deployment URL except
its domains, so preview URLs answer 401 to anonymous requests. Vercel's
Protection Bypass for Automation token is project-wide, and a preview runs
unmerged PR code that could capture it from the request header and then
open every protected deployment. So the workflow never sends a bypass token,
and preview deployment events skip the job. Previews are covered by PR CI
(backend, frontend, e2e).

## Run locally

```bash
python qa-engine/deploy_smoke.py --base-url https://qa-intelligence-hub-flax.vercel.app \
  --profile production --output-json smoke.json --output-markdown smoke.md
python -m pytest tests/unit/test_deploy_smoke.py tests/unit/test_deploy_smoke_routes.py \
  tests/unit/test_check_sha_green.py -q
```

## Known limits

- Scheduled runs and manual runs without `expected_revision` only warn when
  production lags `main` (revision drift); they do not fail on it.
- Runs triggered by `deployment_status` only warn (they do not fail) when
  production still serves an older build than the deployment's SHA; failures
  come from the scheduled and dispatched runs.
- The promotion itself, and running the two gate steps at 8 PM, happen
  outside this repo. The repo cannot force that process to run them.
- Read-only by design: it does not exercise booking or payment journeys.
