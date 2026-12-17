# Database owner steps (production Neon PostgreSQL)

Several migrations add constraints `NOT VALID`, so a deploy can't fail on old
rows. New writes are already checked; old rows are not, until the constraints
are validated. Two UNIQUE keys and the healthcare no-double-booking constraint
are skipped by their migration when old rows already break them. These steps
finish that work. Only the owner runs them, by hand, after the deploy that
migrated the database to head.

## Now automatic at the next production migration

Migration `a2b3c4d5e6f7` (run by `backend/vercel_migrate.py --apply` in the
next `migrate-production` run, which the nightly 8 PM deploy starts before it
promotes; see [DEPLOYMENT.md](DEPLOYMENT.md) section 7) does the two data
steps itself, on PostgreSQL only:

- **Validate (step 3)**: every constraint with `pg_constraint.convalidated =
  false` gets `VALIDATE CONSTRAINT` in its own SAVEPOINT. One that old rows
  break is rolled back and stays `NOT VALID` (new writes are still checked);
  the run goes on. The run log names it and its table (never row values)
  and ends with `validate constraints: N validated, M left unvalidated: <names>`.
  Only a lock or statement timeout fails the run, as for any blocked
  migration; nothing is applied, the nightly deploy does not promote, and the
  next run retries.
- **Mask stored phones**: the same masking as
  `python scripts/db/mask_stored_phones.py --apply` (patient phone and the
  phone keys of the order shipping address; telecom MSISDN and call
  destination stay in full). Idempotent; the log shows only `rows scanned` and
  `rows changed` per table, never a phone number. Masking cannot be undone.

Migration `b3c4d5e6f7a8` (same run, right after) also fills
`ecommerce_order_lines` for orders placed before that table existed, from
`ecommerce_orders.items`, with the rules of `scripts/db/backfill_order_lines.py`:

- **Order lines backfill**: only orders with no line rows yet (orders checkout
  already wrote are untouched; a re-run inserts nothing); `line_no` = position
  in the JSON list. An order whose JSON does not fit the line shape is skipped
  whole and keeps its JSON. `ecommerce_orders` is never changed. The run log
  shows `backfill order lines: N orders backfilled, M lines inserted, K orders
  skipped ...` (counts only). Its downgrade does nothing. Running the script by
  hand is now optional: its dry run re-checks and lists skipped orders by id.

Migration `e6f7a8b9c0d1` (gap-review S2) is applied by the same nightly
`migrate-production` step (the workflow added in PR 243), never by a merge or
a build. It creates the `users` table, inserts the four demo users and adds
`owner_user_id -> users.id` (`ON DELETE RESTRICT`, fully validated) on
`bookings`, `healthcare_patients`, `fintech_accounts`, `telecom_subscribers`
and `ecommerce_orders`:

- **Legacy owners backfill**: every distinct `owner_user_id` in those tables
  that has no user gets one `users` row with `source = 'legacy'` (email
  `legacy-user-<id>@users.invalid`, role empty). No owner row is changed or
  deleted. The run log shows counts only: `users: 4 demo users inserted; N
  legacy users backfilled for M orphan rows (bookings=..., ...)`.
- **Locks**: the five tables are held in `SHARE ROW EXCLUSIVE` mode until the
  transaction commits (reads go on, writes wait, bounded by the run's
  `lock_timeout`); at today's volume that is well under a second.
- **Nothing to do by hand.** To list the legacy owners afterwards:
  `SELECT id, created_at FROM users WHERE source = 'legacy' ORDER BY id;`.
  Deleting a user who still owns rows fails (RESTRICT) by design.

Migration `f7a8b9c0d1e2` (wave 21, app-level rate limits) runs with the same
nightly `migrate-production` step. It only adds one new, empty table,
`rate_limit_counters` (bucket, HMAC of the client IP, window start, count;
primary key on the first three) and an index on `window_start`. No existing
table or row is read, changed or locked. **Nothing to do by hand.** Until it
has run, the app limits per instance with its in-process fallback. Its
downgrade drops the table (only short-lived counters are lost).

So after that run you only need this page when the log lists a constraint
`left unvalidated`: run step 1 to see its violating rows, fix them (step 2),
then step 3 validates the rest. The skipped UNIQUE / exclusion constraints
(commented blocks in step 3) and steps 4 and 5 are still manual.

All files are generated or tested against a freshly migrated and seeded
database in `tests/database/test_owner_sql_pack.py`. Regenerate the two
constraint files with `python scripts/db/owner_sql.py` whenever a migration
adds a `NOT VALID` constraint (the test fails until you do).

Use a direct (non-pooled) connection string of the database owner role.
Steps 1 and 3 are safe to run again.

| Step | File | Writes? | Lock impact |
| --- | --- | --- | --- |
| 1. Preflight | `scripts/db/preflight_violations.sql` | No (read-only transaction, rolled back) | `ACCESS SHARE` per table while it counts (like any `SELECT`) |
| 2. Fix or skip | none (owner's decision) | Only if you change rows | Depends on the fix |
| 3. Validate | `scripts/db/validate_constraints.sql` | Schema metadata only | `SHARE UPDATE EXCLUSIVE` per table: reads and writes continue |
| 4. Health role | `scripts/db/db_health_role.sql` | Creates a role and an extension | None on application tables |
| 5. Secret | `db-health` environment secret `DB_HEALTH_DATABASE_URL` | No | None |

## 1. Preflight: count the rows that would fail

```bash
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f scripts/db/preflight_violations.sql
```

It prints one row per check, with counts only (no row values). Every
`problems` value should be `0`.

- Rows 1 to 47: rows that break one of the 47 `NOT VALID` constraints.
- Two rows per skipped constraint: duplicate or overlap groups (must be `0`
  before it can be added) and `missing` (`1` when the migration skipped it).
- Last row: `NOT VALID` constraints this file does not know. Not `0` means
  the file is out of date: regenerate it.

## 2. Fix or skip

A non-zero count means old rows break a rule. Changing or deleting those rows
is a data decision for the owner; nothing in this pack changes data. Either fix
the rows first, or leave that one constraint `NOT VALID` (new writes are still
checked) and remove its line from a local copy of the validate file.

## 3. Validate

```bash
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f scripts/db/validate_constraints.sql
```

- One `ALTER TABLE ... VALIDATE CONSTRAINT ...` per constraint, each in its own
  transaction. A failure stops the run; the earlier ones stay validated.
- Lock: `SHARE UPDATE EXCLUSIVE` on the table (the foreign key also takes
  `ROW SHARE` on `ecommerce_products`). Reads and writes keep working; only DDL,
  `VACUUM` and another validate on the same table wait. Each statement scans its
  table once. `lock_timeout = 5s` makes it give up instead of queueing behind
  other DDL; just run the file again.
- The end of the file has the skipped constraints as commented-out SQL. Run a
  block only if preflight shows `0` for its duplicate or overlap row and `1`
  for `missing`, by removing the `-- ` in front of its statements. The UNIQUE
  keys use `CREATE UNIQUE INDEX CONCURRENTLY` (no blocking) and then a short
  `ACCESS EXCLUSIVE` to attach the index. The healthcare exclusion constraint
  holds `ACCESS EXCLUSIVE` on `healthcare_appointments` while its index is
  built (the table is small).
- Check: run step 1 again. All `0`, and `SELECT count(*) FROM pg_constraint
  WHERE NOT convalidated;` returns `0`.

## 4. Read-only role for the DB health report

Replace `<CHOOSE_A_PASSWORD>` in a local copy of
`scripts/db/db_health_role.sql` with a new random password (for example
`openssl rand -base64 24`), then run it as the database owner:

```bash
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db_health_role.sql
```

It creates `qa_hub_monitor` (login, read-only by default, 3 connections at
most, no access to any table rows), grants `CONNECT` and `pg_read_all_stats`,
and runs `CREATE EXTENSION IF NOT EXISTS pg_stat_statements;`. Neon's docs say
this extension can be installed on any Neon project and that its statistics
are lost when the compute restarts or scales to zero. Check that Neon lets
the owner role grant `pg_read_all_stats`. If it refuses, skip that line: the
report still runs and shows other roles' query texts as
`<insufficient privilege>`.

Delete the local copy with the password afterwards.

## 5. Set the secret

Add `DB_HEALTH_DATABASE_URL` as a secret of the `db-health` environment
(Settings > Environments > `db-health` > Environment secrets), not as a
repository secret, and limit that environment to the `main` branch:
`postgresql://qa_hub_monitor:<password>@<direct-endpoint>/<database>?sslmode=require`.
If a repository secret of that name already exists, delete it once a run has
passed with the environment secret. See
[DEPLOYMENT.md, protected environments](DEPLOYMENT.md#protected-environments-for-database-secrets-owner-one-time).
Then run Actions > DB Health > Run workflow once. See
[DB_MONITORING.md](DB_MONITORING.md) for the report and the plan-limit
variable.

## Rollback

- Step 1: nothing to undo (read-only).
- Step 3, validate: nothing to undo. A validated constraint behaves exactly as
  before for new writes. To return to the pre-step state anyway, drop the
  constraint and re-add it `NOT VALID` (its condition is in the migration
  named next to it in the file).
- Step 3, added constraints: `ALTER TABLE <table> DROP CONSTRAINT <name>;`
  (this also drops the UNIQUE key's index). A leftover invalid index from a
  failed `CREATE INDEX CONCURRENTLY`: `DROP INDEX CONCURRENTLY IF EXISTS <name>;`.
- Step 4: the commands at the end of `db_health_role.sql`
  (`REVOKE`, `DROP OWNED BY qa_hub_monitor`, `DROP ROLE qa_hub_monitor`).
- Step 5: delete the secret; the workflow then reports "not configured".
