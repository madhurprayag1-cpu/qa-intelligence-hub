# Test Execution Policy

## Environment controls
Default to local/CI test environments. Validate configured base URL, database URL, and environment before execution. Production smoke is read-only; mutations require documented authorization and a safe rollback plan.

## Timeouts and retries
Set explicit test, assertion, request, and job timeouts. Use bounded retries only for known transient conditions; preserve first-attempt failures and retry counts. Do not retry deterministic assertion failures to manufacture a pass.

## Parallelism and isolation
Parallelize only tests with isolated data and independent state. Use unique data namespaces, deterministic fixtures, and cleanup ownership. Limit concurrency for rate-limited/shared services.

## Quarantine
Flaky tests remain visible and tracked with owner, issue, expiry date, and reason. Quarantine cannot hide P0/P1 behavior or make a required release gate green.

Implementation (`qa-engine/flaky_tests.py`, registry `.qa/quarantine.json`):
- A test is flaky when it passed only after a retry in one run, or both passed and failed on the same revision across runs. A failure on a new revision is not called flaky; it may be a regression.
- Each registry entry needs `test_id`, `owner`, `issue`, `reason`, `priority` (P2 or P3 only), `added` and `expires` (ISO dates, at most 90 days apart). Missing fields, P0/P1, duplicates or an expired date block every gate policy; a missing registry file fails closed.
- `PRODUCTION_STRICT` ignores quarantine, so it cannot make the release gate green. Staging and PR policies exclude only quarantined flakes from `max_flaky_tests`. Quarantine never changes the failed-test count.
- CI keeps the last 50 runs' per-test results in the Actions cache and publishes a flaky-test report (run summary and `flaky-test-report` artifact). The `checkpoint` job then fails if the tested revision has any flaky test across its runs, so "Re-run failed jobs" cannot turn a pass/fail flip green; fix the test on a new commit. The cache can expire after 7 days without runs, which resets the history. Actions cache entries cannot be merged atomically, so two independent runs of the same revision that run at the same time keep separate histories; re-runs of one workflow run share history.

## Cancellation and artifacts
Honor cancellation; retain sanitized failure evidence. Mark missing/partial artifacts as incomplete. Release gates must fail closed when required evidence is missing, stale, or tied to a different revision.
