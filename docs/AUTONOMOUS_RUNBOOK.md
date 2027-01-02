# Runbook: one requirement, from issue to production

Status 2027-01-02: dry-run tested up to a green draft PR (see section 6). Steps
marked SCRIPT run `qa-engine/delivery/pipeline.py`; AGENT steps are done by a
separate Claude agent per role; OWNER steps are Madhur's. Nothing here grants
merge or release authority; section 4 says what does.

## 1. Steps, who does them, where the result is recorded

| # | Step | Who | Record |
|---|---|---|---|
| 1 | Write the requirement (template: [REQUIREMENT_TEMPLATE.md](REQUIREMENT_TEMPLATE.md)) and open it as a feature-request issue | OWNER | The issue |
| 2 | Intake: issue must come from the owner login, open, in the form's 4 sections, 1 to 20 criteria. UI and unit-test paths only; a backend or domain-pack requirement uses the external-plan and external-task route with a routing receipt (`external_scope.py`), which keeps its own path rules | SCRIPT (`parse_issue`) | stops on bad input |
| 3 | Analysis: criteria IDs AC1.., scenarios, tier, questions. Tier 2 or higher, or a vague criterion, stops here | SCRIPT `pipeline.py analyse` | `<out>/analysis.json` |
| 4 | Test cases: write tests per criterion, in new test files only; run them and show the new behaviour tests fail first | AGENT (test author) | commit on the branch |
| 5 | Freeze: digest of the test files, bound to the analysis, plus the commit they were frozen at | SCRIPT `pipeline.py freeze` | `<out>/frozen.json` |
| 6 | Development: code only, in approved paths; may not touch frozen tests | AGENT (developer, a different agent) | commit on the branch |
| 7 | Check the developer diff (frozen bytes intact, paths approved, no protected path) | SCRIPT `pipeline.py check-diff` | exit code |
| 8 | Review: read-only review of the diff against the criteria and the tests | AGENT (reviewer, a third agent) | verdict text, saved as review JSON |
| 9 | Traceability gate: every criterion has a passing test, roles are separate, review is for this head, tier did not rise | SCRIPT `pipeline.py gate` | `<out>/gate.json` |
| 10 | Draft PR, then required CI on the exact head (18 contexts), review threads resolved | AGENT + CI | PR checks |
| 11 | Merge (squash) of a tier 0 or 1 PR whose head SHA is the one the gate and CI saw | see section 4 | merge commit SHA M |
| 12 | Staging rehearsal for M: `rehearse-release.yml`, `staging=true`, on `main`, forced smoke failure and restore | AGENT dispatches (needs section 5 switches on) | Actions run |
| 13 | Release for M: `release-production.yml` starts on the push to main, waits for green CI and the staging run for M, then preflight, migrate, promote, smoke | WORKFLOW | Actions run, smoke report |
| 14 | On smoke failure: the workflow promotes the previous deployment and opens an alert | WORKFLOW | Actions run, alert issue |
| 15 | Report to the owner: requirement, M, run links, timings, what failed | AGENT | thread summary |

`<out>` is any directory; keep it with the run evidence, not in `.qa/`.

## 2. Commands (steps 3, 5, 7, 9)

```bash
export PYTHONPATH=backend:qa-engine
P="--issue-json issue.json --repository OWNER/REPO --owner OWNER --base-sha BASE --paths <approved paths> --out out"
python qa-engine/delivery/pipeline.py analyse    $P
python qa-engine/delivery/pipeline.py freeze     $P --repo . --test-files <test files>
python qa-engine/delivery/pipeline.py check-diff $P --repo .
python qa-engine/delivery/pipeline.py gate       $P --repo . --results r.json --criterion-tests m.json --roles roles.json --review review.json
```

Exit codes: 0 ok, 1 blocked, 2 bad input, 3 needs the owner. `issue.json` must be
fetched from GitHub by a trusted job, never typed or taken from the issue text.

Tier 1 includes ordinary backend code (business routers, schemas, domain packs) and all tests. Infrastructure routers, models, migrations, core, auth, payments, healthcare and fintech paths, user/patient/passenger/customer/profile names, generated API files and anything unknown are tier 2 or higher. An API contract change regenerates `.qa/openapi-baseline.json` and the frontend types, which are tier 2 paths, so it always asks.

## 3. Stops (always ask the owner, never continue alone)

Tier 2 or higher (login, permissions, payments, security, personal data,
database or migrations, cost, workflows, gates, governance, dependencies, unknown
paths, diff over 400 lines), a vague or missing criterion, a failed or missing
check, a tier that rose during development, review not approved.

## 4. Where the approval sits

- One SHA: the tests, the gate and the review bind to the PR head; after a squash
  merge, CI, staging and release bind to the merge commit M. The owner's approval
  can only cover one of them, so it is asked **at the merge**, for the exact PR
  head, and the release then needs no second yes because the release workflow
  checks M itself (green CI, staging run for M, smoke).
- Merging does not change production: the production domain stays on the last
  promoted build until step 13 finishes (DEPLOYMENT.md section 7). A failed
  staging run for M therefore blocks the release and leaves production as it was;
  fix forward or revert.
- Today the repo rule (AGENTS.md section 41) needs the owner's approval of the
  exact base and head for every merge. A standing approval for tier 0 and 1 is
  proposed in its own PR and is **not active** until that PR is merged.
- Release stop (this branch): `release-production.yml` preflight runs
  `qa-engine/delivery/release_tier.py` on the whole change from the serving
  revision to M. Tier 0 and 1 pass. Tier 2 stops unless a commit comment on M has
  the line `APPROVE-RELEASE <M>` (unedited, by the owner's account); tier 3 and
  any error always stop. Limit: agents using `gh` post as the owner's login, so
  the check stops accidents but cannot tell a person from an agent acting as that
  person.

## 5. Switches the owner must have on (GitHub and Vercel settings, agents get 403)

`AUTO_RELEASE_ENABLED=true`, `STAGING_RELEASE_ENABLED=true`,
`STAGING_SYNTHETIC_ONLY=true` (repository variables), the staging Vercel project
unpaused for the rehearsal, and the `production-release` and `staging-release`
environments without a required reviewer if no tap is wanted (not verified from
here). One merge per IST day is the repo's cadence rule (DEPLOYMENT.md).

## 6. Dry run record (2027-01-02, synthetic requirements, draft PRs, never merged)

| Run | Requirement | Tier | Time (local, analysis to push) | CI |
|---|---|---|---|---|
| 1, PR 453 | 404 page truncates long paths (frontend) | 1 | about 2 minutes | see PR; webkit E2E is a known runner flake |
| 2, PR 459 | Telecom voicemail knowledge document (domain pack, routing receipt) | 1 | about 5 minutes | see PR |

Three separate agents each time: test author, developer, independent reviewer.
The gate reported 0 blockers on both.

What was manual or failed, and the fix:

- The developer diff was first measured from the wrong base (it included the test
  author's commit). Fixed: `freeze_sha` is now recorded and used.
- Vitest files were rejected as test paths. Fixed with `is_test_path`.
- The legacy intake is UI and unit-test only. Backend and domain-pack work uses
  `--routing-receipt` (external scope).
- Adding data broke an existing test that counted it (`len(docs) == 5`). The test
  author must amend that test; then widen the scope and freeze again. This is a
  manual step.
- A new test or doc changes `tests/catalog/master_catalog.json`: run
  `npm ci`, then `python qa-engine/catalog_manager.py`. The pipeline allows
  generated paths (`GENERATED_PATHS`) without listing them in scope.
- A new doc also needs a line in `docs/README.md`, or `test_docs_links` fails.
- Test ids in the criterion map must start with the frozen test file path (`path::name`), and the freeze command needs the test files committed first; the gate blocks a frozen file with no mapped result.
- The results file format is `{"tested_sha": <head>, "results": {...}}`.
- Local ruff is 0.16.9; CI pins 0.17.7. CI is the real formatting check.

Approval in comments cannot be trusted: a comment written by an agent through
`gh` is authored by the owner's own login. Only a person-only control (environment
reviewer, ruleset) separates them.
