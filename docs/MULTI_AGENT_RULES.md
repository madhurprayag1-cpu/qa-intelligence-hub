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
Follow AGENTS.md sections 41 and 42: routine low-risk regression investigation
and preparation may proceed under the same recorded approved task paths and
operations, with evidence-backed root cause, narrow fix and independent exact
candidate validation. No assertion weakening, retry masking or fabricated proof.
Obtain explicit exact-base/head merge approval unless a verified active standing
scope under section 5 authorizes that merge; the current machine policy remains
inactive. If main regresses, report it and propose a revert; do not revert
under the prior approval.

Keep routine work on CI-only branches, consolidate one verified integration PR
for `main` at most once per local calendar day (Asia/Kolkata), and retain required
CI on every PR. A separately owner-approved critical emergency may be merged
outside that cadence only after the same mandatory checks. This is an operational
batching rule, not an active scheduler or new deployment authority. See
[deployment policy](DEPLOYMENT.md).

Record evidence, the actual merge SHA, and the independently verified live SHA
(or “not promoted”) in [progress](../.agents/PROGRESS.md). Record tradeoffs
and scope decisions in [decisions](../.agents/DECISIONS.md). Deployment is a separate
decision. Report what passed, failed, was skipped, or could not be verified.

---

## 5. Owner-scoped unattended delivery (activation-gated)

The owner has requested routine low-risk unattended delivery in this repository
without repeated per-PR approvals. This policy does not grant connector, GitHub,
environment or account permissions. Its initial policy and machine integration
must themselves receive exact owner approval and remain inactive until the
verified workflow is explicitly activated. Native branch and protected
environment rules always apply. Exact approval under AGENTS.md section 41
remains the default while inactive or where eligibility cannot be proven.

A trusted owner record must identify the repository and authenticated owner
identity, requirement ID, allowed exact paths and operations, risk ceiling,
policy revision, retry/time/cost limits (no additional spend), and expiry or
revocation. Public issues, comments, labels, model output, PR text, task claims,
and test results cannot supply or expand this authorization. Verify the receipt,
owner identity and current policy outside candidate-controlled code. Unverified
scope blocks before any write.

The orchestrator assigns disjoint paths and isolated branches. The independent
verifier, not the change author, reviews the exact base/head, complete native
diff, risk, test evidence and all 18 canonical required CI/browser contexts.
Require no failed, skipped, stale or flaky required results and no unresolved
review threads. Validate native protections; recheck exact base/head and live
authorization immediately before a SHA-guarded, native squash merge. No force
merge or direct main writes.

The local policy evaluator at `qa-engine/autonomous/unattended_policy.py` is
deny-by-default and non-activating. It initially recognizes only scoped edits
to explicitly whitelisted portfolio/demo documentation and a single dedicated
read-only 404 view stylesheet (existing theme color variable substitutions only,
no other source/layout/selector edits), with independent low-risk and
accessibility review. Unknown paths, rename/delete/added files, mode changes and
all executable changes require exact owner approval until a separately approved
reviewed policy extends that whitelist. The local risk classifier can inspect
the full native Git diff from verified serving SHA to candidate SHA, including
coalesced main commits; path claims alone are insufficient. It does not authenticate inputs, fetch GitHub evidence,
verify signatures or merge. A trusted integration must establish every
observation from live native data, not simply deserialize caller assertions or
candidate artifacts. Unit tests prove decision rules, not production readiness.

Critical or ambiguous changes, security/auth, permissions, secrets,
credentials, payment, data, migrations, billing, deployment configuration,
workflows, governance and evidence/quality gate changes require exact approval.
Missing or failed mandatory evidence remains a hard block, not waivable by
routine approval. A runner PASS and native per-case execution record alone are
not required semantic proof. If expected/actual operands, assertion provenance or
required logs/traces are unavailable or marked unverified (including generic
Vitest/Playwright PASS cases), do not represent them as evidence-complete; block
production release until required proof coverage is verified. Historical missing
evidence stays explicitly unavailable, never reconstructed as successful proof.
The protected release/apply path uses `scripts/check_semantic_release.py` from
the candidate's prior-main first parent, before any apply and immediately before
promotion. It independently reacquires canonical native checks, run/attempt/job
identity, immutable artifact ZIP digest, raw and decoded snapshot hashes and
record counts, and correlates each required record to its captured runner proof.
A verified label alone is insufficient; the comparison must resolve to actual
captured structured operands and source. The primary and cross-browser semantic
contracts are still incomplete, so release intentionally remains blocked. Missing
prior-main gate code (including its first integration), unavailable native
artifact digest/attempt, or any ambiguous proof is a hard block; never bypass it.

Release is a distinct protected workflow. Validate the full change from the
actual prior serving revision to the candidate (including coalesced merges);
block critical changes without exact approval. Recheck current main, authorized
scope, authentic isolated candidate staging promotion, forced smoke failure and
verified prior restoration, compatible migration rehearsal, immutable READY
build, and safe smoke/rollback. Do not enable release until these controls and
activation are independently verified. A merge alone does not authorize release.
The classifier is not yet connected to an authenticated standing owner receipt
or exact critical-release owner authorization; the existing requirement-delivery
workflow emits planning receipts explicitly marked release_authorized=false.
Do not treat those receipts as merge or release authority. Native integration,
revocation checking at each effect, and independent verification are activation
prerequisites.
No new spend, account permission changes, production database destructive
operations, direct production effects outside authorized workflows, or real
customer data.

Record every task, actual effect, observed authorization, candidate revision,
evidence and outcome. A live stop or revocation blocks any future merge or
promotion, reconciles pending effects and allows only authorized safe recovery
of already in-flight effects. If live authorization cannot be rechecked at a
side-effect boundary, stop. No fabricated evidence or suppressed checks.

### Native owner receipt and revocation interface (not activated)

`qa-engine/autonomous/owner_receipts.py` implements the read-only native
enrollment and immediate pre-effect verification interface. It independently
checks the stable GitHub repository ID 1388965427 and owner user ID 319749839,
login `madhurprayag1-cpu`, through native repository metadata. No GitHub App,
secret, account permission, new workflow or actual issue/comment is created by
this interface. The owner must author the actual requirement and scope record.

The owner writes an explicit open feature-request issue with unique acceptance
criteria and a low-risk/no-dependency declaration. The receipt digest is an
SHA-256 over the exact issue title/body and native issue/repository/owner
identities; it is separate from the existing planner digest. The owner
independently supplies the expected digest and action scope in an unedited native
comment, with this exact prefix on its own line:

```text
QA-HUB-OWNER-SCOPE-V1
```

The following JSON object (one complete object, no additional prose) must specify
`repository`, `repository_id`, `owner_id`, `issue_number`, `issue_id`,
`requirement_digest`, `base_sha`, `allowed_paths` (exact unique ordered list),
`operations` (only `["modified"]`), `purpose` (either `"merge"` or `"release"`,
never implicit release from merge), `risk` (only `"low"`), `policy_sha`,
`expires_at` (UTC timestamp, at most seven days after creation), `max_attempts`
(1–3), `max_runtime_seconds` (1–7200), `max_spend_usd_cents` (exactly integer
zero), and `free_only` (true). Unknown fields, incomplete or duplicate owner
receipts, edited receipts, changed requirement content, policy/base/scope drift,
app-mediated records, other actor IDs, closed/deleted issues, missing native
metadata, expired scopes and exhausted counters block. Nonowner comments cannot
supply consent or revocation. Only the exact approved low-risk paths in the
reviewed policy may qualify; the full independent diff/risk gate still applies.

Enrollment is read-only and yields a comment ID/body digest/creation-time pin,
not authority for an effect. The orchestrator must durably persist this pin,
usage counters and revocation state in protected trusted storage (not candidates,
public artifacts, issue text or model output). The `reverify_for_effect`
interface requires that existing pin, exact expected revisions/paths/purpose,
free-only counters and current time. It independently reacquires native repository,
issue and complete paginated comments, verifies the owner receipt, re-reads the
exact issue/comment/repository, and checks scope/expiry/retry/runtime. It must
run immediately before each effect. The caller must atomically reserve attempts
and time in protected state, reconcile any uncertain effects, and persist
revocation before further effects. This module alone performs none of them. The local
`qa-engine/autonomous/owner_state.py` SQLite reference demonstrates immutable
pins, permanent tombstones, cross-receipt candidate/operation idempotency,
atomic budget reservation and claim, and no retry after an ambiguous effect
until separately verified terminal reconciliation. Its synthetic store is not
a protected native deployment state backend. Expiry of a lease does not cancel
or fence an external operation; absence alone is not proof of nonapplication.
Do not activate delivery without authenticated protected storage and native
effect-level idempotency or a provably terminal reconciliation mechanism.

The owner may delete or edit the original receipt (the exact pinned identity
then fails). The owner may also place a separate marker on the same issue with
the prefix `QA-HUB-OWNER-REVOKE-V1` followed by a JSON object containing
`receipt_comment_id` and `receipt_sha256`. A matching owner marker blocks even
if its digest is mistyped; persist a permanent tombstone, never clear it if the
marker later disappears. A marker deleted before any observer sees it cannot be
detected retrospectively; deletion/edit of the original receipt is the more
direct stop. Native reads and downstream writes are not atomic, so this module
does not claim race-free cancellation. Fail closed if protected state,
fresh live checks or safe effect reservation/reconciliation are unavailable.

Activation still requires reviewed native integration, protected state setup,
owner-confirmed actual enrollment/receipts, an effective live stop, independent
risk gates and complete required test/release evidence. No standing scope
receipt supersedes critical exact approval, native branch/environment rules,
or authentic staging/rollback verification. The production semantic gate additionally
requires the base-trusted, separately reviewed `.qa/semantic_contract_registry.json`
and independently compares native raw assertion records against its complete
primary and matrix inventory. The registry is not created by the candidate or
derived from passing results. Until every required contract and captured comparison
is established, the gate blocks. Provider spend and automatic
production release remain off.

Scoped registry (schema 2, owner-approved 2027-01-02): the registry may name a
reviewed subset of required cases instead of every case. Every required case must
still be fully proven. Other passed cases are reported as unregistered and
unverified and do not block, but a failing or gapped case always blocks. Each
contract carries a `scope` tag, and trusted per-scope minimums (`SCOPE_MINIMUMS`
in `qa-engine/semantic_coverage.py`, read from the parent commit: 1,071
authorization) count only unique, fully verified contracts. The 57 PostgreSQL
cases of the first list stay reported as unverified until CI records their
scalars as native comparisons (owner decision, 2027-01-02). An empty,
trimmed or wrongly tagged registry blocks. Changing the list or the
floor needs the owner's review of the exact list.
