# Requirements and Traceability

## Requirement record
Each requirement should have a stable ID, source/owner, business rationale, priority/risk, acceptance criteria, dependencies, and verification method.

## Acceptance criteria
Write observable, testable outcomes. Prefer Given/When/Then where useful. Include failure behavior, authorization, data validation, auditability, and relevant non-functional expectations.

## Traceability
Map `REQ-*` → test IDs/specs → execution result → defect/exception → evidence artifact and commit SHA. Do not mark a requirement covered solely because a test file exists; require an executed result.

Implementation: `requirements/registry.json` holds the requirement records; tests carry `requirement` markers or Playwright `@REQ-*` tags; `qa-engine/traceability.py` generates COVERAGE_MATRIX.md and gates CI. A requirement is reported COVERED only when at least one linked test ran in that CI run and none failed.

Registry scope: airline (auth, booking, payment, cancellation, ancillaries, database, RAG) plus the FinTech (`REQ-FT-*`), Healthcare (`REQ-HC-*`) and Telecom (`REQ-TC-*`) domain packs. Domain entries restate behaviour the domain code and `tests/domains/*` already assert, including the normal (no `X-Simulate-Defect`) path of the defect tests; they are pending owner review. E-commerce has no entries yet.

## Change control
Requirement changes must identify impacted tests, fixtures, API schemas, documentation, and release risks. Unclear requirements are explicitly marked blocked/assumption-required rather than invented by an agent.

## Template
- ID / title:
- Source / owner:
- Priority and risk:
- Preconditions and dependencies:
- Acceptance criteria:
- Positive / negative / boundary scenarios:
- Security and privacy considerations:
- Test IDs and evidence:
- Status / approved exceptions:
