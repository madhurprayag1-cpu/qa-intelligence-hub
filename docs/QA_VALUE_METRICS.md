# QA value metrics

The **QA Platform > QA Value** tab shows what the QA tooling in this repository
is worth, in numbers taken only from evidence CI already produces. A metric with
no data shows **N/A** and the reason; an artifact that exists but could not be
downloaded is named as such. Nothing is estimated or filled in.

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
| Production builds per week | Production-target deployments / (window / 7). Every merge to main makes one; it goes live only when it is promoted ([DEPLOYMENT.md section 7](DEPLOYMENT.md#7-promoting-to-production-8-pm)), so this is **not** a deploy count | Deployments API |
| Deploys per week (at least) | distinct revisions that production started to serve / (observed days / 7). Observed = from the first smoke report that names the served revision to the fetch. The revision served in that first report was already live, so it is not counted. The short and the full form of one SHA count once. N/A with less than 7 observed days | `served_revision` in `post-deploy-smoke-evidence` artifacts |
| PR open to merge (median) | median time from opening to merging, for PRs merged to main | Pulls API |
| Change failure rate (smoke checks) | revisions that failed a smoke check while live / revisions seen live. A failed `deployed-revision` check alone is not a failure: production still served the earlier promoted build. A failed report without a readable check list counts as a failure. N/A when a failed run does not say which revision was live | failed checks in the same artifacts |
| Escaped defects | not tracked yet (no defect tracker tags production bugs): always N/A | none |

## Limits

- Artifacts expire after 14 to 30 days, so older runs drop out of the window.
- Deploys and change failure rate use only smoke runs that check production
  (after a production build, every 6 hours, and the promotion gate). Pull-request
  and manual smoke runs are left out. Their reports expire after 14 days, so the
  observed period is shorter than the window; the page shows it.
- The deploy count is a minimum. A revision that was replaced before the next
  smoke run is missed, and a rollback to a revision already seen is not counted again.
- A passing smoke run without a readable report cannot be used. The metric text says how
  many there were.
- PR open to merge is not the DORA lead time: it ends at the merge, not when the
  change goes live, and starts at PR open, not at the first commit.
- Change failure rate counts only failures the post-deploy smoke test detects.
- Files written before builds and deploys were told apart use the ids
  `deploy_frequency`, `lead_time` and `change_failure_rate`. The page relabels the
  first two and shows the third as N/A.
