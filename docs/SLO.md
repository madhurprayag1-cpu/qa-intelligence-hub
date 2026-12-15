# Service Level Objectives (SLOs)

Status: **targets defined, readiness availability computed weekly; other
SLIs partial.** This page states the targets and how each one is measured
today. Where no automated measurement exists yet, it says so.

## Health probes

| Probe | Purpose | Touches dependencies | Healthy | Unhealthy |
|---|---|---|---|---|
| `GET /health` | Liveness: the process is up | No | 200 `{"status": "healthy"}` | No answer / 5xx |
| `GET /health/ready` | Readiness: the API can serve database-backed requests | Yes, `SELECT 1` on the app's DB session | 200 `{"status": "ready"}` | 503 `{"status": "not_ready"}` |

Rules:

- **Liveness must stay cheap.** Restarting the process does not fix a database
  outage, so `/health` never calls the database. An orchestrator that restarts
  on liveness failure would otherwise restart-loop during a DB incident.
- **Readiness decides traffic and deploy success.** Post-deploy smoke checks
  and load balancers should use `/health/ready`.
- **Bounded probe time.** PostgreSQL connects time out after
  `DB_CONNECT_TIMEOUT_SECONDS` (default 5 s, app-wide), and the readiness
  query runs with a transaction-scoped `statement_timeout` of
  `HEALTH_DB_STATEMENT_TIMEOUT_MS` (default 2000 ms). Either timeout returns
  503. Callers should still set a client timeout (for example
  `curl --max-time 10`) to cover cold starts.
- **No sensitive detail in responses.** A failed check returns
  `"error": "unavailable"`; only the exception type is logged server-side.
- Responses carry `Cache-Control: no-store` so a cached "ready" cannot hide an outage.

Readiness response shape:

```json
{
  "status": "ready",
  "service": "qa-intelligence-hub-api",
  "version": "0.1.0",
  "revision": "0123456789abcdef0123456789abcdef01234567",
  "checks": {"database": {"status": "up", "latency_ms": 1.42, "error": null}}
}
```

**Deployed revision.** Both probes return `revision`: the deployed git commit
SHA, taken from `APP_REVISION`, else Vercel's runtime `VERCEL_GIT_COMMIT_SHA`.
It is lowercased and must match `^[0-9a-f]{7,40}$`; an unset or invalid value
is reported as `"unknown"`, never echoed. `qa-engine/deploy_smoke.py` reads it
from the `api-health` check's `/health` response and records it as
`served_revision`. With `--expected-revision` (env `SMOKE_EXPECTED_REVISION`)
the run fails with a `deployed-revision` result ("production serves X,
expected Y") unless the SHAs match (case-insensitive; a short SHA of 7+
characters may be a prefix of the full one). If the first read does not match,
`/health` is read again up to `--revision-polls` times (default 8,
`--revision-poll-interval` 15 s apart, about 2 minutes) before the run fails:
right after Vercel reports a Production deployment as successful, the domain
answered `"unknown"` on 9 of 9 runs (2026-12-14) and served the correct SHA
minutes later. Every read is kept in `revision_observations`. `--warn-revision` (env
`SMOKE_WARN_REVISION`) only adds a warning and `revision_drift: true` to the
report and never fails the run. Without either flag the served revision is
informational.

## Objectives

Window: rolling 30 days. Error budget = 100% − target.

| SLI | Definition | Target | Error budget (30 d) | Measured by today |
|---|---|---|---|---|
| Readiness availability | Share of `/health/ready` probes that return 200 | 99.5% | ~3.6 h not ready | Uptime probe every 10 min (`uptime-probe.yml`); error budget computed weekly by `slo-report.yml` (see below). |
| API availability | Share of API requests that do not return 5xx | 99.5% | 0.5% of requests | Not measured continuously. Vercel runtime logs can be queried manually. |
| API latency | p95 latency per endpoint | Limits in `.qa/perf-thresholds.json` (e.g. aggregate p95 ≤ 750 ms, `/search/flights` ≤ 500 ms) | 5% of requests may exceed | Nightly performance gate against a CI instance (`docs/NIGHTLY_CHECKS.md`), not production. |
| Readiness check latency | `checks.database.latency_ms` | < 100 ms | — | Reported per call in the readiness body. |

These are portfolio-demo targets for a free-tier deployment (serverless cold
starts, shared Postgres), not contractual commitments.

## How the numbers are computed

`scripts/slo_report.py`, run by `.github/workflows/slo-report.yml` every
Monday 06:17 UTC and on demand (`workflow_dispatch`), writes an error-budget
report to the job summary. It is read-only (`actions: read`,
`contents: read`) and lists the runs of `uptime-probe.yml` on `main` through
the GitHub REST API, one day at a time.

- **Sample:** one completed probe run. `success` (HTTP 200 within 3 tries)
  is good; `failure` and `timed_out` are bad; `cancelled`, `skipped` and
  other conclusions, and runs not yet completed, are ignored.
- **Target:** read from the "Readiness availability" row above, so this
  table stays the single source of truth.
- **Windows:** rolling 7 and 30 days, ending when the report runs.
- **Availability** = good / (good + bad). With no counted runs the report
  says "no data", never 100%.
- **Error budget** = (100% − target) × counted runs, in bad runs; also shown
  as time (window × (100% − target), 216 min for 30 days).
- **Consumed** = bad / budget; **remaining** = 100% − consumed (negative
  when overspent, status "exhausted").
- **Burn rate** = (bad / counted) / (100% − target). 1.0x spends exactly the
  budget over the window; above 1.0x the budget runs out early.
- **Estimated time not ready** = bad runs × 10-minute probe interval.
- **Coverage** = counted runs / runs the schedule should produce. GitHub may
  delay or drop scheduled runs (`UPTIME_MONITORING.md`), so low coverage
  means the numbers rest on fewer samples.

Limits: a run also fails if its `alert` job fails while the probe passed, so
that rare case counts as bad. Latency is not computed: the probe records
response time only in job logs, and downloading every log would exceed the
API rate limit.

## Error budget policy

- Budget remaining: ship normally.
- Budget exhausted: prioritise reliability fixes over features until the
  rolling window recovers.
- Any readiness failure after a deploy blocks calling that deploy verified
  (see `DEPLOYMENT.md`, section 5).

## Gaps (not implemented)

- No metrics/OTel pipeline, so API availability (5xx share) is not computed
  automatically. Readiness availability is computed from the GitHub-hosted
  uptime probe, which is best effort, not a true external monitor.
- No latency SLI is computed from production probes.
- No per-request latency histogram is exported; request IDs exist for tracing
  individual requests only.
