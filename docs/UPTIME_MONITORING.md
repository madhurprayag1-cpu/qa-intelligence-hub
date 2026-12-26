# Uptime monitoring

`.github/workflows/uptime-probe.yml` checks that production is ready to serve
database-backed requests, between the 6-hourly full smoke runs of
[post-deploy-smoke.yml](POST_DEPLOY_SMOKE.md).

## What it checks

| | |
|---|---|
| Request | `GET <production URL>/health/ready` (read-only; runs `SELECT 1`, see [SLO.md](SLO.md)) |
| Production URL | `vars.SMOKE_PRODUCTION_URL`, default `https://qa-intelligence-hub-flax.vercel.app` (same as the smoke workflow) |
| Pass | HTTP 200 |
| Retries | 3 tries, 10 s timeout each, 10 s apart; passes on the first 200 |
| Schedule | Set to every 10 minutes (`4-59/10 * * * *` UTC), plus manual `workflow_dispatch` |
| Real cadence | About 4 runs a day (see below) |

Only the status code and timing are recorded; the response body is discarded.

## How often it really runs

GitHub drops most of the scheduled runs. From the first run (2026-12-15 13:30 UTC) to
2026-12-25 15:39 UTC the workflow ran 43 times, where a 10-minute schedule would give
about 1,450. That is 3% of the plan, or about 4 runs a day. The gap between two runs was
2.9 to 17.3 hours, with a median of 5.3 hours. All 43 runs passed; two of them needed a
second try. Source: run list and job logs of `uptime-probe.yml`, read on 2026-12-25.

So this check can miss an outage of several hours, and its alert can come hours late. It
does not keep the site warm and does not support an availability figure on its own (see
"Measured values" in [SLO.md](SLO.md)).

## Alerts

The `alert` job uses `qa-engine/qa_alert.py` with source `uptime-probe`, the
same mechanism as the smoke and nightly workflows (see [ALERTING.md](ALERTING.md)):

- First failure: opens one `qa-alert` issue and posts to Slack if the
  `SLACK_WEBHOOK_URL` secret is set (skipped if not).
- Recovery: the next passing run comments "Recovered", closes the issue and
  posts the recovery to Slack.
- Further failures while the issue is open add a comment to it, with no new Slack
  message.

Alerts run for scheduled runs and for manual runs on `main`.

## Limits

- GitHub Actions cron is best effort. Runs can start late or be skipped under
  load, and here most are skipped (see above). Scheduled workflows are also
  disabled after 60 days without repository activity. This is not a true
  external monitor.
- It probes from GitHub's network only, one endpoint, with no latency SLO.
- On a private repository each run uses Actions minutes: 2 short jobs every
  10 minutes would be about 288 jobs a day, roughly 8,600 billed minutes a month
  if GitHub ran them all, well over the 2,000 free minutes. The repository is
  public today, so this costs nothing.

## Optional: external monitor (owner step)

For independent, on-time checks, add a free external monitor such as
UptimeRobot or Better Stack:

1. Create an HTTP(S) monitor for `https://qa-intelligence-hub-flax.vercel.app/health/ready`.
2. Interval 1-5 minutes; alert on any status other than 200.
3. Send alerts to the same Slack channel or email.

Keep this workflow as a backup. No account or secret is needed in this
repository for the external monitor.
