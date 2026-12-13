# Failure Analysis and Root Cause

## Evidence first
Collect the exact test ID, run ID, commit SHA, environment, timestamp/timezone, sanitized logs, stack trace, screenshots/trace, request/response metadata, and dependency/service health.

## Classification
Classify as product defect, automation/test defect, test-data issue, environment/dependency issue, timing/race, or inconclusive. A symptom or error message alone is not a root cause.

## Analysis method
1. Establish expected versus actual behavior.
2. Reconstruct the timeline and correlate IDs.
3. Identify the first causal divergence, not only the final exception.
4. Reproduce with controlled variables.
5. Test the hypothesis and identify the smallest supported cause.
6. Propose a fix plus a regression test.

## Report format
- Verdict / primary cause (or unresolved)
- Evidence (1–3 strongest facts)
- Impact and scope
- Confidence and alternative hypotheses
- Corrective action / owner
- Regression validation and linked evidence

Never invent evidence or expose secrets/PII. Mark uncertain conclusions explicitly.

## Automated CI triage
Every CI run's `checkpoint` job runs `qa-engine/failure_triage.py` on the run's JUnit XML and Playwright JSON. It:
- groups failed tests by a normalized error signature (error type, message with ids/timestamps/long numbers removed, and the product-code frame that raised it; test-code frames are ignored so one product bug failing many tests forms one cluster);
- suggests one of the classes above (product, automation, data, environment, timing, inconclusive) from ordered, documented rules, with the rule name and a confidence;
- links evidence: Playwright trace/screenshot paths in the `ci-evidence-e2e` artifact, request IDs found in the error text, and the run URL;
- marks clusters whose tests are in the flaky-test report (`flaky_tests.py report`, passed as `--flaky-json`) as "known flaky". Only a test that passed and failed on this same revision lowers its cluster to `timing` with low confidence (environment matches are kept); flaky history from other revisions marks the cluster but never changes its category, so an old flake cannot hide a new regression. Triage runs after the flaky report in the same job, so it sees history up to and including this run.

The output goes to the run summary and the `failure-triage` artifact (Markdown + JSON). It is a starting hypothesis, not a verdict: a rule match is a symptom, so confirm with the analysis method above before filing a defect. Triage is informational and never fails the build. No AI provider is called.
