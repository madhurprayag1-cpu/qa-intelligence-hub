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
| post-deploy-smoke.yml | `post-deploy-smoke` | production deploys, schedule, manual main runs on the production URL |
| nightly-performance.yml | `nightly-performance` | schedule, manual main runs |
| nightly-llm-eval.yml | `nightly-llm-eval` | schedule (once opted in) |
| api-fuzz.yml | `api-fuzz` | schedule, push to main |
| mutation-testing.yml | `mutation-testing` | schedule |
| codeql.yml | `codeql` | schedule, push to main |
| supply-chain.yml | `supply-chain` | schedule, push to main |
| qa-value-metrics.yml | `qa-value-metrics` | schedule |
| publish-test-evidence.yml | `publish-test-evidence` | schedule |
| migrate-production.yml | `migrate-production` | every run (manual dispatch from the nightly deploy, `mode=check` or `mode=apply`) |

`migrate-production.yml` is dispatch-only, so its alert job runs on every
run. A failed run opens (or comments on) the `migrate-production` issue. Any
successful run closes an open one, including a `mode=check` run, which changes
nothing in the database. So after a failed `mode=apply`, a passing
`mode=check` also closes the issue: confirm the database is at head before
promoting.

Not wired: `ci.yml` (push-to-main failures show on the commit checks; not
covered yet), `visual-baselines.yml` (pull request and manual runs only) and
`branch-cleanup.yml` (housekeeping, not a quality signal).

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
