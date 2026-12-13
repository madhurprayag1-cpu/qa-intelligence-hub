# Post-deploy smoke checks

PR CI tests a local build. It cannot tell whether the app Vercel actually
serves is healthy (bad rewrite, missing bundle, unreachable database, stale or
broken production). `.github/workflows/post-deploy-smoke.yml` checks the
deployed app itself with read-only GET requests.

## When it runs

| Trigger | Target | Profile |
|---|---|---|
| `deployment_status` = `success`, environment `Production` | production domain (`vars.SMOKE_PRODUCTION_URL`, default `https://qa-intelligence-hub-flax.vercel.app`) | `production` |
| `deployment_status` = `success`, any other environment | the deployment's `environment_url` | `preview` |
| Every 6 hours (`23 */6 * * *` UTC) | production domain | `production` |
| PRs that change the workflow, `.qa/deploy-smoke.json` or `qa-engine/deploy_smoke.py` | production domain | `production` |
| Manual (`workflow_dispatch`) | `url` input, or the production domain | `profile` input |

It never triggers a deployment and is not a required PR check.

## What it checks

Checks live in `.qa/deploy-smoke.json`, one profile per environment. The
`production` profile:

| Check | Path | Catches |
|---|---|---|
| `api-health` | `/health` | API down; wrong environment; production not read-only (`public_demo_read_only` must be `true`); missing `x-request-id`, `nosniff`, `X-Frame-Options: DENY` |
| `spa-shell` | `/` | Broken frontend build: page must render the root element, and every `/assets/*.js`/`*.css` bundle it references must return 200 |
| `spa-deep-link` | `/smoke-check/deep-link` | Broken SPA rewrite (deep links 404) |
| `db-backed-airports` | `/airports` | Database unreachable or unseeded; API rewrite serving HTML instead of JSON |
| `openapi-contract` | `/openapi.json` | Routes missing from the deployed API |

Each check can also set `max_latency_ms`. Budgets include Vercel cold starts.
The `preview` profile is a smaller set without production-only assertions.

Retries: network errors and 502/503/504 are retried (3 attempts, linear
back-off) to absorb cold starts. Other statuses fail at once.

## Evidence

The job summary shows a verdict table. The `post-deploy-smoke-evidence`
artifact holds `deploy-smoke.json` with the target, profile, environment,
revision (`deployment.sha`; `unknown` for scheduled and manual runs, because
`/health` does not report the deployed commit) and per-check results.

Exit codes of `qa-engine/deploy_smoke.py`: 0 pass, 1 a check failed,
2 bad input (config, profile, or a URL that is not allowed).

## Safety

- GET only, so it is safe against production.
- The base URL must be `https` and its host must fully match one of
  `allowed_host_patterns`: this project's production domain, per-deployment
  URLs and branch aliases (team scope `qa-intelligence-hub`), not any
  `*.vercel.app`. A forged event URL cannot point the job, or the bypass
  secret, at another host.
- Preview runs require the deployment to be created by `vercel[bot]`.
- Asset checks require a JS/CSS content type, so a missing bundle that falls
  through to the SPA `index.html` rewrite fails.
- Redirects are not followed.
- Event values reach the shell only through environment variables.

## Protected preview deployments

The Vercel project has Deployment Protection on every deployment URL except
its domains, so preview URLs answer 401 to anonymous requests. To smoke-test
previews, create a Protection Bypass for Automation secret in Vercel and store
it as the repository secret `VERCEL_AUTOMATION_BYPASS_SECRET`. The job sends it
as the `x-vercel-protection-bypass` header and never prints it. Without the
secret, the `Smoke deployed app` job is skipped (shown as skipped, never
as green) and the run summary says **SKIPPED**.

## Run locally

```bash
python qa-engine/deploy_smoke.py --base-url https://qa-intelligence-hub-flax.vercel.app \
  --profile production --output-json smoke.json --output-markdown smoke.md
python -m pytest tests/unit/test_deploy_smoke.py -q
```

## Known limits

- The production check cannot prove which commit the domain serves: `/health`
  has no commit field. Adding one is part of the readiness-probe work.
- Read-only by design: it does not exercise booking or payment journeys.
