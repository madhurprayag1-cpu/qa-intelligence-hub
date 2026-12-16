# Multi-agent rules

Rules for any task that more than one agent works on at the same time. Goals:
no duplicate work, no agent doing another agent's work, and a clean merge at
the end. Every rule in [AGENTS.md](../AGENTS.md) still applies; where this
file is stricter, this file wins.

The ownership map is [.agents/ownership.json](../.agents/ownership.json).
`qa-engine/agent_ownership.py` enforces it in CI for every pull request from a
branch named `agent/<agent>/<task-id>`, using the map from the base branch so
a pull request cannot change its own rules. The check enforces ownership for
agents that follow the branch naming; it does not stop a bad-faith agent that
names its branch differently. Branch protection and the verifier cover that.

## 1. Roles

One role per agent. No agent takes a second role in the same task.

| Role | Does | Never does |
|---|---|---|
| Orchestrator (main session) | Plans, splits work into tasks, assigns, tracks, unblocks, decides disputes, writes the final report. Edits only `.agents/TASKS.md`, `.agents/PROGRESS.md`, `.agents/DECISIONS.md`. | Writes code, tests or docs. |
| Worker (one per area) | Builds its task inside the paths it owns. | Edits files it does not own. Widens its own scope. |
| Contract owner | Owns the API contract: request/response schemas in `backend/app/schemas/` and the contract tests in `tests/contract/`. | Changes the contract without an approved change request. |
| Integrator | Merges branches in order, owns dependency manifests, lockfiles and agent config, resolves merge conflicts. | Rewrites another agent's logic to make a merge pass. |
| Verifier | Checks each task against its acceptance criteria and real test output. Approves or rejects. | Fixes code. It has not seen the work being built. |

Subagent definitions for each role are in `.claude/agents/`.

## 2. Ownership

- Each path has exactly one owner. The first matching rule in
  `.agents/ownership.json` decides it. Check a path with
  `python qa-engine/agent_ownership.py --owner <path>`.
- A worker edits only files it owns and files marked `shared`
  (`tests/unit/`, `tests/helpers/`, the conftest files, `.qa/` state files,
  `requirements/`). The orchestrator gives each shared file to one task at a
  time.
- `generated` files (`.qa/openapi-baseline.json`,
  `frontend/src/generated/`, `tests/catalog/`, `COVERAGE_MATRIX.md`) are
  committed by whichever worker's change needs them, as the output of the
  regenerate command in AGENTS.md ("Generated files"), never hand-edited. The
  CI checks for these files keep every pull request consistent; the verifier
  confirms they match a fresh regeneration.
- `integrator` files (dependency manifests and lockfiles, `AGENTS.md`,
  `CLAUDE.md`, `.claude/`, `.agents/` except the board) change only on the
  integrator's branch. A worker that needs one changed sends a change request.
- `human` files (`.qa/openapi-breaking-allowlist.json`, `LICENSE`) are never
  changed by an agent.
- A new file goes under the owning agent's folder. If the owner is unclear,
  ask the orchestrator first.
- Pytest rewrites some tracked files under `.qa/` and `reports/`. Revert them
  before committing (`git checkout -- .qa reports`), as AGENTS.md says.

## 3. Contract first

1. Before parallel work starts, the orchestrator writes the contract into the
   task card: endpoints, methods, request and response fields, error codes, DB
   schema changes, shared test data IDs.
2. The contract owner merges first: the request/response schemas in
   `backend/app/schemas/` and contract tests for the new shapes. Routes do not
   exist yet, so the OpenAPI baseline does not change in this step.
   If the task changes an existing schema that a route already uses, the
   contract owner regenerates the baseline and API types in the same pull
   request.
3. The backend agent then adds the routes that use those schemas and, in the
   same pull request, regenerates `.qa/openapi-baseline.json` and
   `frontend/src/generated/api-types.ts`. The frontend agent builds against
   the task card and the merged schemas, with mocks until the routes merge.
   Guessing the other side is not allowed.
4. A contract change during the task is a change request to the orchestrator.
   It updates the task card, the contract owner changes the schemas, and every
   affected worker rebases before continuing.

## 4. Tasks and no duplicate work

- Every piece of work is a task in `.agents/TASKS.md`. No task, no work.
- Each task card has: ID, owner agent, goal, files in scope, inputs, expected
  output, acceptance criteria, depends on, status
  (`todo`, `in_progress`, `in_review`, `done`, `blocked`).
- Only the orchestrator creates, assigns, splits and closes tasks. Before
  creating one it checks that no open task covers the same goal or files.
- One task has one owner agent. Two open tasks never share a file in scope,
  except `generated` files, which each branch regenerates after rebasing.
- A worker that finds extra work reports it to the orchestrator as a new task.
  It does not do the work itself.

## 5. Isolation

- Each worker uses its own git worktree and branch `agent/<agent>/<task-id>`
  (for example `agent/backend-agent/T07`), created from the latest `main`.
- Never commit to `main`. Conventional commit messages with the task ID:
  `feat(T07): add fare filter endpoint`.
- Stage exact paths, never `git add -A` or `git add .`. Never `git stash` when
  worktrees share the clone.
- Rebase on the latest `main` before asking for review.

## 6. Communication and handoff

- Agents do not talk to each other. All coordination goes through the
  orchestrator; workers return results in their final message, and the
  orchestrator updates the board.
- Every finished task ends with a handoff note in the PR description: what
  changed, files touched, how to test, known limits, follow-up tasks.
- The orchestrator updates `.agents/PROGRESS.md` after each finished task so
  work can resume after a crash or a usage limit.

## 7. Integration and merge order

1. Merge order: contract owner, then db-agent, then backend-agent, ai-agent
   and qa-engine-agent, then frontend-agent, then e2e-agent, then devops-agent
   and docs-agent, then the integrator's own branch (lockfiles, agent config).
   The orchestrator's board pull requests (`agent/orchestrator/<task-id>`,
   board files only) can merge at any point; they never touch code.
2. One pull request at a time. Squash-merge only when every required check is
   green on the exact commit, there are no conflicts and every review thread
   is resolved (AGENTS.md section 41).
3. After each merge, the next branch rebases on the new `main` and CI runs
   again on it. A green check on an earlier commit is not evidence.
4. If a merge breaks `main`, revert that merge and send the failure log back
   to the owning agent. Do not patch another agent's code.
5. Risky changes (application behaviour, migrations, security controls, auth,
   major upgrades, anything that weakens a test or gate) still need the
   owner's recorded approval before merge, as AGENTS.md says.

## 8. Conflict resolution

| Conflict | Rule |
|---|---|
| Two agents changed the same file | The owner in `.agents/ownership.json` wins. The other agent redoes its change as a change request. |
| Code does not match the contract | The contract wins. The code's owner fixes the code. |
| Design or logic disagreement | The orchestrator decides and records it in `.agents/DECISIONS.md`. The decision is final for that task. |
| A test fails after a merge | The owner of the code under test fixes it. The test's owner fixes it only if the verifier confirms the test is wrong. |
| Generated file conflict | Do not hand-merge. After rebasing, the branch's owner reruns the regenerate command (see "Generated files" in AGENTS.md) and commits the result. |

## 9. Definition of done

A task is done only when all of these hold:

- Acceptance criteria met, with proof (test output, screenshot or log).
- Ruff, mypy, frontend lint and build, and the relevant tests pass; the full
  suite ends with 0 failed, 0 skipped, 0 xfailed.
- Every bug fix and feature has a test that fails without it.
- `python qa-engine/agent_ownership.py --branch <branch> --base origin/main`
  passes.
- The verifier approved it.
- It is merged to `main`. Production gets it at the nightly 8 PM gated
  deploy; agents never deploy (AGENTS.md, Production and deploys).
- `.agents/PROGRESS.md` and the handoff note are updated.

## 10. Failure and stop rules

- Try at least two different approaches before reporting a blocker.
- After three failed fix attempts on the same failure, set the task to
  `blocked` with the logs and escalate to the orchestrator.
- Never skip, xfail, delete or weaken a test, check or gate to get green.
- Agents never deploy, run `migrate-production`, change secrets, delete data
  or write to the production database. Those are owner actions.

## 11. Final report

The orchestrator ends with: verdict, what changed per agent, test results,
merge status, anything left for the owner. Verified facts and inferences are
kept apart.
