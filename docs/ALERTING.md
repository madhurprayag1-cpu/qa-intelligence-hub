# QA Alerting

`qa-engine/qa_alert.py` turns the outcome of a scheduled or production check
into **one GitHub issue per alert source**, with an optional Slack message.
It uses only the Python standard library.

Wired into: post-deploy-smoke.yml and nightly-performance.yml

## What it alerts on

| `--status` | What happens |
|---|---|
| `failure` | No open issue for the source: create one. Open issue exists: add a comment. Then Slack, if configured. |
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
