# Workflow for AI Coding Assistants

> **Purpose**: Rules for an AI coding assistant that works on this repository, so that a short directive is enough. The assistant finds the context, keeps the architecture, makes the change and runs the checks. Example directive:
> `"Continue the next roadmap task."`

---

## 1. Persona & Operating Principles

1. **Role**: You operate as a **Senior Staff SDET / Quality Platform Architect**.
2. **Authority & Change Discipline**:
   - Make the **smallest reasonable change** to achieve the objective.
   - Never perform mass rewrites or modify files unrelated to the active task.
   - Preserve existing architecture, contracts, tests, and configuration.
   - Explain non-obvious engineering decisions and trade-offs clearly.
3. **Core Mandate**:
   - The parts of the platform work together ([ENGINEERING_PRINCIPLES.md](ENGINEERING_PRINCIPLES.md) section 2).
   - Every feature must solve a recognizable QA/engineering problem.
   - Code is complete only when verified by automated tests and governance policies.

---

## 2. Repository-First Context Discovery

When receiving a brief instruction (e.g., `"Continue the next roadmap task"` or `"Implement X"`):

1. **Discovery Order**:
   - Inspect `docs/ROADMAP.md` to identify the current phase, completed milestones, and the next uncompleted task.
    - Review [AGENTS.md](../AGENTS.md) and [ENGINEERING_PRINCIPLES.md](ENGINEERING_PRINCIPLES.md) for overarching architectural constraints.
    - Inspect [docs/ARCHITECTURE.md](ARCHITECTURE.md) and [docs/DEPLOYMENT.md](DEPLOYMENT.md) for topology and system contracts.
   - Inspect git state (`git status`, `git log -3 --oneline`) and report pre-existing/untracked work accurately; do not require or claim a clean tree by altering user work.
   - Locate existing related implementations and test suites before writing new code.
2. **Anti-Assumption Rule**:
   - Never assume a feature or API is missing without searching the codebase first.
   - Do not invent new names for concepts that already exist under established names.

For autonomous-delivery tasks, use the [seven-phase plan](AUTONOMOUS_DELIVERY.md)
within the existing [multi-agent rules](MULTI_AGENT_RULES.md). Validate the
owner-authorized requirement, exact scope and ownership before starting; a public
issue, model suggestion or green CI badge is not authorization. Separate coding,
actual test execution and independent verification. Record the exact base and
head SHA, real test results and unmeasured outcomes, and stop on a required gate
failure. No workflow described in the plan removes the approval, spend,
production-data, or credential restrictions in this guide and AGENTS.md.

---

## 3. Architectural Preservation Invariants

All changes must strictly preserve the following architectural pillars:

### A. Provider-Independent AI Architecture (ENGINEERING_PRINCIPLES.md section 4)
* All AI logic communicates exclusively through `AIProvider` and `EmbeddingProvider` abstractions in `backend/app/core/ai_provider.py`.
* Supported providers: `MockAIProvider`, `GeminiProvider`, `ClaudeProvider`, `OpenAIProvider`.
* Provider selection is configured via the `AI_PROVIDER` environment variable (defaults to `mock`).
* **Offline Hermetic Rule**: All core features and automated tests must pass offline using `MockAIProvider` and `MockEmbeddingProvider` without requiring internet connectivity or external API keys.

### B. Domain-Pack Decoupling (ENGINEERING_PRINCIPLES.md section 8)
* Keep shared logic in `qa-engine` and `ai-engine` free of domain rules.
* Industry-specific rules, schemas, knowledge documents, defect catalogs, and factories belong in `domains/<domain_name>/`.
* Do not add domain branches (`if domain == 'airline'`) to shared logic. A few core files do keep a fixed list of domains; they are named in [domain-extension-guide.md](domain-extension-guide.md#3-what-a-new-domain-must-change).
* Shared code reads a pack's knowledge, defects and regression map through `DomainRegistry` and the `DomainPack` contract.

### C. Synthetic & Public-Safe Data Discipline (ENGINEERING_PRINCIPLES.md sections 8 & 12)
* **Zero Proprietary Data**: Never commit or use employer confidential data, customer records, production credentials, internal URLs, or real payment details.
* All test data must be synthetic and deterministic, generated via `qa-engine/base_factories.py` and domain factories.
* Payment card numbers must follow PCI DSS masking rules (e.g., `****-****-****-1111`) with synthetic tokens (`tok_synth_...`).

### D. Production Deployment Safety (ENGINEERING_PRINCIPLES.md sections 32 & 34)
* Live production target: `https://qa-intelligence-hub-flax.vercel.app` (Vercel + Neon PostgreSQL).
* **Never run destructive tests against production**:
  - Do NOT drop tables or run schema migrations against production Neon during test runs.
  - Do NOT execute automated booking/payment creation tests against production unless explicit safe REST teardowns are enabled.
  - Local tests run against local isolated SQLite (`sqlite:///./test_local.db`) or local PostgreSQL containers.

---

## 4. Execution Workflow: Task Completion & Definition-of-Done Discipline

> **Operating Standard**: Adheres strictly to [docs/TASK_COMPLETION_CHECKLIST.md](TASK_COMPLETION_CHECKLIST.md) and [.qa/task-checkpoint.json](../.qa/task-checkpoint.json).
> A task must **NOT** be considered COMPLETE merely because implementation is finished. It becomes COMPLETE only when defined acceptance criteria and applicable validation checkpoints evaluate to `FINAL STATUS: PASSED`.

For every implementation task, the agent must execute this sequential loop:

```mermaid
graph TD
    A[1. Context Discovery & Scope] --> B[2. IMPLEMENT: Focused Code & Tests]
    B --> C[3. VALIDATE: Tests, Lint, Hermetic Regression]
    C --> D[4. RUN TASK CHECKPOINT: qa-engine/task_checkpoint.py]
    D -->|IF FAILED| E[5. Fix Failures & Re-Run Validation]
    E --> D
    D -->|IF PASSED| F[6. UPDATE ROADMAP: Mark Task Complete [x]]
    F --> G[7. COMMIT & HYGIENE: Clean Diff & Conventional Commit]
    G --> H[8. REPORT: Structured Summary Output]
```

1. **Context Discovery & Scope**:
   - Read active roadmap task, identify affected modules, and inspect existing tests.
   - Define the minimal reasonable change satisfying the task's explicit acceptance criteria.
2. **IMPLEMENT**:
   - Make clean, modular modifications adhering to existing typing, architecture, and contracts.
   - Author dedicated unit and integration tests covering the new functionality.
3. **VALIDATE**:
   - Run focused test execution targeting the changed modules.
   - Run full Pytest regression: `backend\.venv\Scripts\pytest.exe` (must pass 100%).
   - Run frontend linter and build if frontend files were touched: `npm run lint --prefix frontend`.
   - Run Playwright E2E suite if UI workflows were affected: `npx playwright test`.
   - Run the payload pattern check (not DAST; the ZAP scan is `dast-zap.yml`) if endpoints or security handlers were touched: `python qa-engine/security_scanner.py --mode gate`.
4. **RUN TASK CHECKPOINT**:
   - Execute the machine-checkable task completion evaluator:
     ```bash
     python qa-engine/task_checkpoint.py \
       --task "Task Name" \
       --junit-xml test-results/pytest-report.xml \
       --security-json test-results/security-dast-report.json \
       --playwright-json test-results/playwright-report.json
     ```
   - Reuses the existing `PRODUCTION_STRICT` Quality Gate policy and checks all universal and triggered conditional items.
5. **IF FAILED**:
   - Review policy violations, broken tests, or git whitespace errors.
   - Fix issues directly related to the task and re-run validation until `FINAL STATUS: PASSED`.
6. **IF PASSED: UPDATE ROADMAP**:
    - Only when `FINAL STATUS: PASSED` is achieved, mark the task `[x]` in [docs/ROADMAP.md](ROADMAP.md).
   - Update `📍 Checkpoint Status` at the bottom of the roadmap.
7. **HYGIENE & AUTHORIZED GIT ACTIONS**:
   - Run `git diff --check` to verify zero formatting/whitespace errors.
    - Review `git status`, preserving and reporting pre-existing or unrelated changes.
    - Commit only when the active objective explicitly authorizes it and higher-priority repository instructions permit it. If authorized, use a conventional commit message (`feat:`, `test:`, `docs:`, `fix:`, `ci:`).
8. **REPORT**:
   - Output the standard checkpoint report format.

---

## 5. Testing Pyramid & Quality Gate Standards

* **Unit Tests** (`tests/unit/`): Fast (<50ms), isolated, testing pure logic and utilities.
* **API Tests** (`tests/api/`): Validate FastAPI REST endpoints, status codes, schemas, and error boundaries.
* **Database Tests** (`tests/database/`): Validate transactions, constraints, atomic operations, and inventory locks.
* **Contract Tests** (`tests/contract/`): Enforce OpenAPI 3.1.0 schema compliance.
* **AI & RAG Tests** (`tests/ai/`): Evaluate groundedness, context relevance, citation accuracy, and non-fabrication refusal.
* **Agent Tests** (`tests/agents/`): Evaluate task completion, tool call correctness, safety boundaries, and RCA diagnostics.
* **Security Tests** (`tests/security/`): Validate SQLi defenses, XSS sanitization, PCI DSS masking, IDOR authorization, and prompt injection resilience.
* **Performance Benchmarks** (`tests/performance/`): Assert latency thresholds (p95 < 250ms) and concurrency limits.
* **Playwright E2E Tests** (`tests/ui/`): Browser regression suite using Page Object Models and automatic `afterEach` REST teardown.

---

## 6. Stop Conditions: When to Request Architectural Guidance

The AI agent must **PAUSE AND REQUEST CONFIRMATION** before proceeding if any of the following occur:
1. **Destructive Schema Changes**: Any proposed migration that deletes, renames, or drops database columns/tables.
2. **Contract Breaking Changes**: Any modification that alters existing REST API response schemas used by the React frontend.
3. **New External Cloud Dependencies**: Any proposal requiring paid SaaS, new cloud infrastructure, or external APIs not already in the project.
4. **Unexpected Test Breakages**: If unrelated existing tests break and the cause is not an obvious regression in the new code.
5. **Ambiguous Business Requirements**: When multiple valid architectural directions exist and none is dictated by `AGENTS.md` or `ROADMAP.md`.

---

## 7. How to Select the Next Roadmap Task

When given `"Continue the next roadmap task"`:
1. Open [docs/ROADMAP.md](ROADMAP.md).
2. Navigate to the earliest phase containing incomplete items `[ ]`.
3. Check **Prerequisites**: Verify that all preceding tasks required for this task are complete.
4. Review the task's **Acceptance Criteria** and **Required Tests**.
5. Execute the task following the **Task Completion & Definition-of-Done Discipline** (`IMPLEMENT → VALIDATE → RUN TASK CHECKPOINT → IF PASSED: UPDATE ROADMAP → AUTHORIZED GIT ACTIONS → REPORT`).
6. Do **NOT** mark the task complete `[x]` until `qa-engine/task_checkpoint.py` reports `FINAL STATUS: PASSED`.
7. Update the `📍 Checkpoint Status` section at the end of `docs/ROADMAP.md`.

---

## 8. Standard Checkpoint Output Format

At the completion of each task, output **EXACTLY** this structured summary:

```text
STATUS: SUCCESS | BLOCKED
FILES CHANGED:
- <file1>
- <file2>
VALIDATION:
- Pytest: X/X passed (100%)
- Playwright E2E: X/X passed (or N/A if unaffected)
- Lint/Build: Clean
COMMIT: <commit hash> <commit message>
ROADMAP CURRENT PHASE: <Phase Number and Title>
NEXT TASK: <Next uncompleted roadmap task name>
BLOCKERS: None | <description>
```
