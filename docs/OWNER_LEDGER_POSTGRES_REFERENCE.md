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
