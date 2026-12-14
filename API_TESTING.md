# API Testing Standards

## Contract checks
Validate HTTP status, content type, required fields, field types, enums, schema compatibility, error shape, and documented headers. Prefer repository-owned schemas/contracts over hand-written assumptions.

**Breaking-change gate.** The FastAPI OpenAPI contract is committed as `.qa/openapi-baseline.json` (paths, components and security only; `info`/`servers` vary by environment). The CI `backend` job compares the contract of every change with the baseline on the base revision (`qa-engine/openapi_diff.py diff`). It fails on changes that break existing consumers: a removed path, operation, parameter, 2xx response or media type; a new required parameter, body or request property; tightened request types, enums or bounds; a response property removed or made optional; a response type change, a new enum value or newly nullable values; or authentication added. Additive changes are reported, not blocked.

- After an API change, run `python qa-engine/openapi_diff.py export` and commit the new baseline; `tests/contract/test_openapi_baseline.py` fails while it is stale.
- An intentional break needs an entry in `.qa/openapi-breaking-allowlist.json` with the id the gate prints and a reason (consumers updated or none exist). It is reviewed in the PR. Remove the entry once the change is on `main`.
- The first PR that adds the baseline has nothing to compare against, so the diff is skipped there with a notice.

**Schema fuzzing.** The baseline says what the API promises; `qa-engine/api_fuzz.py` checks that the running API keeps that promise for inputs nobody wrote a test for. The `API Fuzz` workflow (`.github/workflows/api-fuzz.yml`) starts the API on the runner with an ephemeral PostgreSQL, and Schemathesis generates requests from `/openapi.json`: boundary and huge numbers, empty, long and NUL-containing strings, wrong types. A finding is a 5xx response (`ST101`) or a response that does not match its documented schema (`ST108`); content type and documented headers are checked too.

- Pull requests replay a deterministic set of cases, so a new finding comes from the change. The nightly run explores with a fresh seed; rerun a finding with `python qa-engine/api_fuzz.py run --base-url http://127.0.0.1:8000 --report-dir out --seed <seed>`.
- Findings that are understood are listed with their root cause in `.qa/api-fuzz-known-issues.json`. Only unlisted findings are new. Remove an entry when its fix merges; the job summary lists entries that no longer reproduce.
- Every 422 body is an `HTTPValidationError` (`detail` is a list of `{loc, msg, type}`). Handlers raise business-rule 422s with `unprocessable()` from `backend/app/core/errors.py`, never `HTTPException(422, "text")`; the frontend's `friendlyApiError` shows the `msg` values.
- Checks, example counts and excluded operations (each with a reason) are in `.qa/api-fuzz.json`. Undocumented 4xx status codes are not checked yet, because FastAPI documents only 200 and 422.
- The runner refuses any host other than loopback (or `API_FUZZ_ALLOWED_HOSTS`): fuzzing sends random writes, so it must never target a shared or production deployment.
- A value the database rejects (integer out of range, text longer than its column, a NUL character) answers 422 in the `HTTPValidationError` shape through `backend/app/core/errors.py`, not 500.
- The job is informational: new findings appear in the job summary and as a warning. Set the repository variable `API_FUZZ_ENFORCE=true` to make them fail the job once the known list is empty.

## Security and behavior
Test authentication and authorization separately; deny unauthorized access by default. Cover invalid/missing fields, malformed JSON, oversized inputs, rate limits where configured, injection payloads, tenant isolation, and sensitive-field leakage.

## State and resilience
Verify persistence and database invariants, idempotency for retryable operations, pagination/filter boundaries, concurrency where relevant, timeouts, upstream failures, and safe error messages.

## UI/API consistency
For critical flows, compare the UI's displayed state with authoritative API/persisted state. Do not make E2E tests depend on undocumented internal implementation details.

## Evidence
Record sanitized request/response metadata, correlation IDs, test ID, environment, and commit SHA. Never store authorization headers or real personal/payment data.
