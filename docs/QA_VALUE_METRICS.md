# QA value metrics

The **QA Platform > QA Value** tab shows what the QA tooling in this repository
is worth, in numbers taken only from evidence CI already produces. A metric with
no data shows **N/A** and the reason. Nothing is estimated or filled in.

## Pipeline

| Step | Where |
|---|---|
| Fetch GitHub history and the newest CI evidence artifacts | `qa-engine/qa_value_metrics.py fetch` |
| Compute the metrics JSON (pure, unit-tested) | `qa-engine/qa_value_metrics.py build`, `tests/unit/test_qa_value_metrics.py` |
| Run after every CI run on main, nightly, on demand | `.github/workflows/qa-value-metrics.yml` (artifact `qa-value-metrics` + job summary) |
| Publish the snapshot the page reads | nightly / manual run opens a PR updating `frontend/public/qa-value-metrics.json`, dispatches every workflow that owns a required check (CI, Supply chain, Lint (Python), Evidence check, CodeQL) on it, and enables auto-merge (squash) if the PR changes only that file. GitHub merges it once all required checks pass; needs Settings > General > Allow auto-merge |
| Render | `frontend/src/components/QaValueDashboardView.tsx`; tests `tests/ui/qa_value_dashboard.spec.ts`, A11Y-J6, VIS-J6 |

The window is 30 days (`WINDOW_DAYS` in the workflow).

## Definitions

| Metric | Formula | Source |
|---|---|---|
| Flaky tests detected | tests that passed and failed on the same revision | `flaky-test-report` artifact (newest main CI run) |
| Flaky test rate | flaky tests / distinct tests in the flaky history | same |
| Tests in quarantine | entries in `.qa/quarantine.json` | repository |
| Main branch CI pass rate | successful / (successful + failed) CI runs on main; cancelled runs excluded | Actions API |
| Failed tests triaged, failure clusters | sums over up to 50 `failure-triage` artifacts in the window | CI artifacts |
| Triage items saved | 1 - clusters / failed tests; N/A when there were no failures | same |
| Fast lane: minutes saved per PR run | median of (backend full-suite job - fast-lane job) duration over the 20 newest PR CI runs where both succeeded | Actions jobs API |
| Fast lane miss rate | full-suite failures outside the fast-lane selection / all full-suite failures (`regression_lane.miss_report`); a nested-regression test (e.g. the remediation tests) that failed only because a test it runs failed and was selected counts as a cascade, not a miss; over up to 30 runs; N/A when the full suite had no failures | `regression-fast-lane` + `ci-evidence-backend` artifacts |
| Requirements tracked / covered / high-risk gaps | from the traceability report; covered = status `COVERED` | `requirement-traceability` artifact (newest main CI run) |
| API fuzz cases, new and known findings | Schemathesis summary | `api-fuzz` artifact (newest main run) |
| Mutation score | `mutation_score` if the result has one, else killed / (killed + survived) | `mutation-testing-evidence` artifact; N/A until a mutation run exists |
| Production deploys per week | Production deployments / (window / 7); Vercel redeploys of the same commit count | Deployments API |
| Lead time for changes | median PR open-to-merge time of PRs merged to main | Pulls API |
| Change failure rate | failed / completed `post-deploy-smoke` runs triggered by a deployment | Actions API |
| Escaped defects | not tracked yet (no defect tracker tags production bugs): always N/A | none |

## Limits

- Artifacts expire after 14 to 30 days, so older runs drop out of the window.
- Lead time starts at PR open, not first commit, so it understates lead time for
  long-lived branches.
- Change failure rate counts only failures the post-deploy smoke test detects.
