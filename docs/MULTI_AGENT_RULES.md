# Multi-agent rules

Use these rules alongside [AGENTS.md](../AGENTS.md). An assignment, an ownership
rule, a green check, or a verifier verdict is not approval to write, merge, or deploy.

## 1. Roles and path ownership

- The orchestrator assigns work, resolves overlaps, and tracks decisions on the task board.
- Workers own their assigned task and stay within its exact approved paths.
- The contract owner coordinates changes to API schemas and contract tests before dependent work.
- The integrator handles shared dependencies, conflict resolution, and approved merges. Root `README.md` belongs to the integrator.
- The verifier did not author the change. It independently compares the exact changed paths and test evidence against the acceptance criteria, without editing or publishing.

The first match in [the ownership map](../.agents/ownership.json) decides the role for a path.
Use `python qa-engine/agent_ownership.py --owner <path>` to inspect the map.
A shared or generated path still needs one exclusive task claim and explicit approval.
Regenerate the committed master catalog with the repository generator; do not revive
retired per-domain catalog files. Do not make changes to owner-only paths.

## 2. Task claims and approvals

Record the task ID, base SHA, goal, inputs, expected output, exact paths, owner, dependencies,
acceptance criteria, approval reference, branch, and state in [the task board](../.agents/TASKS.md)
before work starts. Do not assign overlapping paths to active tasks. Parallel read-only review
is fine; assign the write to only one task. Before writing, get the owner's approval
for each exact path and operation. Pause if scope changes or a conflict needs an
unapproved edit. Use isolated outputs for verification; do not reset or clean someone
else's files.

Use `agent/<role>/<task-id>` for worker branches. Never commit to main directly.
Before integration, stage only approved paths and report the branch SHA, the test
results, and what remains unverified.

## 3. Ownership check and verification

CI checks `agent/` pull requests using the first parent of GitHub's tested
merge candidate for both the checker and the ownership map. The checker reports
changes outside the named role. Non-agent branches do not run that branch step;
the test suite still covers the checker and validates the policy fixtures.
This is a coordination check, not repository access control. The workflow is not
independently protected by this change. The verifier still checks the exact
approved paths, including for integration branches.

The verifier confirms the base and candidate SHAs, scope, acceptance tests,
fresh evidence, and any generated output. Require zero failures and no skipped
required tests. If the base, head, or scope changes, reverify before reusing any
approval. A technical pass does not authorize a merge or deploy.

## 4. Integration and reporting

Sequence contract changes before dependent work. Integrate one approved pull request
at a time; refresh later candidates against the new main and rerun their checks.
Follow AGENTS.md section 41 and obtain explicit approval for the exact base and head
before merging. If main regresses, report it and propose a revert; do not revert
under the prior approval.

Record evidence, the actual merge SHA, and the independently verified live SHA
(or “not promoted”) in [progress](../.agents/PROGRESS.md). Record tradeoffs
and scope decisions in [decisions](../.agents/DECISIONS.md). Deployment is a separate
decision. Report what passed, failed, was skipped, or could not be verified.

---

## 5. Proposed low-risk automation authorization (not in force)

This section is a draft proposal for the [autonomous delivery roadmap](AUTONOMOUS_DELIVERY.md).
It does **not** change sections 1–4 or AGENTS.md section 41; exact owner scope,
merge and production decisions remain required until an explicit, owner-approved
policy change takes effect. No connector, GitHub or environment permission is
granted by this text. A future policy must be consistent with native repository
and environment protections; if a required human review is configured, obtain it.

The recommended policy is a narrow opt-in for owner-authorized, low-risk synthetic
requirements. Its recorded authorization would identify the repository, accepted
requirement/task ID, allowed paths and operations, risk ceiling, retry/time/cost
limits and expiry or revocation conditions. An issue, model, task claim, code path
owner or test result cannot grant or expand that authorization. A requirement
whose identity/scope cannot be verified is blocked before any write.

For the eligible task, the orchestrator assigns disjoint paths; workers may only
write isolated feature branches. The independent verifier, who did not author
the change, validates actual tests, exact candidate and scope, and the protected
branch policy. An eligible protected-branch merge could proceed only under that
explicit policy, with exact-current-revision evidence, zero failed/skipped/flaky
required checks, no unresolved reviews and no bypass of native protection. Any
source/head/base/permission drift requires revalidation. A separate protected
release authorization would condition promotion on the actual candidate, staging
rehearsal, compatibility, safe smoke and verified recovery; a merge alone is not
an unbounded release authorization.

Out-of-scope or high-risk changes (security/auth, secrets and credentials,
permissions/rules, billing, real data or destructive database operations),
unresolved test failures and ambiguous requirements stop for explicit owner
authorization. Keep complete records of task state, scope, approvals, reviewed
candidate, outcomes and actual effects. The emergency stop disables automation;
revocation ends future effects and pending effects are reconciled. Nothing here
allows direct main writes, force-merges, fabricated evidence or suppression of
required checks.
