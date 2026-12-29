# Agent decisions

Record why a decision was made and which approved scope it affects.

Reasons are in the pull requests that make each change. An approved breaking API change also has an entry with a reason in `.qa/openapi-breaking-allowlist.json`.

| Date | Decision | Why | Alternatives | Affected tasks and paths | Approval reference if required |
|---|---|---|---|---|---|
| 2026-12-29 | Parallelize independent work on isolated branches; keep automation disabled until verified | Preserve healthy production and path ownership | Direct main changes or relying on stale checks rejected | All autosdlc tasks; `.agents/TASKS.md` | Owner-approved final named roadmap scope, 23:40 IST |
