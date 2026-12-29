# QA Alerting

`qa-engine/qa_alert.py` turns the outcome of a scheduled or production check
into **one GitHub issue per alert source**, with an optional Slack message.
It uses only the Python standard library.

## Where it runs

Each workflow below calls the reusable workflow
`.github/workflows/slack-alert.yml` as its last job. It never runs for pull
requests (those are validation runs).

| Workflow | Source | Alerts on |
|---|---|---|
| post-deploy-smoke.yml | `post-deploy-smoke` | routine production observation on trusted main; independently stable serving SHA |
| post-deploy-smoke.yml | `post-deploy-smoke-release` | explicit trusted main release observation for expected candidate SHA |
| nightly-performance.yml | `nightly-performance` | schedule, manual main runs |
| nightly-llm-eval.yml | `nightly-llm-eval` | schedule (once opted in) |
| api-fuzz.yml | `api-fuzz` | schedule, push to main |
| mutation-testing.yml | `mutation-testing` | schedule |
| codeql.yml | `codeql` | schedule, push to main |
| supply-chain.yml | `supply-chain` | schedule, push to main |
| qa-value-metrics.yml | `qa-value-metrics` | schedule |
| publish-test-evidence.yml | `publish-test-evidence` | schedule |
| migrate-production.yml | `migrate-production` | main-only `mode=apply` with verified target SHA |
| migrate-production.yml | `migrate-production-check` | main-only, read-only `mode=check` |
| uptime-probe.yml | `uptime-probe` | schedule (every 10 min), manual main runs |
| db-health.yml | `db-health` | schedule, manual main runs |
| dast-zap.yml | `dast-zap` | weekly schedule, manual main runs (not pull requests) |
| nightly-cross-browser.yml | `nightly-cross-browser` | schedule, manual main runs; one issue for the whole browser/phone matrix |
| branch-cleanup.yml | `branch-cleanup` | daily sweep, manual main sweeps (not the after-merge pull request runs) |

`migrate-production.yml` uses separate main-only alert sources for apply
and read-only check mode. A successful read-only check cannot close a failed
apply incident. Recovery of an apply incident requires a successful apply
for the verified target SHA; no smoke or dry-run result substitutes for it.

A required monitoring observation that fails or cannot establish its revision
must not appear green. A disabled optional LLM evaluation is not evidence of a
measured pass. Routine observations compare the stable actual serving revision
separately from current main; a healthy rollback must not close a failed explicit
release incident. An explicit promotion check verifies its expected candidate SHA.

Every scheduled workflow has this alert job, except `slo-report.yml` (a
read-only weekly report; the uptime probe it reads alerts on its own).
`tests/unit/test_scheduled_workflow_alerts.py` fails if a scheduled workflow
has no alert job, if the job could fire on pull requests, if two workflows
share a source, or if this table misses one.

Not wired: `slo-report.yml` (see above), `ci.yml` (push-to-main failures show
on the commit checks; not covered yet) and `visual-baselines.yml` (pull
request and manual runs only).

Slack stays quiet by design: it posts only when an issue opens (first
failure) or closes (recovery), never for every failed run, so adding a
workflow here adds at most two messages per incident.

To add a workflow, give it a final job like this:

```yaml
  alert:
    needs: <job>
    if: always() && needs.<job>.result != 'skipped' && github.event_name == 'schedule'
    permissions:
      contents: read
      issues: write
    uses: ./.github/workflows/slack-alert.yml
    with:
      source: <slug>
      title: <issue title>
      result: ${{ needs.<job>.result }}
      evidence-artifact: <optional artifact name>
      summary-file: <optional .md inside that artifact>
    secrets:
      SLACK_WEBHOOK_URL: ${{ secrets.SLACK_WEBHOOK_URL }}
```

## What it alerts on

| `--status` | What happens |
|---|---|
| `failure` | No open issue for the source: create one, then Slack "failing", if configured. Open issue exists: add a comment only (no Slack message). |
| `success` | Open issue exists: comment `Recovered in <run-url>` and close it (`state_reason=completed`), then Slack "recovered", if configured. No open issue: nothing. |
| `cancelled`, `skipped` | Nothing. Exit 0. |

## How issues dedupe and auto-close

Each alert issue has:

- the label `qa-alert` (created on first use; color `d73a4a`), and
- a hidden marker in the body: `<!-- qa-alert-source: <source> -->`.

The tool lists open `qa-alert` issues (all pages, pull requests skipped) and
matches the marker. So each source (for example `post-deploy-smoke` or
`nightly-performance`) has at most one open issue. Repeated failures add
comments to it; the next success closes it. A later failure opens a new issue.

Slack gets **one message per incident**: "failing" when the issue is opened
and "recovered" when it is closed. Repeated failures while the issue is open
only add a GitHub comment, so a failure that lasts many runs does not post a
Slack message per run. Follow the issue for every run's details.

The issue and comments hold the status, run link, revision, UTC time and the
`--summary-file` Markdown (cut at 60,000 characters).

## Usage

```bash
python qa-engine/qa_alert.py --source post-deploy-smoke --status failure \
  --title "Post-deploy smoke failed" --summary-file smoke.md \
  --run-url https://github.com/<owner>/<repo>/actions/runs/<id> --revision <sha>
```

- `--source` must match `^[a-z0-9][a-z0-9-]{0,63}$`.
- `--run-url` must be `https`.

Environment:

| Variable | Required | Purpose |
|---|---|---|
| `GITHUB_TOKEN` | yes (not for `--dry-run`) | Needs `issues: write` permission. |
| `GITHUB_REPOSITORY` | yes | `owner/name`; set by GitHub Actions. |
| `GITHUB_API_URL` | no | Default `https://api.github.com`. |
| `SLACK_WEBHOOK_URL` | no | Slack incoming webhook. |

Exit codes: `0` handled or nothing to do, `1` GitHub API error, `2` bad input.

## Optional Slack

Create a Slack **incoming webhook** for the target channel and save its URL
as the repository secret `SLACK_WEBHOOK_URL`. If it is not set, the tool logs
`Slack not configured, skipped` and continues.

Slack is best-effort: a Slack error is logged as a warning and never fails
the alert job. GitHub API errors do fail it (exit 1).

## Safety

- The token and webhook URL are never printed; error text is redacted.
- Every request has a 20-second timeout.
- Only the issue with this source's marker is commented on or closed.

## Test it safely

`--dry-run` prints the intended actions as JSON and makes no network calls
(no token needed):

```bash
python qa-engine/qa_alert.py --source nightly-performance --status failure \
  --title "Nightly performance failed" --dry-run
```

Unit tests (fake HTTP, no network):

```bash
PYTHONPATH=.:backend:qa-engine:ai-engine python -m pytest tests/unit/test_qa_alert.py -q
```

---

## Planned autonomous monitoring evidence (not yet active)

The future [Autonomous Delivery operations phase](AUTONOMOUS_DELIVERY.md#2-seven-implementation-phases)
will extend the existing workflow results with measured outcomes and freshness.
The table and CLI above describe current behavior; this proposal does not change
it or imply a new status CLI is installed.

Proposed additional alert source (only after the release workflow is adopted and
explicitly enabled):

| Workflow | Source | Alerts on |
|---|---|---|
| release-production.yml | `release-production` | authorized automatic main releases when enabled; failure or measured recovery, not pull requests or intentionally skipped releases |


A monitor should distinguish a fresh, actual measured pass, an actual failure,
and NOT_MEASURED (missing, unavailable, stale, skipped or incomplete evidence).
A successful wrapper job that never ran a required measurement cannot close an
incident or satisfy a release gate. Bind release-relevant measurements to the
expected serving revision, run identity, timestamp and artifacts. Quarantine or
recheck evidence errors without claiming that the live service is down.

Retain source deduplication, capture meaningful failure/recovery evidence and
require fresh, same-source measurements before auto-closing real failures. A
watchdog should identify stale or unmeasured mandatory monitors instead of
silently treating absence as good health. The correction proposal must re-enter
scoped development, independent CI and protected release; an alert alone never
authorizes a deployment. Recovery rehearsals and negative controls stay in
isolated environments, not the live database.
