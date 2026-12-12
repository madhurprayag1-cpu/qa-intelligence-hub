# QA Intelligence Hub — Project Interview Questions

Use these prompts to rehearse architecture, implementation, trade-offs, and evidence. Ground answers in the current repository and exact workflow runs.

## Architecture and design
1. **Why a connected QA platform rather than separate demos?** Explain the lifecycle from SUT through execution, evidence, RCA, gate, and reporting.
2. **Why a modular monolith instead of microservices?** Discuss deterministic local testing, transactional boundaries, lower operational overhead, and extracting services only when justified.
3. **How would you add a sixth domain?** Follow the domain-extension contract; keep domain rules in the pack and shared orchestration domain-neutral.
4. **How do you prevent test-data leakage?** Explain synthetic factories, fixtures, isolated databases, unique identifiers, teardown, and data-safety controls.
5. **What are the major boundaries?** Explain SUT, QA engine, AI engine, domain packs, persistence, UI, and CI responsibilities.

## Test automation
6. **How is the test pyramid represented?** Explain unit, API, database, contract/integration, and selected Playwright journeys.
7. **How does the regression selector work?** Describe changed-file mapping to candidate test suites and why it cannot waive mandatory full regression.
8. **How do you stabilize Playwright?** Discuss semantic/test-id locators, fixtures, deterministic data, explicit waits, traces, and avoiding arbitrary sleeps.
9. **How do you measure test effectiveness?** Contrast pass rate, line/branch coverage, mutation score, assertion quality, and defect detection.
10. **How do you validate API contracts?** Cover schemas, status codes, headers, negative behavior, authorization, and OpenAPI compatibility.

## AI, RAG, and agents
11. **How does provider independence work?** Explain the provider interface and implementations; state clearly that the documented CI baseline uses offline mock mode.
12. **How do you test RAG beyond HTTP 200?** Discuss retrieval relevance/recall, groundedness, citation correctness, unsupported queries, and refusal.
13. **How do you detect hallucinations?** Probe unsupported/adversarial requests, compare claims with retrieved evidence, and validate citation support.
14. **How do you evaluate an agent?** Measure task completion, tool selection/arguments, authorization, safety, recovery, reproducibility, latency, and cost.
15. **What are self-healing UI limits?** Explain trace-based locator recovery as a bounded path that must still pass deterministic tests.

## Security, delivery, and governance
16. **What is the security strategy?** Explain DAST and tests for injection, XSS, IDOR, prompt injection, sensitive-data handling, PCI masking, and rate limiting where implemented.
17. **How does the release gate decide?** Explain `PRODUCTION_STRICT`, mandatory signals, zero critical policy violations, and fail-closed handling of missing evidence.
18. **How do you bind evidence to the candidate?** Use the exact Git SHA, artifacts/checkpoint, and independent serving-revision verification after deployment.
19. **What do CodeQL and Dependabot contribute?** Static code scanning and dependency/workflow update PRs; findings still require triage and tests.
20. **What would you improve next?** Prioritize real screenshots, measured coverage/mutation baselines, CodeQL finding review, live-provider evaluation, and a release after exact-revision gates pass.
