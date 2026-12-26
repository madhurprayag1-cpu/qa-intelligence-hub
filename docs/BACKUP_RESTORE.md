# Backup and Restore Runbook (Neon Postgres, production)

Status: **runbook drafted. No dated record of a restore drill is stored in this
repository.** The
[v0.1.0 release note](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/releases/tag/v0.1.0),
as first published, mentioned a timed restore drill, without a date, duration or
output. Do not quote a drill result until the record in section 11 is filled in.

The section 6 SQL was checked on a disposable local PostgreSQL 16 after
`alembic upgrade head`. The RPO/RTO numbers below are **proposals**. Neon plan
limits are quoted from Neon's public docs on 2026-12-14 and **must be confirmed by
the owner** against the plan the production project is actually on. This repository
holds no output from running these steps against the live database.

Roadmap item: P2-16 (backup, restore and retention). Retention jobs and the
`quality_gate_runs (policy_name, created_at DESC)` index are separate follow-ups
and are not covered here.

---

## 1. Scope and roles

| In scope | Out of scope |
|---|---|
| The Neon Postgres project used by the Vercel production deployment (`DATABASE_URL` in Vercel's Production environment) | The Render Postgres defined in `render.yaml` (`qa-intelligence-db`, Render free plan); it is not the active production topology (see [DEPLOYMENT.md](DEPLOYMENT.md) section 1) |
| Schema (Alembic) and data in that database | Local SQLite / Docker Compose databases |
| | The Preview database (it has its own `DATABASE_URL`) |

| Role | Who | Does |
|---|---|---|
| **Owner** | Repository/Neon/Vercel account owner | **Every step in the Neon Console, Neon CLI/API, or Vercel settings**: creating/deleting branches, running restores, changing the history window, taking snapshots, running `pg_dump`, swapping `DATABASE_URL`, redeploying. Approves any restore of production. Holds all connection strings. |
| **Reviewer** | Any contributor (human or AI agent) | Reads the evidence the owner records (query output with no credentials), checks it against section 6, updates this runbook. **Never** receives, stores or pastes a connection string, and never connects to production or a production branch. |

Connection strings in this page are placeholders such as
`<drill-branch-direct-connection-string>`. Never commit, paste into a PR, issue,
chat or log, or store in shell history a real one. Prefer exporting it into an
environment variable in the current shell only (`read -s` or the PowerShell
equivalent) and unsetting it afterwards.

---

## 2. How the application uses the database (from the repo)

- **One variable.** The backend reads `DATABASE_URL` through
  `backend/app/core/config.py` (`settings.database_url`). `postgres://` and
  `postgresql://` are rewritten to `postgresql+psycopg://`. If it is unset the
  app falls back to SQLite, so a missing value does not fail loudly.
- **Alembic uses the same variable.** `backend/migrations/env.py` sets
  `sqlalchemy.url` from `settings.database_url`. Any `alembic` command you run
  goes to whatever `DATABASE_URL` is set in that shell. **Check it before
  every command.**
- **Production migrations run only in the nightly deploy.** Vercel builds do
  not migrate. The 8 PM deploy runs the `migrate-production` workflow
  (`backend/vercel_migrate.py --apply`, an `alembic upgrade head` with guards)
  before it promotes; see [DEPLOYMENT.md](DEPLOYMENT.md) section 7. A merge to
  `main` never migrates production.
- **Current Alembic head** (at the time of writing): `f3b4c5d6e7f8`
  (`repair_calendar_year_boundaries`). Always re-check with
  `alembic heads` in `backend/`; open PRs may add revisions.
- **Data migrations exist.** `f2a3b4c5d6e7` (extend flight schedule coverage)
  and `f3b4c5d6e7f8` (repair calendar year boundaries) change rows, not only
  schema. A restore to a point before them, followed by the next
  `migrate-production` run, re-applies them.
- **Seeding is not restore.** `python -m app.db.init_db` (also run on every
  boot by `backend/render_start.sh` and `backend/entrypoint.sh`) upserts
  airlines, airports and flights and **resets `flights.available_seats`**
  (roadmap P2-17). Do **not** run it against a restored branch or production
  as part of a restore.
- **Public production is write-blocked.**
  `backend/app/core/production_safety.py` returns 403 for every
  POST/PUT/PATCH/DELETE in production except a short allowlist of
  computation-only POSTs. So, in the current design, production rows change
  mainly through migrations, seeding, or direct database access, not through
  user traffic. Confirm this with the row counts in section 6 before relying
  on it.
- **Users are not in the database.** Demo users are synthetic and defined in
  code (`backend/app/core/auth.py`), so there is no user table to back up.

---

## 3. What is backed up, and what matters

Neon's history and snapshots cover the **whole branch** (all databases, all
tables, the `alembic_version` table). The table below says which data is worth
protecting, based on how the code writes it. The "reproducible" column is a
code reading, **to be confirmed by the owner** with the section 6 counts.

| Tables | Written by | Reproducible without a backup? | Notes |
|---|---|---|---|
| `alembic_version` | Alembic | Yes (migrations) | Must equal the expected head after restore. |
| `airlines`, `airports`, `flights` | Migrations (a fresh `alembic upgrade head` creates 5 airlines, 12 airports and about 42,000 flights) + seed scripts (`backend/app/db/seed*.py`) | Mostly: migrations recreate the rows, but seat availability changed since then is lost | Synthetic reference data. |
| `bookings`, `payments` | Booking/payment API (blocked in public production) | No (rows are not regenerated) | Synthetic demo transactions; `bookings.owner_user_id` links to code-defined demo users. |
| `healthcare_patients`, `healthcare_observations`, `healthcare_appointments` | Healthcare API (blocked in public production) | No | Synthetic, but patient name, birth date and email are stored in plain text: **treat any dump as sensitive.** |
| `fintech_accounts`, `fintech_transactions` | Fintech API / `seed_fintech_e2e.py` | Partly | Synthetic; IBAN-shaped values. Treat dumps as sensitive. |
| `ecommerce_products`, `ecommerce_orders`, `ecommerce_returns` | E-commerce API | Products partly; orders/returns no | Synthetic. |
| `telecom_subscribers`, `telecom_cdrs` | Telecom API | No | Synthetic; MSISDN-shaped values. |
| `quality_gate_runs` | `/quality-gate/evaluate`, `/qa` gate routes | **No** | Release-evidence history. Highest value: it cannot be regenerated. |
| `requirement_traces`, `production_observations`, `production_incidents` | `/qa` lifecycle routes | **No** | Audit/evidence history. High value. |
| `rag_document_chunks` | `RAGChunkModel` (no code writes it today) | Yes, by re-ingesting the source documents | Embeddings; can be rebuilt. |

**Priority for a restore decision:** history/evidence tables first
(`quality_gate_runs`, `requirement_traces`, `production_observations`,
`production_incidents`), then domain demo data, then reference and RAG data
(rebuildable).

---

## 4. Backup mechanisms (Neon features)

All facts in this section are from Neon's docs (see section 10). Plan limits
**must be confirmed by the owner** in the Neon Console; the repo's
[DEPLOYMENT.md](DEPLOYMENT.md) describes the project as set up on the Neon Free
plan.

| Mechanism | What it gives | Plan limits per Neon docs (to confirm) |
|---|---|---|
| **History window** (instant restore / point-in-time restore, Time Travel, branch from past data) | Restore or branch from any point, to the millisecond or an LSN, inside the window. Built in, nothing to schedule. | Free: 6 hours, capped at 1 GB of history. Launch: default 1 day, max 7 days. Scale: default 1 day, max 30 days. Set in **Settings > Postgres > History window**. Setting it to zero disables instant restore. |
| **Snapshots** | A saved copy of a root branch. Manual snapshots do not expire unless you set an expiry. Scheduled snapshots (daily/weekly/monthly) keep up to 35 days. Restoring always creates a new root branch. | Free: 1 manual snapshot, no backup schedules listed. Paid plans: 100 manual snapshots plus schedules. Root branches only. |
| **`pg_dump` (logical backup)** | An off-platform copy that survives deleting the Neon project and outlives the history window. | No plan limit. Use a **direct (unpooled)** connection string; Neon warns against `pg_dump` over a pooled one. Client version should match the server's Postgres version. |

What this means for this project (to confirm):

- On the Free plan, **instant restore reaches back 6 hours at most.** Anything
  noticed later can only be recovered from a snapshot or a dump.
- One manual snapshot on Free means the owner should **retake** it (delete the
  old one, create a new one) after each production migration or on a fixed
  schedule.
- A periodic owner-run `pg_dump`, kept in private encrypted storage, is the
  only copy independent of Neon.

---

## 5. Targets (proposals, to be agreed by the owner)

| Target | Proposed value | Why / what it depends on |
|---|---|---|
| **RPO** for history/evidence tables | **24 hours** | Free plan history is 6 hours, so this needs a daily snapshot or dump. On a paid plan a 7-day history window plus a daily scheduled snapshot meets it without manual work. |
| **RPO** for reference and RAG data | Not needed beyond migrations | Rebuildable from migrations, seeds and source documents. |
| **RTO** (production serving restored data) | **1 hour** from the owner's decision | Instant restore is documented as usually taking seconds; the time goes on choosing the target point and verifying. |
| **Drill cadence** | Once now, then **quarterly** and after any change to the Neon plan or history window | Proves the steps still match Neon's Console. |
| **Dump cadence** | **Weekly** on Free (plus before every production migration) | Off-platform copy; keep the last 4. |

---

## 6. Verification queries

Run these **read-only** queries with `psql` (or the Neon SQL Editor) against the
branch being checked. Record the output (no credentials) as evidence. Compare
a restored or drill branch with production at, or close to, the same point in
time.

```sql
-- 6.1 Schema version: must equal `alembic heads` for the restore target.
SELECT version_num FROM alembic_version;

-- 6.2 All expected tables exist (expect 21 rows: 20 app tables + alembic_version).
SELECT table_name
FROM information_schema.tables
WHERE table_schema = 'public' AND table_type = 'BASE TABLE'
ORDER BY table_name;

-- 6.3 Row counts per table (exact).
SELECT 'airlines' AS t, count(*) FROM airlines
UNION ALL SELECT 'airports', count(*) FROM airports
UNION ALL SELECT 'flights', count(*) FROM flights
UNION ALL SELECT 'bookings', count(*) FROM bookings
UNION ALL SELECT 'payments', count(*) FROM payments
UNION ALL SELECT 'healthcare_patients', count(*) FROM healthcare_patients
UNION ALL SELECT 'healthcare_observations', count(*) FROM healthcare_observations
UNION ALL SELECT 'healthcare_appointments', count(*) FROM healthcare_appointments
UNION ALL SELECT 'fintech_accounts', count(*) FROM fintech_accounts
UNION ALL SELECT 'fintech_transactions', count(*) FROM fintech_transactions
UNION ALL SELECT 'ecommerce_products', count(*) FROM ecommerce_products
UNION ALL SELECT 'ecommerce_orders', count(*) FROM ecommerce_orders
UNION ALL SELECT 'ecommerce_returns', count(*) FROM ecommerce_returns
UNION ALL SELECT 'telecom_subscribers', count(*) FROM telecom_subscribers
UNION ALL SELECT 'telecom_cdrs', count(*) FROM telecom_cdrs
UNION ALL SELECT 'quality_gate_runs', count(*) FROM quality_gate_runs
UNION ALL SELECT 'requirement_traces', count(*) FROM requirement_traces
UNION ALL SELECT 'production_observations', count(*) FROM production_observations
UNION ALL SELECT 'production_incidents', count(*) FROM production_incidents
UNION ALL SELECT 'rag_document_chunks', count(*) FROM rag_document_chunks
ORDER BY 1;

-- 6.4 Newest history rows: must not be later than the restore target time.
SELECT 'quality_gate_runs' AS t, max(created_at) FROM quality_gate_runs
UNION ALL SELECT 'requirement_traces', max(updated_at) FROM requirement_traces
UNION ALL SELECT 'production_observations', max(created_at) FROM production_observations
UNION ALL SELECT 'production_incidents', max(created_at) FROM production_incidents
UNION ALL SELECT 'rag_document_chunks', max(created_at) FROM rag_document_chunks;

-- 6.5 Referential integrity: every count must be 0.
SELECT 'bookings->flights' AS chk, count(*) FROM bookings b
  LEFT JOIN flights f ON f.id = b.flight_id WHERE f.id IS NULL
UNION ALL SELECT 'payments->bookings', count(*) FROM payments p
  LEFT JOIN bookings b ON b.id = p.booking_id WHERE b.id IS NULL
UNION ALL SELECT 'flights->airlines', count(*) FROM flights f
  LEFT JOIN airlines a ON a.id = f.airline_id WHERE a.id IS NULL
UNION ALL SELECT 'flights->airports(origin)', count(*) FROM flights f
  LEFT JOIN airports a ON a.id = f.origin_id WHERE a.id IS NULL
UNION ALL SELECT 'flights->airports(destination)', count(*) FROM flights f
  LEFT JOIN airports a ON a.id = f.destination_id WHERE a.id IS NULL
UNION ALL SELECT 'observations->patients', count(*) FROM healthcare_observations o
  LEFT JOIN healthcare_patients p ON p.id = o.patient_id WHERE p.id IS NULL
UNION ALL SELECT 'appointments->patients', count(*) FROM healthcare_appointments a
  LEFT JOIN healthcare_patients p ON p.id = a.patient_id WHERE p.id IS NULL
UNION ALL SELECT 'returns->orders', count(*) FROM ecommerce_returns r
  LEFT JOIN ecommerce_orders o ON o.order_id = r.order_id WHERE o.order_id IS NULL
UNION ALL SELECT 'cdrs->subscribers', count(*) FROM telecom_cdrs c
  LEFT JOIN telecom_subscribers s ON s.msisdn = c.msisdn WHERE s.msisdn IS NULL;

-- 6.6 Sequences are ahead of the data (no duplicate-key errors on next insert).
--     For each row, seq_last_value must be >= max_id.
SELECT 'quality_gate_runs' AS t,
       (SELECT max(id) FROM quality_gate_runs) AS max_id,
       (SELECT last_value FROM pg_sequences
         WHERE schemaname || '.' || sequencename =
               pg_get_serial_sequence('quality_gate_runs', 'id')) AS seq_last_value;
-- Repeat for the other integer-id tables (bookings, payments, flights,
-- requirement_traces, production_observations, production_incidents,
-- rag_document_chunks). Domain tables with string keys have no sequence.

-- 6.7 Flight data sanity (data migrations f2a3b4c5d6e7 / f3b4c5d6e7f8 applied).
SELECT min(departure_time), max(departure_time), count(*) FROM flights;
```

`seq_last_value` is NULL when the sequence has never been used (empty
table); that is fine when `max_id` is also NULL. Column names in
6.5 to 6.7 follow `backend/app/models/`; adjust if those models change.

Application-level check (owner, local machine only, never against production
for writes): with `DATABASE_URL` set to the **drill branch** in one shell, run
`alembic current` from `backend/` (read-only), then start the API locally and
call `GET /health/ready`. Do **not** run `alembic upgrade`, `init_db` or any
seed script against the drill branch unless that is what you are testing.

After any real restore, run the read-only production smoke checks in
[DEPLOYMENT.md](DEPLOYMENT.md) section 5.

---

## 7. Restore drill: restore to a new branch (non-destructive)

Goal: prove that a past point of production can be recovered and verified,
**without touching the production branch.** A Neon branch is a copy-on-write
clone; Neon documents that creating one "does not increase load on the parent
branch or affect it in any way."

| # | Step | Who |
|---|---|---|
| 1 | Pick a target time **inside the history window** (Free: within the last 6 hours), for example 1 hour ago. Write it down in UTC. | Owner |
| 2 | Run section 6 queries on **production** and save the output (baseline). Optional: use **Time Travel Assist** to run the same queries read-only at the target time. | Owner |
| 3 | Neon Console: select the project, **Branches > New branch**. **Parent branch**: the production branch. Name: `drill-restore-YYYYMMDD`. Under what to include, select **Past data** and enter the target date and time. Keep **Automatically delete branch after** checked (1 day). Click **Create**. | Owner |
| 4 | **Connect**: select the drill branch, the database and role, turn **off** Connection pooling, copy the direct connection string into an environment variable in your shell only. | Owner |
| 5 | Run section 6 queries against the drill branch. Save output. Expected: same `alembic_version` as production at the target time; counts equal to, or explainably lower than, the baseline; 6.4 maxima not after the target time; 6.5 all zero; 6.6 passes. | Owner |
| 6 | Optional app check from section 6 (local API against the drill branch, `GET /health/ready`). | Owner |
| 7 | Record evidence (date, plan, history window, target time, query output, time taken from step 3 to step 5) without any connection string or hostname. | Owner records in section 11; Reviewer checks |
| 8 | Delete the drill branch (**Branches** > select it > **⋮ > Delete**) or let auto-delete remove it. Unset the environment variable. | Owner |

Measured time from step 3 to the end of step 5 is the drill's evidence for
the RTO proposal in section 5.

Optional second drill (snapshot path, if a snapshot exists): on the
**Backup & Restore** page use a **multi-step restore** of the snapshot. It
creates a new branch and leaves the current branch unchanged until you
finalize; **do not finalize** in a drill. Verify with section 6, then delete
the new branch. Note that restoring a snapshot creates a new **root** branch,
which counts toward the root-branch limit (Free: 3).

---

## 8. Real restore of production (destructive; owner decision only)

Use only after the owner decides production data must be rolled back (for
example a bad data migration or accidental bulk delete). All steps are
**Owner** steps; a Reviewer may check the evidence.

1. **Stop new changes.** Pause the nightly 8 PM deploy (its
   `migrate-production` step runs `alembic upgrade head`) and do not run
   `migrate-production` by hand. Public traffic cannot write (section 2), so
   no app freeze is normally needed.
2. **Find the target point.** Use Time Travel Assist or a drill branch
   (section 7, steps 3 to 5) to confirm the last good time. Prefer the drill
   branch: it lets you check everything before overwriting production.
3. **Take a safety copy of the current state.** Neon creates one
   automatically (below), but if time allows also take a manual snapshot
   and/or a `pg_dump` (section 9).
4. **Check branch topology first.** If production has child branches (for
   example a Preview database branched from production), Neon moves them under
   the backup branch on a self-restore. Confirm where Preview's `DATABASE_URL`
   points before restoring.
5. **Restore.** Neon Console: select the production branch, **Backup &
   Restore > Restore from history**, tab **From history**, choose the timestamp
   (or LSN), **Next**, review, **Restore**. Per Neon docs: the branch's data is
   **overwritten**, all databases on the branch are affected, the branch keeps
   its ID, name, compute and connection string, existing connections are
   briefly interrupted, and the pre-restore state is kept in a backup branch
   named `{branch_name}_old_{head_timestamp}`.
6. **Verify.** Run section 6 queries on production; compare with the drill
   output. Run the read-only smoke checks in [DEPLOYMENT.md](DEPLOYMENT.md)
   section 5, including `GET /health/ready`.
7. **Schema alignment.** If the restore went back past a migration,
   `alembic_version` will be older than `alembic heads`. Only the owner decides
   whether to let the next `migrate-production` run re-apply migrations; check
   first that each migration being re-applied is safe to re-run on this data
   (two of them change rows, see section 2).
8. **Connection strings.** For a history restore, the connection string does
   not change, so Vercel's `DATABASE_URL` needs no change. For a **one-step
   snapshot restore** of a **protected** branch, Neon docs say every Postgres
   role gets a new password: update `DATABASE_URL` in Vercel (Production) and
   redeploy.
9. **Clean up.** Keep the `_old_` backup branch until the evidence is
   reviewed (it counts toward branch limits and storage), then delete it.
   Resume deploys. Write an incident record.

Alternative from a dump: `pg_restore` into a **new** Neon project or branch
(not over production), verify with section 6, then point Vercel's
`DATABASE_URL` at it and redeploy. Slower; use only when history and
snapshots cannot reach the needed point.

---

## 9. Taking backups (owner)

**Snapshot (Console).** Neon Console > production branch > **Backup &
Restore** > create a manual snapshot. Name it with the date and Alembic head
(for example `pre-migration-YYYYMMDD-<revision>`). On Free there is one slot:
delete the previous snapshot first. On a paid plan, set a daily backup
schedule instead.

**Logical dump (local machine).** Per Neon's guide, with a **direct
(unpooled)** connection string held only in an environment variable:

```bash
pg_dump -Fc -v -d "$NEON_DIRECT_URL" -f qa_hub_YYYYMMDD.dump
unset NEON_DIRECT_URL
```

- Use a `pg_dump` client whose major version matches the server
  (`pg_dump -V`; server: `SELECT version();`).
- The dump contains synthetic but personal-looking data (patients' names,
  birth dates, emails; IBAN-shaped and MSISDN-shaped values). Store it
  encrypted, off the repository, and never upload it to CI artifacts, issues
  or chat. Keep the last 4; delete older ones.
- Test that a dump is usable at least once per quarter: `pg_restore` it into a
  disposable Neon branch or local Postgres and run section 6.

---

## 10. Open items for the owner

- [ ] Confirm the Neon plan, the history window setting, and the production
      branch name in the Console.
- [ ] Agree or change the RPO/RTO proposals in section 5.
- [ ] Fill in the section 11 record for a restore drill (section 7) and for a
      rollback.
- [ ] Take the first manual snapshot and/or `pg_dump`.
- [ ] Confirm whether the Preview database is a separate Neon project or a
      child branch of production (affects section 8 step 4).
- [ ] Confirm with section 6.3 counts which tables actually hold production
      rows (section 3 is a code reading).

## 11. Drill and rollback record

**EMPTY: to be filled in by the owner.** An empty row means that this repository holds no
record. It does not say whether the event took place. Add one row per event, and only
with evidence. Never paste a connection string or hostname.

| Event | Date (UTC) | Duration | Result | Evidence (link or output) |
|---|---|---|---|---|
| Restore drill (section 7) | _not recorded_ | _not recorded_ | _not recorded_ | _not recorded_ |
| Production rollback and re-promote ([INCIDENT_RUNBOOK.md](INCIDENT_RUNBOOK.md) section 5) | _not recorded_ | _not recorded_ | _not recorded_ | _not recorded_ |

---

## Sources (Neon docs, read 2026-12-14)

- Instant restore: <https://neon.com/docs/postgres/backup-restore/branch-restore>
- History window: <https://neon.com/docs/introduction/history-window>
- Backups overview: <https://neon.com/docs/manage/backups>
- Backup & restore (snapshots): <https://neon.com/docs/guides/backup-restore>
- Plans: <https://neon.com/docs/introduction/plans>
- Branching: <https://neon.com/docs/introduction/branching>
- Manage branches (create, connect, delete): <https://neon.com/docs/manage/branches>
- Backups with pg_dump: <https://neon.com/docs/manage/backup-pg-dump>

Neon's Console labels and plan limits can change. If a step here no longer
matches the Console, follow Neon's current docs and update this page.
