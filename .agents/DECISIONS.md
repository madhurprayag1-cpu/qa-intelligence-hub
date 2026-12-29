# Agent decisions

Record why a decision was made and which approved scope it affects.

Reasons are in the pull requests that make each change. An approved breaking API change also has an entry with a reason in `.qa/openapi-breaking-allowlist.json`.

| Date | Decision | Why | Alternatives | Affected tasks and paths | Approval reference if required |
|---|---|---|---|---|---|
| 2026-12-29 | Parallelize independent work on isolated branches; keep automation disabled until verified | Preserve healthy production and path ownership | Direct main changes or relying on stale checks rejected | All autosdlc tasks; `.agents/TASKS.md` | Owner-approved final named roadmap scope, 23:40 IST |
| 2026-12-29 | Keep current production release and native main protections | Active ruleset has 14 mandatory automated statuses and no mandatory human reviewers; proposed owner opt-in and protected workflow need verification | Bypass or weakening rejected | Release, evidence, governance and workflow tasks | Owner-approved project roadmap and autonomy exception |
| 2026-12-29 | Regenerate test catalog and coverage on exact integrated candidate | Independent payment and other unit tests change collected inventory; partial worker drafts cannot be merged with red evidence | Manual catalog editing rejected | Generated tests/catalog/master_catalog.json and COVERAGE_MATRIX.md | Owner-approved project roadmap and autonomy exception |
| 2026-12-30 | Keep actual candidate/release execution fail-closed pending independently verified sandbox and genuine staging | Independent review found observation, provenance and rollback gaps; code-only tests do not prove live safety | Enabling production with partial evidence rejected | Sandbox, review, monitoring, staging and rollback tasks | Project scope; security-sensitive sandbox hardening requires owner authorization |
