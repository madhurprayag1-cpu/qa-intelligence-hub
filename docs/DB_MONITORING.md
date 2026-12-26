# Database monitoring

Two checks cover gaps S5 and S6 of the gap review: migrations measured at
realistic data volume, and a daily read-only health report of the production
database.

## 1. Daily health report (S6)

| Part | Where |
| --- | --- |
| Script (read-only) | `scripts/db_health.py` |
| Workflow | `.github/workflows/db-health.yml` (daily 05:23 UTC + manual run) |
| Tests | `tests/unit/test_db_health.py` |

The report shows:

- **Database size** and its share of the plan's storage limit.
- **Largest tables** (size with indexes and TOAST) and their estimated row
  counts from `pg_stat_user_tables` (no table scans).
- **Slowest statements** by mean time from `pg_stat_statements`, when the
  extension is installed. When it is missing or cannot be read, the report says
  so and still runs.

Exit codes: `0` OK or warning, `1` size at or above the fail threshold, `2`
cannot run (no URL, not PostgreSQL, connection or query error). Exit 1 or 2
fails the workflow. On `main`, the `alert` job then opens or updates one
`qa-alert` issue with source `db-health`, and closes it on the next good run
(see [ALERTING.md](ALERTING.md)).

Safety:

- Every query runs in one `BEGIN READ ONLY` transaction with a 30 s statement
  timeout, and the transaction is rolled back at the end.
- It reads only catalog and statistics views, never table data.
- It never prints the URL, and it strips the user, password and host from
  driver errors.

The report goes to the run's job summary, so anyone who can see this
repository's Actions runs can read it. It holds table names, sizes, row
estimates and normalized query texts. PostgreSQL replaces literal values in
those texts with `$1`, `$2` and so on.

### What the owner must add

Until step 2 is done, the workflow prints a notice ("DB health not
configured") and succeeds. Nothing connects to the database.

1. **Create a read-only monitoring role in Neon.** In the Neon SQL editor, as
   the database owner, run this. Generate the password and keep it only in
   the secret.

   ```sql
   CREATE ROLE qa_hub_monitor WITH LOGIN PASSWORD '<generated password>';
   GRANT CONNECT ON DATABASE <database> TO qa_hub_monitor;
   ALTER ROLE qa_hub_monitor SET default_transaction_read_only = on;
   -- Optional: lets the role see the query text of other roles' statements.
   GRANT pg_read_all_stats TO qa_hub_monitor;
   ```

   The role needs no `SELECT` on application tables. Sizes and statistics come
   from catalog functions and views. If Neon refuses the `pg_read_all_stats`
   grant, the report still works, but other roles' query texts show as
   `<insufficient privilege>`.

2. **Add the secret `DB_HEALTH_DATABASE_URL`** to the `db-health`
   environment (Settings > Environments > `db-health` > Environment secrets). Use that role's connection string for the **direct**
   (non-pooled) endpoint, with `sslmode=require`, for example:
   `postgresql://qa_hub_monitor:<password>@<endpoint>.neon.tech/<database>?sslmode=require`.
   Never reuse the application's `DATABASE_URL`, which can write.
   Store it as a secret of the `db-health` environment (main branch only), not
   as a repository secret: see
   [DEPLOYMENT.md, protected environments](DEPLOYMENT.md#protected-environments-for-database-secrets-owner-one-time).

3. **Enable `pg_stat_statements`** for slow-query tracking. As the database
   owner, run:

   ```sql
   CREATE EXTENSION IF NOT EXISTS pg_stat_statements;
   ```

   Neon loads the library already, so only the extension has to be created
   (INFERENCE from Neon's documentation: check it on the project). Neon may
   reset these statistics when the compute restarts or scales to zero, so the
   report shows statements since the last restart. On a self-hosted server,
   `pg_stat_statements` must also be in `shared_preload_libraries`, which needs
   a restart. Until then, the report says "installed but could not be read
   (SQLSTATE 55000)".

4. **Set the plan limit.** Set the repository variable `DB_HEALTH_PLAN_LIMIT_MB`
   to the storage limit of the Neon plan in use. It defaults to `512`, which
   is stricter than the 1 GB per project of the Free plan ([SLO.md](SLO.md), with
   source and date). Which plan the project uses is not recorded here: check it in Neon.
   Optional variables: `DB_HEALTH_WARN_PERCENT` (default `70`, only a warning
   line) and `DB_HEALTH_FAIL_PERCENT` (default `85`, fails the run).

To run it once by hand: Actions > DB Health > Run workflow. To run it locally
against a database you are allowed to read:

```bash
DB_HEALTH_DATABASE_URL=postgresql://... python scripts/db_health.py --format markdown
```

## 2. Migrations at realistic volume (S5)

`tests/database/test_migration_volume.py` runs in the CI backend job on its
PostgreSQL service container:

1. It migrates a scratch database to the revision before head. That is the
   state production is in just before the next `migrate-production` run.
2. It bulk-loads tens of thousands of rows with `INSERT ... SELECT
   generate_series`: about 40,000 each in bookings, payments, CDRs,
   observations and transactions, on top of about 42,000 flights.
3. It upgrades to head through `vercel_migrate.upgrade_with_guards`, the
   production path (what `migrate-production` runs with `--apply`), with `lock_timeout=5s` and `statement_timeout` equal to the
   budget.
4. It asserts that the upgrade, the downgrade and the upgrade again each finish
   within the budget, and that no rows are lost.

The test records which tables the upgrade held `ACCESS EXCLUSIVE`, the lock
that blocks reads and writes. Every lock is held for the whole upgrade, because
the upgrade is one transaction. The durations and locked tables are in the
JUnit XML as test properties and in the `-s` output.

Tunables: `MIGRATION_VOLUME_ROWS` (default `20000`) and
`MIGRATION_VOLUME_BUDGET_SECONDS` (default `60`).

When a new migration changes a seeded table so that the seed no longer fits,
the test fails with "update _volume_recipes in this file". Example: a new
NOT NULL column with no default.

The volume tests exist only on a local or CI PostgreSQL server (the same check
as `test_migration_roundtrip.py`). They are not defined on SQLite, rather than
skipped, because the release gate counts skipped tests as not passed. A guard
test fails if CI runs on PostgreSQL without them.

Limits: the seed is synthetic. It is sized for CI time, not production's real
row counts, so read the budget as a regression alarm, not a production
forecast. Once production has real volume, compare it with the health report's
row estimates and raise `MIGRATION_VOLUME_ROWS` to match.
