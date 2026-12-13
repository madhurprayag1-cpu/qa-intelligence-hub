# QA Engine

Responsibilities:
- test registry
- execution orchestration
- result normalization
- quality gates
- regression selection
- flaky test detection and quarantine (`flaky_tests.py`, see `EXECUTION_POLICY.md`)

The first implementation is intentionally provider/model independent.

CI failure triage (`failure_triage.py`): clusters a run's failed tests by
normalized error signature, suggests a `FAILURE_ANALYSIS.md` category per
cluster, links Playwright traces and request IDs, marks failures of tests in
the flaky-test report as known flaky (`--flaky-json`), and writes the result to
the CI run summary. Informational only: it never fails the build.
