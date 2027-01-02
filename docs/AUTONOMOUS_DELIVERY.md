# Autonomous software delivery — QA Intelligence Hub 2.0

**Status: proposed implementation roadmap, December 29, 2026.** The existing QA
Intelligence Hub is live. This document describes its next development phase,
not an enabled autonomous production service, a verified capability list for
the draft changes, or a change to [AGENTS.md](../AGENTS.md). All authority and
native repository protections remain in force until separately authorized.

## 1. Objective and scope

Turn an owner-authorized, synthetic business requirement into a scoped change,
independently verified tests and release evidence, a controlled deployment, and
a measured production outcome. Extend the existing Python/TypeScript engines,
GitHub Actions, Vercel and Neon; do not introduce a second orchestration platform
or silently replace the existing quality gates.

The normal path should need no manual file editing, test execution or agent
coordination from the owner. It is not permission to bypass protections,
execute arbitrary requests found in public issues, spend money, change account
settings, or mutate a production database. An explicit stop and an accurate
report are successful safety outcomes, not reasons to mark delivery green.

### Verified starting point (historical snapshot)

| Signal | Evidence at the December 29 planning review |
|---|---|
| Main and serving revision | `b4dff5c159bdb62bc4fe3538cc85f96429b5d8e0` |
| Standard CI | [run 52253561752](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/52253561752): 6,655 Pytest + 591 Vitest + 392 Chromium = 7,638/7,638 passed |
| Four additional browser projects | [run 52512972931](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/52512972931): Firefox, WebKit, Mobile Chrome and Mobile Safari each 386/386; 1,544 executions, zero flakes |
| Production smoke | [run 52471425410](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/52471425410): 12/12 passed |
| Readiness | [run 52558289286](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/52558289286): successful readiness check |

These are results at the stated revision and dates, not a promise of continuing
health or evidence for any new candidate. The additional browser runs execute
many of the same test cases on different projects and are not 1,544 additional
unique requirements. The capability catalog is not an executed-test count.
DB health and live LLM workflows have separately reported successful runs;
a workflow's green conclusion alone does not prove its measurement ran.
The planning rules review reported 14 native required checks and no mandatory
human reviewer count at the planning snapshot. This is not a review waiver:
resolve review threads, retain required checks and verify current branch and
environment rules for each release. The repository's separate exact-base/head
owner sign-off still applies.

At this baseline, rule-based helpers, local test runners, CI evidence, deployment
smoke and scheduled monitoring already exist. Existing scripted "autonomous"
runners do not generate and apply live patches or independently authorize release.
The proposed automatic-release [PR #352](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/pull/352)
is not evidence that automatic promotion is enabled or that its gates are complete.

## 2. Seven implementation phases

Every row below is a planned work package. A phase is not complete until its
acceptance checks and independently reviewed evidence are tied to the exact
tested source revision. Track claims, approved paths and dependencies in
[the task board](../.agents/TASKS.md), not in competing status lists.

| Phase | Deliverables | Acceptance gate |
|---|---|---|
| 1 — Release safety | Harden the candidate SHA gate, exact-main CI, four-browser zero-flake evidence, staging/preflight and rollback rehearsal; keep automatic promotion off during development. | Missing, pending, skipped, stale, wrong-revision or failed required evidence blocks release; negative tests prove no migration/promotion. |
| 2 — Requirement intake | Accept trusted, explicitly scoped requirements; assign immutable request ID, base SHA, acceptance criteria, evidence obligations, risk and budget class; maintain durable state. | Duplicate/replayed requests cannot create duplicate work; ambiguous or unapproved inputs stop before mutation. |
| 3 — Development orchestration | One orchestrator and specialist workers in isolated branches; provider-independent planning/coding interface, scoped patch/test runs and independent verifier. | The actual diff stays within approved ownership and scope; measured test outcomes and negative controls establish requirement coverage. A simulated adapter cannot claim live code generation. |
| 4 — PR and CI automation | Scoped bot identity, draft PR creation, CI feedback, bounded retries and independently checked integration. | All mandatory native branch protections, reviewer requirements and exact-revision gates pass; no direct writes to main or protection bypass. |
| 5 — Deployment and recovery | Isolated staging, Neon migration rehearsal, exact READY Vercel candidate, promotion, same-SHA smoke and previous-version recovery. | The actual serving revision matches the authorized candidate; rollback rehearsal restores the previous verified revision and verifies recovery. |
| 6 — Production operations | Freshness-aware uptime, smoke, DB and AI measurements; deduplicated incidents, evidence-based RCA and bounded correction proposals. | Missing/disabled/not-measured signals cannot report success or close incidents; corrections go through the same independent CI and release gates. |
| 7 — Business and production readiness | Three end-to-end pilots (below), governance/security checks, stability observation, measured business impact and final report. | Pilot evidence and mandatory release checks pass, the production revision is independently verified, and unmeasured or blocked outcomes are explicitly recorded. |

Phase 1 begins first. Phases 2–4 can develop concurrently with non-overlapping
paths; integrate prerequisites before dependents. Phase 5 may not activate until
the release and integration gates are met and the protected release owner
authorizes it. Phase 6 can extend the existing monitoring in parallel, but
production recovery authority depends on Phase 5. Phase 7 exercises the integrated
system, not the success of individual drafts.

## 3. Proposed delivery architecture and trust boundaries

GitHub Issues or another owner-authorized intake surface provides requirements.
An issue author, label or text claiming authority is insufficient by itself:
verify trusted identity, explicit scope and the applicable owner approval
against repository state. Redact logs and keep customer data, secrets and
private business material outside the public repository and model prompts.

The orchestration direction is a durable, replay-safe state machine:

```text
request -> accepted scope -> planned -> isolated implementation -> tested
        -> independent verification -> draft PR/required CI -> authorized merge
        -> exact candidate/staging rehearsal -> authorized promotion
        -> serving revision + measured smoke -> observation/report
```

A failed check moves the request to a bounded retry, rejected or blocked state.
Every external effect is keyed to a request/revision and reconciled before retry,
so a restart does not create another PR, duplicate payment or second promotion.
No agent marks its own work as independently verified.

- Orchestrator: claim exact paths, task IDs, prerequisites and ownership; assign
  the architecture/contract, backend, frontend, QA and independent review roles
  as the work requires. Independent work may proceed in parallel.
- Workers: isolated worktrees/branches; no main writes, credentials or unrelated
  changes. Use deterministic, hermetic tests and a read-only review of the diff
  before integration; generated catalog output has exclusive, generated ownership.
- Runner: validate requested repository, branch, base SHA, allowed files,
  task limits, approved commands and workspace boundary. Do not execute arbitrary
  issue/model shell text or let a subprocess inherit production credentials.
- Independent verifier: validate acceptance criteria, real execution artifacts,
  exact source, ownership, negative paths and all required structured evidence.
  A generated summary or plausible model result is not a measured pass.
- Integrator: create scoped draft PRs and handle dependency order. Protected
  branch and environment rules remain authoritative.

Proposed implementation locations include `qa-engine/delivery/`,
`.github/workflows/requirement-delivery.yml`, the existing release gate and
production workflows, with dedicated test cases. Exact interfaces and supported
capabilities must be documented from merged implementation, not assumed here.

## 4. Release and production evidence contract

A candidate record should identify the requirement, exact Git SHA/tree, CI run
and check identities, artifact digests and times, applicable security/performance/
AI checks, test totals and outcomes, four-browser executions and flake count,
staging and migration rehearsal outcomes, target deployment and previous healthy
deployment identifiers. After release, bind actual serving SHA and safe smoke
results. A deployment marked READY does not prove that its production alias
serves that revision.

Use an explicit state for each required measurement:

- **PASS**: actually measured, fresh, applicable and tied to the candidate/source.
- **FAIL**: measured failure (including a flake when zero flakes are required).
- **NOT_MEASURED**: measurement missing, disabled, skipped, unavailable,
  incomplete, stale, or not valid for the expected revision.

A mandatory FAIL or NOT_MEASURED blocks promotion. Record explicit rationale for
non-applicable checks; never use a skipped required check as success. A same
revision result from a prior schedule can support investigation, but the release
gate requires current, explicitly candidate-bound evidence with a defined
freshness policy. Recheck the authorized current main and immutable READY build
immediately before migration and again before promotion; serialize promotions
and abort on drift. Do not promote a stale candidate while another release wins.

Require additive/backward-compatible migrations; rehearse them on isolated
synthetic data. Application rollback restores the previous deployment, not a
destructive database downgrade. Verify the restored exact revision with smoke
checks and report if recovery fails. See [DEPLOYMENT.md](DEPLOYMENT.md).

Keep production monitoring read-only; booking/payment, destructive, negative,
load and fault-injection tests belong in isolated CI/staging. Production safe
smoke and specifically documented non-mutating rejection checks are the only
permitted release probes, per existing production safety policy.

## 5. Business pilots and production-readiness criteria

### A — Payment retry business requirement

On a synthetic airline booking, simulate a payment whose transaction commits
but the acknowledgment is lost. Repeat the same operation/idempotency key and
exercise duplicate concurrent retry behavior in an isolated test database.
Verify persisted identity and status, exactly one charge/payment ledger record,
the expected amount and the correct booking relationship. A wrong ledger,
duplicate charge, or unprovable outcome is a failure or insufficient evidence,
not green merely because the HTTP status or test count looks good. Exercise
requirement -> implementation/test enhancement -> reviewed candidate ->
authorized delivery, without any real financial transaction. Baseline
idempotency features may already exist; this pilot is evidence of behavior and
workflow, not a claim that a production payment bug has been fixed.

### B — Failed regression and recovery

Create a deliberately failing candidate in an isolated branch/environment.
Prove the required tests report the actual failed assertion and no production
migration or promotion is called. Also reject missing, skipped, stale,
wrong-SHA and zero-execution evidence. A bounded correction uses a new candidate
SHA and full independently verified evidence; the original failure remains in
history. Never weaken an assertion or required check to get green.

### C — Failed deployment and rollback rehearsal

In staging or a verified isolated test double first, rehearse exact candidate
promotion and deliberately fail the release smoke. Assert restoration of the
previous known healthy deployment, matching serving SHA and successful recovery
smoke. Record elapsed recovery time and failed steps. A failed rollback alerts
and stops; never retry indefinitely or perform an automatic DB downgrade.
Only an authorized production release may invoke the real provider. A mock
rehearsal alone is not evidence of live enterprise disaster recovery.

### Final acceptance

- 100% of mandatory candidate tests and checks pass, zero required test failures,
  skips or flakes, and no critical/high findings under the release policy.
- Requirement-to-evidence traceability; scoped credentials and access,
  protected changes, no secrets or real customer data exposed.
- Repeatable runs, bounded time/retries/cost; failure and recovery evidence,
  measured elapsed recovery time, no uncontrolled production mutation.
- Record manual-baseline vs automated elapsed delivery time, actual human
  interventions and defects detected, using comparable scenario/inputs and
  environment. Report unavailable measurements instead of invented savings.
- Verify measured stable operation and alert recovery through a 24–48-hour
  observation window; record the actual period, incidents and limitations.

The final report must name merged PRs and exact tested/serving revisions,
deployment identity, CI runs, separate unique tests vs browser executions,
pilot results, observed cost, manual interventions, blocked/unverified items
and any owner action required. Production-grade controls demonstrated against
synthetic scenarios are not enterprise certification, regulatory conformance,
real customer integration or validated production load.

## 6. Owner-only configuration and operating controls

Configuration is not performed by this document. Keep automation disabled until
staging, acceptance gates and authorization are complete:

1. A repository-scoped GitHub App installation identity, with minimum necessary
   permissions for the authorized PR/feature-branch operations and checks;
   no broad personal token or admin permission. Trusted job and untrusted code
   runner are separate, pinned and least-privilege.
2. Isolated CI/staging with synthetic data and no production keys. Prefer
   existing disposable infrastructure; no new paid resources without approval.
3. Protected production-release credentials restricted to the approved main
   workflow and verified candidate. A proposed `AUTO_RELEASE_ENABLED` control
   remains off until the owner activates it. Preserve native reviewers and
   approvals; inability to obtain authorization is a blocker, not a workaround.
4. Explicitly approved model provider spend ceiling and runtime/retry limits
   before paid calls; offline deterministic mode is used for hermetic tests.
   Subscription access does not prove an API credit balance.
5. Emergency stop: disable automatic release, pause new delivery jobs,
   revoke/rotate only explicitly authorized scoped credentials, and reconcile
   outstanding effects. Restore prior code only under existing release policy;
   retain the evidence and do not perform a destructive schema rollback.

Current approval requirements are defined by [AGENTS.md](../AGENTS.md),
[Multi-agent rules](MULTI_AGENT_RULES.md) and protected branch/environment
settings. A proposed low-risk authorization policy is not active merely because
it is written in a plan. Configuration, unexpected scope, high-risk security/
auth/data changes, new spend and required platform approvals are explicit
exceptions to hands-off delivery.

See [ROADMAP.md](ROADMAP.md), [AI_WORKFLOW.md](AI_WORKFLOW.md),
[ARCHITECTURE.md](ARCHITECTURE.md), [DEPLOYMENT.md](DEPLOYMENT.md) and
[ALERTING.md](ALERTING.md) for current operating instructions and cross-links.


## 7. Candidate implementation boundary

The development candidate adds trusted owner intake and deterministic dry-run,
metered provider and draft-publisher adapters exercised with fake transports,
exact candidate CI/rollback controls, monitoring evidence handling, and the
synthetic payment retry test. These are not a deployed autonomous service.
The live candidate workflow deliberately blocks before any paid proposal or
write-token issuance until a genuinely independent acceptance test source,
authenticated verifier evidence, and a verified isolated sandbox exist.
An advisory green result does not authorize publication. An approved execution
envelope and durable one-use spend reservation must bind the requirement,
paths, independent test source, image, model and budget before live activation.
The tested canonical execution envelope and one-use reservation state are pure
validation; they grant no standalone spend or replay authorization. The tested
reservation adapter targets a dedicated lightweight
`refs/tags/autosdlc-claims/` namespace, not releases or application branches.
Before activation the owner must protect the namespace from update/deletion
and wire a separately privileged pre-spend claim job whose receipt is verified
before provider execution and publication; no
claim tag is created by offline tests. Candidate CI uses only per-run synthetic
PostgreSQL service credentials; no existing repository secrets are passed to
candidate tests.

The production gate additionally requires genuine fresh, exact-SHA staging
evidence. The mocked rehearsal is a regression test only, and the unconfigured
real staging job fails closed. No actual staging project, paid provider run,
autonomous PR creation or production rollback is claimed. Completion requires
the live isolated pilots, owner-configured protected credentials and the measured
acceptance and observation window in section 5.

## 8. Confirmed-domain handoff to a no-spend external worker

The Domain Router suggests a primary and secondary domain from synthetic
requirement text. A confirmed or overridden decision is bound to the exact
normalized problem statement and current routing policy by a deterministic
receipt. A public demo session can obtain a receipt, but it cannot submit a
trusted requirement, invoke development or write to GitHub. The receipt is not
an identity assertion, an authorization, or a digital signature.

For the owner-operated, no-metered-AI path:

1. The repository owner provides the synthetic requirement (problem, proposed
   behavior, testable acceptance criteria and explicit risk statement), reviews
   the domain suggestion, and confirms or overrides it. The exact problem
   statement and receipt can be copied from the UI.
2. The trusted owner creates or authorizes the owner-authored feature request,
   approves the exact current main revision and eligible source/test paths,
   then dispatches the read-only `external-plan` workflow mode with the receipt. The trusted job emits bounded
   `EXTERNAL_PLAN_JSON:` metadata containing the exact plan digest.
   The scope must map to selected domains, with exact eligible business router,
   schema, non-model domain pack, UI and test paths. A path match is a
   prefilter, not a guarantee that its diff is low-risk. Auth, payments,
   financial controls, privacy, DB schemas/migrations, credentials, security,
   deployment and shared configuration are not automatically authorized.
   Ambiguous or protected changes stop
   for explicit scope/risk review; the original narrower pilot and paid-provider
   authorization policies remain separate.
3. The owner-authorized `external-task` dispatch binds the approved planning
   digest to the same fresh issue, exact base, receipt, and paths. It produces
   the immutable `requirement-delivery-task` artifact and a bounded
   `EXTERNAL_TASK_PACKET_JSON:` log marker. The packet contains routing,
   exact paths, engineering roles, stable task IDs, deterministic feature
   branches and digests, but no issue prose, tokens, or authority to publish.
4. A trusted external subscription-backed coding worker (such as the owner's
   Dot/Codex workflow) can consume the packet without a paid model API call.
   It independently fetches the owner issue and current main, recomputes the
   packet and verifies exact equality before claiming work. A public issue
   comment, label, receipt, log or artifact alone cannot authorize code changes.
   An already existing task branch must be reconciled, not blindly recreated;
   a changed base or requirement invalidates the original authorization.
5. The worker assigns disjoint isolated branches by the packet's engineering
   roles, implements in approved paths, and runs focused local validation.
   A separate verifier checks the actual diff, acceptance evidence and exact
   revision. Combine nonconflicting changes into a draft PR, regenerate derived
   files only from trusted generation commands, and run required native CI.
   No branch may bypass review, skip mandatory tests or write directly to main.
6. The existing separately authorized release workflow handles the exact
   verified main candidate, isolated staging, smoke, rollback and production
   observation. A green PR or external-task packet cannot enable promotion.

The external worker's availability and authenticated pickup are operational
prerequisites, not a hidden repository model API. The native workflow is
read-only, the metered candidate/publisher remain disabled, and the public
demo never receives GitHub write credentials. Without an independently
verified worker and owner scope, report a blocked task rather than pretend
code was generated. A real business requirement, candidate publication,
full native gates, staging rollback and production verification must still
be exercised to prove the complete requirement-to-production path.

## 9. Analysis, frozen tests and traceability gate (offline building blocks)

Three pure modules in `qa-engine/delivery/`. They call no model and no network,
and they grant no authority: a clean result is evidence for a later step, never
an approval to merge or release. Nothing here is wired to a workflow.

- `analysis.py`: turns an accepted requirement into criteria IDs (AC1...),
  scenarios and a risk tier. Tier 0 routine docs, 1 low-risk UI/tests/domain
  code, 2 owner approval (auth, payments, security, personal data, database,
  cost, workflows, gates, governance, dependencies, unknown paths, unclear
  criteria, diff over 400 lines), 3 never automatic (secrets). The highest tier
  wins and an unknown input goes up. Issue text cannot lower a tier.
- `frozen_tests.py`: binds test file bytes to one analysis digest before
  development, and rejects a developer diff that edits a frozen test, leaves the
  approved paths or touches a tier 2 path.
- `trace_record.py`: a gate that lists every blocker: a criterion without a
  passing test, skipped or unrun tests, tests bound to another analysis, roles
  that are not separate, a review that is missing, not independent or for
  another head SHA, a tier that rose after development, and tier 2 without
  owner approval of the exact head SHA.

The 400-line limit is a starting value to tune with pilot data.
