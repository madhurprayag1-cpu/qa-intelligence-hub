# Inactive protected ledger transport proposal

This is review material, **not deployed or authorized**. Do not execute the SQL
proposal under ordinary migrations or a production role. The adapter does not
create or connect to a database; it accepts a fresh injected session only.

## Proposed stage boundary

A separately approved staging-only administrator must provision a dedicated
non-login schema owner and a dedicated login runtime role
`qa_owner_ledger_runtime` (nonowner, no broad inherited grants, no CREATE/DDL,
no DELETE/TRUNCATE, no role changes, no production reach). Review grants
explicitly: USAGE on the ledger schema, SELECT and column-specific INSERT/UPDATE
only for the reference operations. PostgreSQL row locking also requires an
UPDATE privilege on the guard relation; grant only the fixed repository ID
column, which has an exact CHECK. Runtime cannot delete the guard or revoke
tombstones. Restrict receipt/lease updates to the protected controller;
**candidate test processes must never receive this credential**. The schema
proposal intentionally contains no role creation or grants.

These role-name checks do not establish actual privileges or role memberships; independently verify the stage grants and isolation.

The adapter receives a fresh autocommit session with dictionary row results,
e.g. a protected psycopg connection factory. It checks both session login and current role, explicitly
starts READ COMMITTED, pins search path, locks the singleton repository row,
then reuses the reviewed reference transition code. All receipt pin,
revocation, reserve, claim and reconciliation transitions take the same lock.
The partial unique index independently restricts unresolved leases to one.
Revocation before pin remains a tombstone. The untrusted transport failure
path is quarantined; expiry cannot release a dispatched effect. Reconciliation
needs the existing authenticated exact terminal verifier. No external effect
is executed by this module.

## Required before activation

The protected controller, independent native receipt verification and reliable
clock are not implemented here. Successful local synthetic tests do not attest
any of these. The SQL has not been executed on PostgreSQL; actual transactional
rollback, concurrency, isolation, restricted role permissions and connection-loss
behavior are **NOT MEASURED**. A COMMIT response lost in transport is
ambiguous; the controller must read and reconcile before attempting any
external effect, never blindly retry. Separate approval is required for the
stage schema/role/credentials, actual native exercise and any release activation.
No changes to current workflow or app configuration are proposed by this
reference.

## Opt-in disposable PostgreSQL rehearsal (not native attestation)

The current backend CI uses a per-job PostgreSQL 16 service with a synthetic
run-derived password, but that service is shared with ordinary migration/seed
and regression tests in its job. The existing loopback database safety rule
cannot prove that an arbitrary local database is disposable. Do **not** create
roles or apply this proposal through `DATABASE_URL` or the shared CI service.

The separate rehearsal launches its own unprivileged PostgreSQL instance in a
fresh temporary directory, disables TCP, and connects only via that directory's
private Unix socket. It creates synthetic roles in that instance only and
destroys the instance on exit; it never reads `DATABASE_URL`. Run in a dedicated
ephemeral runner with trusted PostgreSQL 16 server binaries and project test
dependencies, without PG environment overrides or any deployment credentials:

```sh
PYTHONPATH=.:qa-engine:backend python scripts/rehearse_owner_ledger_postgres.py --postgres-bin /usr/lib/postgresql/16/bin
```

The rehearsal checks cross-candidate reservation exclusion, wrong-role denial,
restricted write privileges, explicit rollback, and ambiguous-effect quarantine
until a **synthetic** terminal observer reconciles the lease. It exits nonzero
if binaries, startup, SQL, or assertions fail; it is not invoked by the current
workflow and does not create a fake PASS/skip. This local cloud computer lacks
PostgreSQL server binaries, so SQL execution and all native concurrency outcomes
remain **NOT MEASURED**. Actual protected stage role grants, connection-loss
reconciliation, authenticated terminal observations and activation remain separate
gates. Do not add the rehearsal to a protected workflow without separate review.

The launcher accepts only the root-owned, non-group/world-writable PostgreSQL
16 system installation at `/usr/lib/postgresql/16/bin` (no symlink components),
rejects inherited PG and dynamic-loader overrides, and launches child processes
with a minimal fixed environment. In the disposable database it revokes PUBLIC
temporary-table and public-schema CREATE privileges; the native exercise checks
that the runtime login cannot create temporary tables, schemas or public tables.
These setup and denial checks are unobserved until real PostgreSQL executes.

### Separate native CI proposal (critical review required)

The proposed path-filtered `Disposable ledger rehearsal` workflow uses the
standard public-repository Ubuntu 24.04 hosted runner, whose official image
lists PostgreSQL 16 already installed with its service disabled. It does not
start that service, require sudo, use paid runners, set a protected environment,
or change any existing required release check. Checkout credentials are not
persisted; the actual rehearsal subprocess inherits only an explicit minimal
environment. Its own trust checks fail closed if runner binaries are absent,
mutable or not from the expected system path. No current run has measured
the native SQL outcomes; a future green job would be ordinary candidate CI
evidence, not protected producer attestation or real staging proof.

References:
- [Official Ubuntu runner image manifest](https://github.com/actions/runner-images/blob/main/images/ubuntu/Ubuntu2404-Readme.md)
- [GitHub Actions public-repository standard runner billing](https://docs.github.com/en/actions/concepts/billing-and-usage)
