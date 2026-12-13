# Reporting and Evidence

## Minimum report fields
Run ID; source commit SHA; branch; environment; start/end time; tool/version; test totals (passed/failed/skipped/retried); failures; security/RAG gate results; artifact links; and known limitations.

## Failure evidence
Attach sanitized stack traces, screenshots/traces, request/response excerpts, and correlation IDs when relevant. Remove secrets, cookies, tokens, PII, and payment data before upload.

## CI/release summary
Separate catalog size from discovered, executed, passed, failed, skipped, and historical counts. Report each job's actual result. Do not use a simulated run as CI evidence or infer production deployment from a successful build.

## Test Explorer snapshot
The `checkpoint` job in `.github/workflows/ci.yml` runs `qa-engine/ci_evidence_snapshot.py` after the revision-bound validation passes. It turns that run's JUnit XML and Playwright JSON into a Test Explorer snapshot (`latest_evidence.json` plus a gzip+base64 sidecar) and uploads it as the `test-explorer-snapshot` artifact, kept for 30 days. Every Monday (or on demand), `.github/workflows/publish-test-evidence.yml` takes the snapshot from the latest green CI run on `main`, checks that it matches the tested revision with zero failures, and opens or updates one PR from `automation/test-explorer-evidence`. That PR changes only `.qa/evidence/` and is merged like any other PR; the workflow never merges. It skips when the snapshot is already published or when the latest green commit only changed `.qa/evidence/`. Each publish replaces the previous CI-generated sidecar; curated historical snapshots stay, and Git history keeps every published one. The workflow needs Settings > Actions > General > "Allow GitHub Actions to create and approve pull requests" to be enabled. The snapshot is bound to the tested revision, so the Test Explorer labels it historical once later commits are serving. Flaky Playwright passes are counted and labelled, not hidden.

## Notifications
Notify on required gate failures, missing artifacts, stale revision mismatches, and release status changes. Include actionable links and ownership; avoid noisy duplicate alerts.

## Retention
Follow repository/org artifact retention settings and applicable privacy requirements. Document where evidence is stored and who can access it.
