# QA Engine

Responsibilities:
- test registry
- execution orchestration
- result normalization
- quality gates
- regression selection
- flaky test detection and quarantine (`flaky_tests.py`, see `docs/GOVERNANCE.md`, "Test execution policy")
- schema-based API fuzzing (`api_fuzz.py`, Schemathesis; see `docs/GOVERNANCE.md`, "API testing standards")

The first implementation is intentionally provider/model independent.

CI failure triage (`failure_triage.py`): clusters a run's failed tests by
normalized error signature, suggests a failure-analysis category (`docs/GOVERNANCE.md`) per
cluster, links Playwright traces and request IDs, marks failures of tests in
the flaky-test report as known flaky (`--flaky-json`), and writes the result to
the CI run summary. Informational only: it never fails the build.

Regression fast lane (`regression_lane.py`): turns a PR's diff into pytest
targets with `regression_selector.py` (changed test files are always included;
shared config such as `conftest.py` or `pytest.ini` selects the full suite) and
runs them in the `regression-fast-lane` CI job, in parallel with the full suite.
The full suite remains the merge gate. The checkpoint job reports the lane's
miss rate: full-suite failed tests the lane did not select, divided by all
full-suite failed tests ("n/a" on runs with no failures). Playwright specs are
not part of the lane.
