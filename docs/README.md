# Documentation index

Every document under `docs/`, grouped by what you need it for. Start with the
[repository README](../README.md) for the overview and quick start, and with
[AGENTS.md](../AGENTS.md) if you are a coding agent.

Top-level files: [CONTRIBUTING.md](../CONTRIBUTING.md) (local validation,
pre-commit), [SECURITY.md](../SECURITY.md) (reporting vulnerabilities),
[QUALITY_GATE.md](../QUALITY_GATE.md) (release gate thresholds),
[SYSTEM_CONTEXT.md](../SYSTEM_CONTEXT.md) (system boundaries),
[COVERAGE_MATRIX.md](../COVERAGE_MATRIX.md) (generated requirement traceability).

`tests/unit/test_docs_links.py` checks that every relative link in the
top-level Markdown files and in `docs/` resolves, and that every Markdown file
under `docs/` is listed here. Add new docs to the right group below.

## Owner guides

Steps only the repository owner takes (production, dashboards, secrets).

| Doc | What it covers |
|---|---|
| [DB_OWNER_STEPS.md](DB_OWNER_STEPS.md) | Validating `NOT VALID` constraints and other database steps on production Neon |
| [OBSERVABILITY_SETUP.md](OBSERVABILITY_SETUP.md) | Turning on the optional error tracking and web analytics |
| [VERCEL_FIREWALL.md](VERCEL_FIREWALL.md) | Current Vercel Firewall state and proposed WAF rules (not applied) |
| [releases/v0.1.0-draft.md](releases/v0.1.0-draft.md) | Release record for `v0.1.0` (published 2026-12-21) |

## Deploy and runbooks

| Doc | What it covers |
|---|---|
| [DEPLOYMENT.md](DEPLOYMENT.md) | Deployment topology, environment variables, nightly 8 PM promotion, production migration policy |
| [POST_DEPLOY_SMOKE.md](POST_DEPLOY_SMOKE.md) | Read-only smoke checks against the deployed app |
| [UPTIME_MONITORING.md](UPTIME_MONITORING.md) | Readiness probe between smoke runs |
| [INCIDENT_RUNBOOK.md](INCIDENT_RUNBOOK.md) | Incident severity, first checks, rollback, communication, review |
| [BACKUP_RESTORE.md](BACKUP_RESTORE.md) | Neon backup and restore runbook, proposed RPO/RTO |
| [DB_MONITORING.md](DB_MONITORING.md) | Migration volume tests and the daily read-only database health report |
| [ALERTING.md](ALERTING.md) | How scheduled and production checks raise GitHub issues and Slack alerts |
| [SLO.md](SLO.md) | Service level objectives and how each is measured |
| [BRANCH_CLEANUP.md](BRANCH_CLEANUP.md) | Automatic deletion of unneeded branches |

## Security

| Doc | What it covers |
|---|---|
| [THREAT_MODEL.md](THREAT_MODEL.md) | STRIDE threat model of backend, frontend, AI calls and workflows, with open gaps and tables for the [OWASP Top 10:2025](https://top10.owasp.org/2025/0x00_2025-Introduction/) and the [API Security Top 10:2023](https://owasp.org/www-project-api-security/) |
| [ASVS_MAPPING.md](ASVS_MAPPING.md) | Mapping to [OWASP ASVS](https://asvs.owasp.org/) 4.0.3 with evidence. Version 5.0.0 is current and uses other numbers |
| [security/OWASP_LLM_TOP10.md](security/OWASP_LLM_TOP10.md) | [OWASP Top 10 for LLM applications](https://genai.owasp.org/top-10-for-llm-applications-2026/): risks, controls, tests and known gaps, with the 2026 IDs and the 2025 IDs beside them |
| [SECURITY_ENDPOINT_INVENTORY.md](SECURITY_ENDPOINT_INVENTORY.md) | Route-level access policy for every public API operation |
| [DAST.md](DAST.md) | OWASP ZAP scan of a test copy of the API |
| [SUPPLY_CHAIN.md](SUPPLY_CHAIN.md) | CI supply-chain controls: SHA pins, SBOM, image scan, audits |
| [SECURITY_HEADERS.md](SECURITY_HEADERS.md) | Enforced and report-only CSP, cache headers, real 404 for unknown paths, function maxDuration |

## Testing and quality

| Doc | What it covers |
|---|---|
| [GOVERNANCE.md](GOVERNANCE.md) | Test strategy, test data, locators, coding standards, execution policy, Definition of Done |
| [QUALITY_METRICS.md](QUALITY_METRICS.md) | Coverage reports and mutation testing |
| [TEST_EVIDENCE_AND_HISTORY.md](TEST_EVIDENCE_AND_HISTORY.md) | Native per-test evidence, proof limits and retained run history |
| [AUTHZ_FAMILY_REFERENCE_ORACLE.md](AUTHZ_FAMILY_REFERENCE_ORACLE.md) | Inactive independent authorization family reference and proof limits |
| [DB_CONSTRAINT_REFERENCE_ORACLE.md](DB_CONSTRAINT_REFERENCE_ORACLE.md) | Inactive synthetic database boundary reference and PostgreSQL proof limits |
| [NATIVE_FAMILY_DIAGNOSTIC.md](NATIVE_FAMILY_DIAGNOSTIC.md) | Read-only native artifact provenance diagnostic and trust limitations |
| [INDEPENDENT_PRODUCER_REHEARSAL.md](INDEPENDENT_PRODUCER_REHEARSAL.md) | Inactive independent HTTP observer rehearsal and protected producer prerequisites |
| [QA_VALUE_METRICS.md](QA_VALUE_METRICS.md) | The QA Value tab and where its numbers come from |
| [NIGHTLY_CHECKS.md](NIGHTLY_CHECKS.md) | Nightly performance smoke and opt-in live LLM evaluation |
| [PERFORMANCE.md](PERFORMANCE.md) | Stress, soak and cold-start testing |
| [LLM_EVAL.md](LLM_EVAL.md) | What the LLM evaluation measures and where it runs |
| [TASK_COMPLETION_CHECKLIST.md](TASK_COMPLETION_CHECKLIST.md) | Task Definition of Done and validation checkpoints |

## Design and engineering

| Doc | What it covers |
|---|---|
| [ARCHITECTURE.md](ARCHITECTURE.md) | System architecture and data flow |
| [ENGINEERING_PRINCIPLES.md](ENGINEERING_PRINCIPLES.md) | Engineering principles, sections 1 to 40 (moved from `AGENTS.md`) |
| [AI_WORKFLOW.md](AI_WORKFLOW.md) | How AI coding agents work in this repository |
| [domain-extension-guide.md](domain-extension-guide.md) | Domain-pack architecture: platform core vs. domain packs |
| [FDE_ONBOARD_A_DOMAIN.md](FDE_ONBOARD_A_DOMAIN.md) | Checklist of every place a new domain touches, with a worked example |
| [ROADMAP.md](ROADMAP.md) | Phases, milestones and status |
| [AUTONOMOUS_RUNBOOK.md](AUTONOMOUS_RUNBOOK.md) | Runbook for one requirement from issue to production: who does each step, where results are recorded, where approval sits |
| [REQUIREMENT_TEMPLATE.md](REQUIREMENT_TEMPLATE.md) | One-page requirement template matching the feature-request form |
| [AUTONOMOUS_DELIVERY.md](AUTONOMOUS_DELIVERY.md) | Proposed seven-phase autonomous delivery roadmap, release evidence, business pilots and production-readiness gates |
| [OWNER_LEDGER_POSTGRES_REFERENCE.md](OWNER_LEDGER_POSTGRES_REFERENCE.md) | Inactive synthetic PostgreSQL owner ledger transport and disposable rehearsal |

## Demo and presentation

| Doc | What it covers |
|---|---|
| [DEMO_WALKTHROUGH.md](DEMO_WALKTHROUGH.md) | What to try in the live app and the demo CLI |
| [INTERVIEW_DEMO.md](INTERVIEW_DEMO.md) | 12 to 15 minute technical walkthrough |
| [ARCHITECTURE_PRESENTATION.md](ARCHITECTURE_PRESENTATION.md) | Slide outline with speaker notes |
| [INTERVIEW_QUESTIONS.md](INTERVIEW_QUESTIONS.md) | Rehearsal questions about the project |

## Archive

Historical snapshots. Their counts, SHAs and statuses are stale.

| Doc | What it covers |
|---|---|
| [archive/AUTONOMOUS_EXECUTION_STATUS.md](archive/AUTONOMOUS_EXECUTION_STATUS.md) | Autonomous execution status, October 7, 2026 |
| [archive/RELEASE_EVIDENCE_2026-10-16.md](archive/RELEASE_EVIDENCE_2026-10-16.md) | Release evidence, October 16, 2026 |
| [archive/RELEASE_EVIDENCE_2026-10-17.md](archive/RELEASE_EVIDENCE_2026-10-17.md) | Release evidence, October 17, 2026 |
| [archive/RELEASE_EVIDENCE_2026-10-19.md](archive/RELEASE_EVIDENCE_2026-10-19.md) | Release evidence, October 19, 2026 |
| [archive/README_EVIDENCE_HISTORY.md](archive/README_EVIDENCE_HISTORY.md) | Stored record behind the README test numbers; older README test and release text, December 5 to 20, 2026 |

## Multi-agent development

- [Multi-agent rules](MULTI_AGENT_RULES.md): task claims, ownership, verification, and approvals.
