# Incident Response and Rollback Runbook

What to do when production is broken: how bad it is, what to check in the
first 15 minutes, when and how to roll back, what to tell people, and how to
review it afterwards.

Production is one Vercel project (React SPA + FastAPI function `api/index.py`)
on Neon PostgreSQL. See [DEPLOYMENT.md](DEPLOYMENT.md) for the topology.

| Item | Value |
|---|---|
| Production URL | `https://qa-intelligence-hub-flax.vercel.app` (repository variable `SMOKE_PRODUCTION_URL` can override it in the smoke workflow) |
| Vercel plan | Hobby (see DEPLOYMENT.md). Instant Rollback can only go back to the **immediately previous** production deployment. |
| Alert record | One open GitHub issue per source, label `qa-alert` ([ALERTING.md](ALERTING.md)) |
| Health probes | `/health` (liveness), `/health/ready` (database) ([SLO.md](SLO.md)) |

No secrets belong in this runbook, in incident issues or in Slack messages.
Never paste `DATABASE_URL`, API keys, the Slack webhook URL or a Vercel token.

---

## 1. Who decides

This is a single-maintainer portfolio project. Roles collapse onto one person,
but the decisions stay separate.

| Decision | Who | Source |
|---|---|---|
| Declare an incident and its severity | Repository owner (incident lead) | This runbook |
| Vercel Instant Rollback or promote | Repository owner | AGENTS.md section 41; ROADMAP.md "Human authorization" (rollback where automation is unsafe, production actions) |
| `alembic downgrade` or any database restore on production | Repository owner, explicitly, after reading section 6 | DEPLOYMENT.md migration policy (destructive migrations need human approval) |
| Fix-forward PR merge | Repository owner (risky changes need a recorded human approval, docs/GOVERNANCE.md "Definition of done") | AGENTS.md section 41 |
| Diagnosis, evidence gathering, drafting fixes and comms | Anyone, including AI agent sessions | - |

AI agent sessions may read logs, run read-only checks and open PRs. They must
not roll back, promote, run migrations or downgrades against production, or
change Vercel settings. They report and stop for the owner.

---

## 2. Severity levels

| Level | Meaning | Examples in this system | Response |
|---|---|---|---|
| **SEV1** | Production down, or data/secret exposure | `/health` or `/` fails; `/health/ready` returns 503 for more than a few minutes; a route in `_SENSITIVE_GET_PATTERNS` (`backend/app/core/production_safety.py`) returns data instead of 404; `public_demo_read_only` is not `true`; a secret appears in a log, issue or response | Start now. Roll back if the last deploy is the likely cause (section 5). Rotate any exposed secret. |
| **SEV2** | Core feature broken, site up | `post-deploy-smoke` failing on a check such as `db-backed-airports`, `unknown-path-404` (an unknown path answers 200 instead of 404), `openapi-contract` or SPA bundles; `deployed-revision` failure (production serves the wrong commit) | Start within the hour. Roll back or fix forward (section 5). |
| **SEV3** | Degraded or partial | A smoke `max_latency_ms` budget exceeded; AI provider down (check `/qa/ai/providers/status`); revision drift warning from a scheduled run | Fix in normal working time. No rollback. |
| **SEV4** | No production impact | `nightly-performance` alert (runs against a CI instance, not production); flaky check | Track in the `qa-alert` issue. |

The in-app incident model (`ProductionIncidentModel`) uses `CRITICAL` and
`HIGH`; treat `CRITICAL` as SEV1 and `HIGH` as SEV2. Its endpoints
(`/qa/production/incidents`, `/qa/production/observations`) are blocked in
production by `ProductionSafetyMiddleware`, so the GitHub `qa-alert` issue (or
a manual issue) is the production incident record.

---

## 3. How you find out (alert sources)

| Source | Where | What it covers |
|---|---|---|
| `post-deploy-smoke` | `.github/workflows/post-deploy-smoke.yml` after each successful Production deployment and every 6 hours (`23 */6 * * *` UTC); checks in `.qa/deploy-smoke.json` | Deployed production: `/health`, SPA shell and bundles, 404 for an unknown path, `/airports` (database), `/openapi.json`, served revision |
| `nightly-performance` | `.github/workflows/nightly-performance.yml` | Latency against a CI instance, not production |
| `qa-alert` issue | GitHub issues, label `qa-alert`, one per source | Opened by `qa-engine/qa_alert.py` on failure, commented on repeat failures, closed with "Recovered in ..." on the next success |
| Slack | Optional; only if the repository secret `SLACK_WEBHOOK_URL` is set | Same events as the issue, best effort (a Slack error never fails the alert job) |
| People | GitHub issue, bug report template | Anything the checks do not cover |

Manual runs against a custom URL and pull-request runs never alert (see the
`alert` job's `if`).

---

## 4. First 15 minutes checklist

Read-only steps first. Nothing here changes production.

- [ ] **0-2 min: Acknowledge.** Comment on the `qa-alert` issue (or open an
      issue) with "Investigating", your name and the UTC time. Set a SEV level
      (section 2). This is the incident timeline from now on.
- [ ] **2-5 min: Confirm it is real.** Run the read-only checks:

  ```bash
  BASE_URL="https://qa-intelligence-hub-flax.vercel.app"
  curl -sS -o /dev/null -w '%{http_code}\n' --max-time 10 "$BASE_URL/"
  curl -sS --max-time 10 "$BASE_URL/health" | jq .
  curl -sS --max-time 10 "$BASE_URL/health/ready" | jq .   # 503 = database not reachable
  curl -sS --max-time 10 "$BASE_URL/qa/release/serving-revision" | jq .
  ```

  Allow for a cold start: retry once before calling it down.
- [ ] **5-7 min: What is serving?** Note `serving_sha` from
      `/qa/release/serving-revision` and `revision` from `/health`. Compare with
      the latest commit on `main` and the current production deployment in the
      Vercel dashboard (project overview, Production Deployment tile).
- [ ] **7-10 min: What changed?** Look for, in this order: a production
      deployment in the last few hours; a new Alembic migration in that
      deployment (`backend/migrations/versions/`) or a recent
      `migrate-production` workflow run; a changed Vercel environment
      variable; a Neon or Vercel status incident; an AI provider outage.
- [ ] **10-12 min: Read the evidence.** Open the failing workflow run; the
      job summary has the verdict table and the `post-deploy-smoke-evidence`
      artifact has `deploy-smoke.json`. Check Vercel runtime logs for 5xx and
      errors (dashboard Logs tab, or `vercel logs --environment production`).
- [ ] **12-15 min: Decide.** Use the decision tree (section 5). Post the
      decision and the reason on the issue. If SEV1/SEV2, send the first status
      update (section 7).

---

## 5. Rollback decision tree

```text
Is production broken (SEV1 or SEV2)?
├─ No  -> Fix forward through a normal PR. Stop here.
└─ Yes
   Did it start right after a production deployment?
   ├─ No  -> Not a code rollback. Check Neon (/health/ready 503), Vercel or
   │         provider status, env var changes. Fix the cause; rollback won't help.
   └─ Yes
      Is the previous production deployment known good (smoke passed for it)?
      ├─ No  -> Fix forward. On Hobby you cannot roll back further than one deployment.
      └─ Yes
         Did the bad deployment add an Alembic migration?
         ├─ No  -> ROLL BACK (5.1). Then verify (5.3).
         └─ Yes
            Does the previous code still work with the new schema?
            (Additive migrations - new tables, new nullable columns - usually yes.)
            ├─ Yes -> ROLL BACK the code only (5.1). Leave the schema. Verify (5.3).
            └─ No / not sure -> Do NOT downgrade first. Prefer fix forward.
                     Downgrade only with the owner's explicit decision (section 6).
```

Rules of thumb:

- A rollback restores code, not data. Vercel Instant Rollback never touches
  Neon. Rows written by the bad version stay.
- Roll back first, investigate second, when the previous deployment is known
  good and no schema change is involved. It takes seconds and is reversible.
- Never "roll back" by reverting a migration on production as the first move.

### 5.1 Vercel Instant Rollback

Source: Vercel docs, "Performing an Instant Rollback on a Deployment"
(`vercel.com/docs/instant-rollback`) and `vercel rollback`
(`vercel.com/docs/cli/rollback`).

Dashboard: project overview -> Production Deployment tile -> **Instant
Rollback** -> select the previous deployment -> check the listed domains ->
**Confirm Rollback**. The Deployments list's ⋮ menu has the same option.

CLI (linked project, owner's own login; never paste a token into a shared
place):

```bash
vercel rollback              # back to the previous production deployment
vercel rollback status
```

What to know:

- **Hobby plan: only the immediately previous production deployment** is a
  rollback target. Pro/Enterprise can pick any eligible deployment.
- No rebuild: Vercel points the domain back at the old build within seconds.
  The old build keeps **its own** environment variables; changing env vars in
  project settings does not affect a rolled-back deployment.
- No database change. The old code runs against the current schema and data.
- **A merged fix is not live by itself.** Pushes to `main` build, but in this
  project they go live only when a deployment is promoted (5.2 or the nightly
  promotion). Say so in the incident issue so nobody thinks a merged fix is
  live. The Vercel docs (`vercel.com/docs/instant-rollback`, read on
  25 December 2026) say the same for any project after a rollback: Vercel turns
  off auto-assignment of production domains, so new pushes do not replace the
  rolled-back deployment.
- Only one rollback or promotion runs per project at a time.
- No migration runs on a rollback (builds never migrate; only the
  `migrate-production` workflow does), so no migration is applied or reverted.

### 5.2 Undo the rollback (promote a fixed deployment)

When the fix is merged and its production build is READY:

- Dashboard: Production Deployment tile -> **Manage** -> select the fixed
  deployment -> **Confirm**.
- CLI: `vercel promote <deployment-id-or-url>`, then `vercel promote status`.
- If the fixed commit adds a migration, first run `migrate-production` for its
  SHA and wait for success ([DEPLOYMENT.md](DEPLOYMENT.md) section 7, step 3).

**Then check one setting.** The Vercel docs (`vercel.com/docs/instant-rollback`,
"Undo a rollback") say that this promotion turns auto-assignment of production
domains on again, and that new pushes then go live automatically. This project
expects the opposite: a merge to `main` waits for a promotion
([DEPLOYMENT.md](DEPLOYMENT.md) section 7). So after 5.2 the owner opens the
project's Settings -> Environments -> Production -> Branch Tracking and makes
sure that **Auto-assign Custom Production Domains** is off
(`vercel.com/docs/deployments/promoting-a-deployment`). The repository does not
store this setting, and what a promotion does to it here has not been tested.

### 5.3 Verify after rollback or promote

- [ ] `/health` 200, `/health/ready` 200 with `checks.database.status == "up"`.
- [ ] `serving_sha` from `/qa/release/serving-revision` (and `revision` from
      `/health`) equals the commit of the deployment you rolled back to or
      promoted. It can read `unknown` for a couple of minutes right after a
      switch (SLO.md); re-check before concluding.
- [ ] Run **Post-Deploy Smoke** manually from `main` with `url` empty and
      profile `production` (Actions -> Post-Deploy Smoke -> Run workflow). Do
      not rely on Vercel sending a `deployment_status` event for a rollback.
      A green run from `main` closes the `qa-alert` issue with "Recovered in ...".
- [ ] While rolled back, scheduled runs report **revision drift** (production
      behind `main`) as a warning, not a failure. Expected until 5.2.
- [ ] Record deployment IDs (from and to), SHAs and UTC times on the issue.

---

## 6. Database: `alembic downgrade` caveats

Builds do not migrate. Production is upgraded only by the
`migrate-production` workflow (`backend/vercel_migrate.py --apply`, an
`alembic upgrade head` with guards), which the nightly 8 PM deploy runs before
it promotes ([DEPLOYMENT.md](DEPLOYMENT.md) section 7). Nothing runs a
downgrade automatically.

Before anyone runs `alembic downgrade` against production:

1. **Every downgrade in this repo that reverses a schema change deletes data.**
   Downgrades drop the tables or columns the upgrade added, with their rows
   (for example `e1f2a3b4c5d6` drops `production_incidents`,
   `production_observations` and `requirement_traces`; `d4e5f6a7b8c9` drops all
   multi-domain tables; `c2b674d52e19` drops `bookings.owner_user_id`).
2. **Some migrations are not fully reversible.** Their downgrade keeps the data
   the upgrade inserted, so `downgrade` + `upgrade` is not a clean round trip
   for data:
   - `f2a3b4c5d6e7_extend_flight_schedule_coverage`: downgrade drops only the
     index; inserted flight schedule rows stay.
   - `f3b4c5d6e7f8_repair_calendar_year_boundaries`: downgrade is a no-op; the
     repaired rows stay.
   Re-check `backend/migrations/versions/` at incident time: this list is as
   of this runbook's commit.
3. CI proves schema round trips (`tests/database/test_migration_roundtrip.py`,
   empty throwaway PostgreSQL). It does **not** prove that production data
   survives a downgrade.
4. Old code usually runs fine on a newer, additive schema. So the normal path
   is: roll back code (5.1), leave the schema, fix forward.

If a downgrade is truly needed (the owner decides):

- [ ] Take a Neon backup or branch of the production database first, and
      confirm you can restore it (check Neon's docs and your plan's history
      window).
- [ ] Find the target revision: `cd backend && alembic history` and
      `alembic current` (with production `DATABASE_URL` set only in your own
      shell, never echoed or committed).
- [ ] Downgrade one step at a time: `alembic downgrade -1`. Never `base`.
- [ ] Make sure the code that is serving matches the schema (roll back code
      first, or deploy a build that does not need the dropped objects).
- [ ] Unset `DATABASE_URL` afterwards and record the exact commands, revisions
      and row counts affected on the incident issue.

---

## 7. Communication templates

Post on the incident issue. Copy to Slack only if the team uses it. Keep each
update short, factual and free of secrets, personal data and raw logs.

**Initial (within 15 minutes for SEV1/SEV2):**

```text
[SEV<1|2>] <one-line impact, e.g. "Production API returns 503 on database-backed pages">
Status: Investigating
Started: <UTC time>   Detected by: <post-deploy-smoke | user report | ...>
Impact: <who/what is affected; what still works>
Serving: <serving_sha short> (deployment <id>)
Next update: <UTC time, e.g. +30 min>
Lead: <name>
```

**Update:**

```text
[SEV<n>] Update <UTC time>
Status: <Investigating | Mitigating | Monitoring>
What we know: <cause or best hypothesis, marked as such>
What we did: <e.g. "Rolled back production to <sha> (deployment <id>) at <UTC>">
Note: a merged fix is not live until its deployment is promoted.
Next update: <UTC time>
```

**Resolved:**

```text
[SEV<n>] Resolved <UTC time>
Duration: <start> to <end> (<minutes>)
Fix: <rollback to <sha> | fix PR #<n> promoted as <sha>>
Verification: post-deploy-smoke run <link> green; serving_sha = <sha>
Follow-up: post-incident review in <issue/doc link> by <date>
```

---

## 8. Post-incident review template

Required for SEV1 and SEV2, within 5 working days. Blameless: describe
systems and decisions, not people. Save it as an issue comment or under
`docs/releases/`.

```markdown
# Post-incident review: <title>

- Severity: SEV<n>
- Date / duration (UTC): <start> - <end> (<minutes>)
- Lead: <name>
- Incident issue: #<n>

## Summary
<2-3 sentences: what broke, who was affected, how it was fixed.>

## Impact
- User-visible effect:
- Endpoints / checks affected:
- Data affected (rows written, lost or wrong): <none | details>
- SLO effect: <readiness/API availability budget used, see SLO.md>

## Timeline (UTC)
| Time | Event |
|---|---|
| | Deploy <sha> to production |
| | Alert: <source> |
| | Acknowledged |
| | Mitigation: <rollback / fix> |
| | Verified recovered (smoke run <link>) |

## Root cause
<The technical cause. Separate verified facts from hypotheses.>

## Detection
- How was it detected? How long after it started?
- Which check should have caught it earlier (PR CI, smoke, nightly)?

## Response
- What went well:
- What was slow or confusing in this runbook:
- Was rollback possible? Why or why not (Hobby one-step limit, migration)?

## Action items
| Action | Type (prevent / detect / mitigate) | Owner | Due | Issue |
|---|---|---|---|---|
| Add a regression test that fails on this defect | prevent | | | |
| Add or tighten a smoke check in `.qa/deploy-smoke.json` | detect | | | |
| Update this runbook | mitigate | | | |
```

---

## 9. Related

- [DEPLOYMENT.md](DEPLOYMENT.md): topology, read-only smoke commands, migration policy
- [POST_DEPLOY_SMOKE.md](POST_DEPLOY_SMOKE.md): smoke workflow and checks
- [ALERTING.md](ALERTING.md): `qa-alert` issues and Slack
- [SLO.md](SLO.md): health probes, revision reporting, error budget policy
