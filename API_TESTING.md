# API Testing Standards

## Contract checks
Validate HTTP status, content type, required fields, field types, enums, schema compatibility, error shape, and documented headers. Prefer repository-owned schemas/contracts over hand-written assumptions.

**Breaking-change gate.** The FastAPI OpenAPI contract is committed as `.qa/openapi-baseline.json` (paths, components and security only; `info`/`servers` vary by environment). The CI `backend` job compares the contract of every change with the baseline on the base revision (`qa-engine/openapi_diff.py diff`). It fails on changes that break existing consumers: a removed path, operation, parameter, 2xx response or media type; a new required parameter, body or request property; tightened request types, enums or bounds; a response property removed or made optional; a response type change, a new enum value or newly nullable values; or authentication added. Additive changes are reported, not blocked.

- After an API change, run `python qa-engine/openapi_diff.py export` and commit the new baseline; `tests/contract/test_openapi_baseline.py` fails while it is stale.
- An intentional break needs an entry in `.qa/openapi-breaking-allowlist.json` with the id the gate prints and a reason (consumers updated or none exist). It is reviewed in the PR. Remove the entry once the change is on `main`.
- The first PR that adds the baseline has nothing to compare against, so the diff is skipped there with a notice.

## Security and behavior
Test authentication and authorization separately; deny unauthorized access by default. Cover invalid/missing fields, malformed JSON, oversized inputs, rate limits where configured, injection payloads, tenant isolation, and sensitive-field leakage.

## State and resilience
Verify persistence and database invariants, idempotency for retryable operations, pagination/filter boundaries, concurrency where relevant, timeouts, upstream failures, and safe error messages.

## UI/API consistency
For critical flows, compare the UI's displayed state with authoritative API/persisted state. Do not make E2E tests depend on undocumented internal implementation details.

## Evidence
Record sanitized request/response metadata, correlation IDs, test ID, environment, and commit SHA. Never store authorization headers or real personal/payment data.
