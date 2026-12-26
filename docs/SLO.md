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
| Readiness availability | Share of `/health/ready` probes that return 200 | 99.5% | ~3.6 h not ready | Uptime probe (`uptime-probe.yml`), scheduled every 10 min but run about 4 times a day (see "Measured values"); error budget computed weekly by `slo-report.yml` (see below). |
| API availability | Share of API requests that do not return 5xx | 99.5% | 0.5% of requests | Not measured continuously. Vercel runtime logs can be queried manually. |
| API latency | p95 latency per endpoint | Limits in `.qa/perf-thresholds.json` (e.g. aggregate p95 ≤ 750 ms, `/search/flights` ≤ 500 ms) | 5% of requests may exceed | Nightly performance gate against a CI instance (`docs/NIGHTLY_CHECKS.md`), not production. |
| Readiness check latency | `checks.database.latency_ms` | < 100 ms | — | Reported per call in the readiness body. Not met in the last sample (see "Measured values"). |

These are portfolio-demo targets for a free-tier deployment (serverless cold
starts, shared Postgres), not contractual commitments.

## Measured values

Small samples, read once by hand. They show what was seen on those dates, not a
long-term average.

| What | Value | Dates (UTC) | Method |
|---|---|---|---|
| Uptime probe runs | 43 runs in 10 days, about 4 a day and 3% of the 10-minute plan; gaps of 2.9 h to 17.3 h, median 5.3 h | 2026-12-15 13:30 to 2026-12-25 15:39 | Run list of `uptime-probe.yml` from the GitHub API |
| Readiness result | 43 of 43 runs passed; in 2 of them (20 and 25 December) the first try got no answer within 10 s and the second try passed | Same | Job log of each run |
| Readiness response time, whole request | Median 4.3 s, range 0.3 s to 6.6 s, over the 43 tries that answered 200 | Same | `curl` total time in the job logs, from GitHub-hosted runners |
| Readiness check latency (`checks.database.latency_ms`) | Median 160 ms, range 151 ms to 689 ms, 7 samples; the first call was the slowest. **All 7 miss the 100 ms target** | 2026-12-25 14:41 to 14:52 | `GET /health/ready` by hand, value read from the body |
| Weekly SLO report | 100.000% from 27 good and 0 bad runs; coverage 3% of 1,008 planned runs (7 days) | 2026-12-21 | [Run 50835130340](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/50835130340) |
| Database size | 19.0 MB | 2026-12-25 | [DB Health run 51784950873](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/51784950873) |

What this does and does not show:

- 100% from this few samples does not prove 99.5% availability. An outage of several
  hours could fall between two probes.
- The long whole-request times fit a cold start of the function and the database after an
  idle period. That cause is an inference; it was not measured separately.
- The 100 ms target stays as a goal. It is not a claim about production.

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
- **Estimated time not ready** = bad runs × 10-minute probe interval. With the real
  gaps of several hours between runs, this can be far too low.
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

## Free-plan limits

The setup docs ([DEPLOYMENT.md](DEPLOYMENT.md), [OBSERVABILITY_SETUP.md](OBSERVABILITY_SETUP.md),
[LLM_EVAL.md](LLM_EVAL.md)) use the free plans below. Confirm the plan in each vendor's
console: this table only repeats what the vendor pages say. All pages were read on
2026-12-25 through a stored copy; "copy" is the date of that copy.

| Service and plan | Limits that matter here | When a limit is reached | Source |
|---|---|---|---|
| Vercel Hobby | Per month: 1,000,000 function invocations, 4 CPU-hours of active CPU, 360 GB-hours of memory, 100 GB of fast data transfer. Also 100 deployments a day and 1 hour of runtime logs | "In most cases" the feature cannot be used again until 30 days have passed | [Hobby plan](https://vercel.com/docs/plans/hobby), updated 2026-11-12, copy 2026-12-24 |
| Neon Free | Per project: 100 CU-hours a month, 1 GB of storage, 5 GB of public transfer a month, 1 manual snapshot, restore history of up to 6 hours (at most 1 GB of changes). Compute sleeps after 5 minutes idle | CU-hours or transfer used up: compute is suspended. Storage full: writes that need space fail | [Plans](https://neon.com/docs/introduction/plans), updated 2026-12-23, copy 2026-12-25 |
| Sentry Developer | 5,000 errors, 5 million spans, 50 replays, 1 user, 30-day lookback | The page does not say | [Pricing](https://sentry.io/pricing/), no page date, copy 2026-12-24 |
| Gemini API free tier | Limits apply per project, not per key. The page gives no numbers; they are shown in Google AI Studio | A rate limit error; the nightly evaluation has logged HTTP 429 | [Rate limits](https://ai.google.dev/gemini-api/docs/rate-limits), updated 2026-10-28, copy 2026-11-02 |

If the Neon compute is suspended, `/health/ready` answers 503 and database-backed pages
fail until it is back. The database size check compares with 512 MB by default
([DB_MONITORING.md](DB_MONITORING.md)), which is stricter than the 1 GB on Neon's page.

## Gaps (not implemented)

- No metrics/OTel pipeline, so API availability (5xx share) is not computed
  automatically. Readiness availability is computed from the GitHub-hosted
  uptime probe, which is best effort, not a true external monitor.
- No latency SLI is computed from production probes.
- No per-request latency histogram is exported; request IDs exist for tracing
  individual requests only.
