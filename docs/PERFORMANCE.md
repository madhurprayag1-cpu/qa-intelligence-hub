# Performance testing: stress, soak and cold start

The nightly smoke (`nightly-performance.yml`, see `docs/NIGHTLY_CHECKS.md`)
runs 10 Locust users for 60 s against a SUT on the CI runner. It proves the
app meets its latency budget at light load. It does not show where the app
breaks, whether it degrades over time, or how slow the first request after
idle is on Vercel plus Neon. These three runs cover that (gap review S8).

**Status:** the GitHub workflow for them, `load-stress-soak.yml`, starts by hand only and,
as of 25 December 2026, had never run on GitHub. The only results here are the local ones under
[Example](#example-local-uvicorn-own-postgres-one-process-2026-12-14).

| Run | Question it answers | Pass rule (`.qa/perf-thresholds.json`) |
|---|---|---|
| `stress` | At how many users does p95 or the error rate break? | Ramp `ramp.start_users` up by `step_users` to `max_users`, `step_duration_s` each. A step breaks when p95 > `max_p95_ms`, failure ratio > `max_failure_ratio` or it served fewer than `min_requests_per_step`. The knee is the last step that held; fails when knee < `min_knee_users`. Also reports peak throughput and the user count where it peaked. |
| `soak` | Does latency drift or do errors appear under steady load? | `steady.users` for `duration_s`, in `window_s` windows; the first `warmup_windows` are not scored. Checks overall p95 and failure ratio, every window's failure ratio, no empty window, and p95 drift = mean p95 of the last quarter of windows / the first quarter <= `max_p95_drift_ratio`. |
| `cold-start` | How slow is the first request after idle? | Wait `probe.idle_s`, open a new connection, GET each path once (cold), then `warm_samples` warm rounds. First request <= `max_first_request_ms`, every cold request <= `max_cold_request_ms`, no failed request. Reports cold/warm ratio per path. |

The thresholds are starting values. Tune them per target; a serverless
deployment and a CI runner need different numbers (docs/ENGINEERING_PRINCIPLES.md section 24).

## Safety

- Read-only: only GET, only `/health`, `/health/ready`, `/airports`,
  `/airlines`, `/search/flights` and `/bookings/ancillaries/catalog`. A
  profile with any other path is rejected before a request is sent.
- Targets: loopback (local SUT) or an https host that matches
  `allowed_host_patterns` in `.qa/deploy-smoke.json` (this project's own
  Vercel hosts). Nothing else.
- Production (`qa-intelligence-hub-flax.vercel.app`, or the host of the
  `SMOKE_PRODUCTION_URL` repository variable) is refused unless the workflow
  input `confirm_production` is that exact hostname (CLI: `--allow-production`).
  A production run costs Vercel function time and Neon compute, and the
  uptime probe shares the same deployment: keep stress steps short.
- Preview URLs sit behind Vercel Deployment Protection and answer 401, which
  counts as failures. No bypass token is sent.

## Run it

GitHub: Actions > "Load Stress / Soak / Cold Start" > Run workflow
(`workflow_dispatch` only). Inputs: `target_base_url` (`local` starts the SUT
in the job on an ephemeral Postgres), `profile`, `duration_s` (stress: per
step; soak: total; cold-start: idle wait; empty = profile default) and
`confirm_production`. The JSON and Markdown reports are in the
`load-<profile>-evidence` artifact and the job summary.

Locally against your own SUT (repo root on `PYTHONPATH`):

```bash
python tests/performance/stress_soak.py run --profile stress \
  --base-url http://127.0.0.1:8000 --duration-s 5 --output-json stress.json
python tests/performance/stress_soak.py run --profile soak \
  --base-url http://127.0.0.1:8000 --duration-s 240
python tests/performance/stress_soak.py run --profile cold-start \
  --base-url http://127.0.0.1:8000 --duration-s 20
# Validate profile and target only, send nothing:
python tests/performance/stress_soak.py run --profile soak \
  --base-url https://<host> --dry-run
```

Exit codes: 0 pass, 1 threshold breached, 2 bad input or refused target.

## Reading the results

- Stress knee vs peak throughput: past the throughput peak, more users only
  queue, so p95 climbs while RPS stays flat or drops. The knee is where p95 or
  errors cross the limit.
- Soak drift near 1.0 is stable. A rising drift with flat traffic points at a
  leak, a growing table scan or connection-pool exhaustion.
- Cold start: a cold/warm ratio near 1 means the target was not cold. On
  production, other traffic can keep the function warm; the uptime probe does not,
  because it really runs only about 4 times a day
  ([UPTIME_MONITORING.md](UPTIME_MONITORING.md)). `/health/ready` is the path that also
  wakes the database.

## Example (local uvicorn, own Postgres, one process, 2026-12-14)

The load generator and the SUT shared one machine, so these numbers only
prove the tool works; they are not a capacity claim.

- Stress, 5 s steps, default limits: no break up to 60 users; p95 rose from
  23 ms (5 users) to 518 ms (60 users); throughput peaked near 150 RPS at
  25 to 35 users. With `max_p95_ms` lowered to 150 the knee was 30 users
  (broke at 35: p95 151.8 ms).
- Soak, 5 users for 240 s (60 s windows): 1771 requests, 0 failures, overall
  p95 14.1 ms, drift ratio 0.88; 7/7 checks passed.
- Cold start, 20 s idle: first request 4.8 ms (local, so not a real cold
  start); 3/3 checks passed.

Unit tests for the threshold, knee, drift, probe and target-guard logic:
`tests/performance/test_stress_soak.py`.
