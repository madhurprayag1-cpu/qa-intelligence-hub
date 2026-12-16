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
| [releases/v0.1.0-draft.md](releases/v0.1.0-draft.md) | Draft release notes for `v0.1.0` (not published) |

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
| [THREAT_MODEL.md](THREAT_MODEL.md) | STRIDE threat model of backend, frontend, AI calls and workflows |
| [ASVS_MAPPING.md](ASVS_MAPPING.md) | OWASP ASVS 4.0.3 mapping with evidence |
| [security/OWASP_LLM_TOP10.md](security/OWASP_LLM_TOP10.md) | OWASP Top 10 for LLM applications: risks, controls, tests |
| [SECURITY_ENDPOINT_INVENTORY.md](SECURITY_ENDPOINT_INVENTORY.md) | Route-level access policy for every public API operation |
| [DAST.md](DAST.md) | OWASP ZAP API scan |
| [SUPPLY_CHAIN.md](SUPPLY_CHAIN.md) | CI supply-chain controls: SHA pins, SBOM, image scan, audits |
| [SECURITY_HEADERS.md](SECURITY_HEADERS.md) | Enforced and report-only CSP, real 404 for unknown paths, function maxDuration |

## Testing and quality

| Doc | What it covers |
|---|---|
| [GOVERNANCE.md](GOVERNANCE.md) | Test strategy, test data, locators, coding standards, execution policy, Definition of Done |
| [QUALITY_METRICS.md](QUALITY_METRICS.md) | Coverage reports and mutation testing |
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
| [MULTI_AGENT_RULES.md](MULTI_AGENT_RULES.md) | Rules for parallel agents: roles, file ownership, merge order, conflict resolution |
| [domain-extension-guide.md](domain-extension-guide.md) | Domain-pack architecture: platform core vs. domain packs |
| [FDE_ONBOARD_A_DOMAIN.md](FDE_ONBOARD_A_DOMAIN.md) | Checklist of every place a new domain touches, with a worked example |
| [ROADMAP.md](ROADMAP.md) | Phases, milestones and status |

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
