# QA Intelligence Hub — Project Interview Questions

Use these prompts to rehearse architecture, implementation, trade-offs, and evidence. Ground answers in the current repository and exact workflow runs.

## Architecture and design
1. **Why a connected QA platform rather than separate demos?** Explain the lifecycle from SUT through execution, evidence, RCA, gate, and reporting.
2. **Why a modular monolith instead of microservices?** Discuss deterministic local testing, transactional boundaries, lower operational overhead, and extracting services only when justified.
3. **How would you add a sixth domain?** Add a pack folder, then make small edits in the listed core files: `auto_discover()` in `qa-engine/domain_registry.py`, `SUPPORTED_QA_DOMAINS` in `backend/app/core/config.py`, and the lists that sort test results. Then add routes, tables, UI and tests. There is no auto-discovery. See the [guide](domain-extension-guide.md#3-what-a-new-domain-must-change).
4. **How do you prevent test-data leakage?** Explain synthetic factories, fixtures, isolated databases, unique identifiers, teardown, and data-safety controls.
5. **What are the major boundaries?** Explain SUT, QA engine, AI engine, domain packs, persistence, UI, and CI responsibilities.

## Test automation
6. **How is the test pyramid represented?** Explain unit, API, database, contract/integration, and selected Playwright journeys.
7. **How does the regression selector work?** Describe changed-file mapping to candidate test suites and why it cannot waive mandatory full regression.
8. **How do you stabilize Playwright?** Discuss semantic/test-id locators, fixtures, deterministic data, explicit waits, traces, and avoiding arbitrary sleeps.
9. **How do you measure test effectiveness?** Contrast pass rate, coverage, mutation score and defect detection. Local full runs of December 25, 2026, on commit `136fc4b`: backend coverage 90.08% (CI floor 82) and mutation score 80.1% on ten critical modules, not on the whole code base. See [QUALITY_METRICS.md](QUALITY_METRICS.md).
10. **How do you validate API contracts?** Cover schemas, status codes, headers, negative behavior, authorization, and OpenAPI compatibility.

## AI, RAG, and agents
11. **How does provider independence work?** Explain the provider interface and implementations; state clearly that CI uses the offline mock provider.
12. **How do you test RAG beyond HTTP 200?** Discuss retrieval relevance/recall, groundedness, citation correctness, unsupported queries, and refusal.
13. **How do you detect hallucinations?** Probe unsupported/adversarial requests, compare claims with retrieved evidence, and validate citation support.
14. **How do you evaluate an agent?** In general: task completion, tool choice and arguments, authorization, safety, recovery, latency and cost. In this repo the five QA assistants are rule-based and call no model, so their tests check rules and refusals, not model behaviour.
15. **What are the limits of the locator suggestion?** It reads the broken selector and the page snippet, and suggests a locator only when exactly one element carries the same name. Otherwise it answers "needs review". It changes no test.

## Security, delivery, and governance
16. **What is the security strategy?** Explain the OWASP ZAP scan of a throwaway API, CodeQL, dependency and secret scans, API fuzzing, and tests for injection, XSS, IDOR, prompt injection, masking and rate limiting. The payload pattern check in the gate sends no request and is not a dynamic scan. Name the open gaps too: the [threat model](THREAT_MODEL.md) lists them, and the [LLM risk map](security/OWASP_LLM_TOP10.md) lists the kinds of text that the injection filter misses.
17. **How does the release gate decide?** Explain `PRODUCTION_STRICT`, the reports it reads, and that a failed or missing required check blocks the release.
18. **How do you bind evidence to the candidate?** Use the exact Git SHA, artifacts/checkpoint, and independent serving-revision verification after deployment.
19. **What do CodeQL and Dependabot contribute?** Static code scanning and dependency/workflow update PRs; findings still require triage and tests.
20. **What would you improve next?** Wire or remove the two planned defect switches, raise the mutation score of the weakest modules (`flaky_tests.py`, `cli_gate.py`), remove the fixed domain lists, and extend the live-model evaluation.
