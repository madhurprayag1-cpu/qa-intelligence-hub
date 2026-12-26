# DAST: OWASP ZAP API scan

Workflow: [`.github/workflows/dast-zap.yml`](../.github/workflows/dast-zap.yml).
Rule overrides: [`.zap/rules.tsv`](../.zap/rules.tsv).

## The CI "Payload pattern check" step is not a scan

`ci.yml` has a step named **"Payload pattern check (not DAST; ZAP scan is
dast-zap.yml)"** (`qa-engine/security_scanner.py --mode gate`, which calls
`SecurityTestingAgent` in `ai-engine/agents.py`). It used to be called "Run
Automated DAST Security Scan", but it sends **no HTTP request** to the API. It
matches fixed payload strings (SQL injection, XSS, card-number patterns)
against regular expressions. It is a payload-pattern check, useful as a
unit-level guardrail, and its JSON report still feeds the release quality
gate, but it is not dynamic testing.

The ZAP workflow on this page is the real DAST: it sends attack requests to a
running API. `tests/unit/test_ci_hygiene.py` fails if a `ci.yml` step name
claims to be DAST again.

## What is scanned

- **Target:** a throwaway copy of the FastAPI backend on the runner
  (`127.0.0.1:8000`), backed by an ephemeral PostgreSQL 16 container with
  per-run credentials, Alembic migrations and the synthetic seed data. The
  setup is the same as the API fuzz job (`api-fuzz.yml`). No deployed
  environment (Preview or Production) is touched.
- **Scope:** every operation in the app's `/openapi.json`, except the
  operations in `.qa/api-fuzz.json` → `excluded_operations` (the agent
  orchestrator run, RCA remediation that runs pytest, and the built-in stress
  test). They are slow or generate their own load. The job fails if one of
  those paths no longer exists, so the list cannot go stale silently.
- **Auth:** requests carry a demo passenger token from
  `POST /auth/demo-session`, signed with a per-run JWT secret, so ZAP reaches
  authenticated routes and not only 401 responses. Admin-only routes are
  still reached as a passenger, which tests access control but not the
  admin-side code paths.
- **Tool:** `zaproxy/action-api-scan` v0.10.0 (pinned by commit SHA) running
  ZAP 2.17.1 (Docker image pinned by digest). ZAP imports the OpenAPI
  document, runs its passive rules on every response and the active
  `API-Minimal` policy (injection, path traversal, error disclosure and
  similar). If `.zap/rules.tsv` has an `IGNORE` line, ZAP switches to its
  larger `Default Policy` minus the ignored rules, so the scan takes longer.
  The active scan is capped at 30 minutes and 5 minutes per rule.

## When it runs

| Trigger | Why |
|---|---|
| Pull requests that change `backend/**`, `qa-engine/**`, `ai-engine/**` (both imported by the API), `.qa/api-fuzz.json` (excluded operations), `.zap/**` or the workflow | Catch new issues in API changes |
| Weekly, Mondays 03:17 UTC | Pick up new ZAP rules and drift |
| Manual (`workflow_dispatch`) | On demand |

It is **not a required status check**, so it never blocks a merge. Keep it
optional until the first findings are triaged. ZAP itself never opens GitHub
issues (`allow_issue_writing: false`) and the scan job has read-only
repository permissions.

**Alerts:** weekly and manual `main` runs end with the shared alert job
(`docs/ALERTING.md`, source `dast-zap`). A failed run opens one `qa-alert`
issue with the gate's alert table (`gate-summary.md` in the `zap-dast-report`
artifact) and, if `SLACK_WEBHOOK_URL` is set, one Slack message; the next
passing run closes it. Only that separate alert job can write issues. Pull
request runs never alert.

## Pass, warn and fail

The "Gate on ZAP alerts" step reads `report_json.json` after applying
`.zap/rules.tsv`:

- **High** risk alert → job **fails** (`::error` annotation).
- **Medium** risk alert → **warning** annotation; the job still passes.
- Low and Informational → listed in the job summary only.
- A broken scan (ZAP could not start, import the API or reach it) also fails
  the job: the ZAP step fails on ZAP exit code 3.

## How to read the report

1. Open the workflow run. The job summary lists each alert type with its rule
   id, risk (confidence), number of URLs and gate result.
2. Download the **`zap-dast-report`** artifact (kept 14 days). It holds
   `report_html.html` (open in a browser: each alert with the request,
   response evidence and fix advice), `report_json.json`, `report_md.md`, the
   OpenAPI document ZAP used (`zap-openapi.json`), `openapi-full.json` and the
   API server log (`api-server.log`, useful to match a 500 to a stack trace).
   The action also uploads the raw reports as `zap-api-scan-action`.
3. Look up a rule id at <https://www.zaproxy.org/docs/alerts/> for its meaning.
4. Treat each High alert as a bug until proven otherwise. Reproduce it against
   a local API with the request from the HTML report.

## How to tune rules

Edit `.zap/rules.tsv`. One line per rule, **tab separated** (a line with no
tab breaks the action's own parsing of the file; lines starting with `#` are
comments):

```
<rule id>	<LEVEL>	<reason and issue link>
<rule id>	OUTOFSCOPE	<regex on the alert URL>
```

| Level | Effect |
|---|---|
| `IGNORE` | Active rule is not run; its alerts are dropped from the gate |
| `INFO` | Kept in the report, never gates |
| `WARN` | Default: gate by risk (High fails, Medium warns) |
| `FAIL` | Any alert from this rule fails the job, whatever its risk |
| `OUTOFSCOPE` | Alerts from this rule (or `*` for all rules) on matching URLs are dropped from the gate. The regex is matched from the start of the URL (`re.match`, as ZAP does), so anchor it with `$` too |

Rules:

- Only ignore a rule after triage, with a reason and an issue link on the
  line. Prefer `OUTOFSCOPE` for one URL over `IGNORE` for the whole rule.
- The comment line right above an override is `# review-by: YYYY-MM-DD`
  (`tests/unit/test_ci_hygiene.py` checks that it is there). Triage the alert
  again by that day, then set a new date or remove the override. Nothing expires
  by itself.
- Do not hide failures with `continue-on-error`; only the artifact upload
  uses it.
- After changing the rules, run the workflow manually and check the summary.

## Triaged findings

| Rule | URL | Verdict | Evidence |
|---|---|---|---|
| 40018 SQL Injection (High, Medium confidence) | `POST /qa/test-runner/execute` | False positive, `OUTOFSCOPE` for this rule and URL only (2026-12-14, run 49340101290) | The handler builds no SQL from the body: `layer` is compared with a fixed list, `policy_name` is a dict lookup with a fallback, `tag` and `files` are unused, and the only write is an ORM `INSERT` of server-side values with bound parameters. ZAP's boolean, error, UNION and ORDER BY payloads replayed on every field against Postgres 16 with `log_statement=all`: no payload text in any SQL statement, and the responses differ only in `duration_ms` (wall-clock jitter) and the time-based `quality_gate.run_id`, which ZAP's true/false response comparison read as a signal. |

Rule 40018 still runs on every other URL. Review this override by 2027-06-14,
or earlier when the handler of that route changes.

## Maintenance

- **Bump ZAP:** update `docker_name` to the new digest of
  `ghcr.io/zaproxy/zaproxy:stable` and the version in its comment.
  Dependabot does not update this digest.
- **Bump the action:** pin the new release tag's commit SHA with a `# vX.Y.Z`
  comment (`qa-engine/action_pins.py` checks this).
- At run time ZAP updates its add-ons from zaproxy.org (the default for
  `zap-api-scan.py`), so rule sets can change between runs even with the
  image pinned.

## Limits

- One user role (passenger). Role-by-route access control is covered by the
  authorization tests, not by ZAP.
- The local API runs with development settings, so production-only
  middleware (the public demo's read-only mode, Vercel headers) is not tested.
  A baseline (passive) scan of a Preview deployment is a separate follow-up.
- A clean ZAP run means "no issue found by these rules", not "secure".
