# Inactive synthetic flight-seat PostgreSQL reference

Prior main 89d22bf491f51a2b15e92af2b82f955d87295c4f has frozen migration
a9b0c1d2e3f4 (blob a533e7223638f668b056fc14cfaf368443e709ea) and the original
test file (blob 6784022bd63f0d448f895984f8fc8c377a872ad3). The migration's
independent reviewed rule is 0 <= available_seats <= total_seats. The pinned
four-case reference is not approved release policy; no candidate model enum or
metadata determines expected outcomes. Insert 0/10 and update -2/11 with capacity
10 are the only allowed cases. Existing native asserts and rollback remain.

The JUnit property records actual SQLSTATE 23514 and exact diagnostic constraint
name for rejected updates, or successful flush for accepted inserts. SQLite
does not emit PostgreSQL proof. Unexpected diagnostic values are redacted, never
converted into a success. Missing/malformed/duplicate properties or wrong case,
constraint or exact source line fail the standalone reference check. The reviewed
instrumentation source blob is 8661a766a5ea53bb7dc8699f5aa449515ecfe6fe,
with insert line 334 and update line 354. Integration must independently verify
that exact blob (or review and pin a new revision) against the native run; a
matching line in arbitrary source is not an attestation.

Native PostgreSQL execution is not available in the current cloud environment;
local fixtures test format, rejection and existing SQLite assertions only.
Actual native PostgreSQL artifact, source-line validation, exact revision,
report identity and independently approved prior-main contract registry are
required before treating a reference match as trustworthy semantic evidence.
The reference verifier is not wired to release, snapshot, or protected workflows.
No database/permissions/flags changes. Remaining 56 cases are not addressed.
