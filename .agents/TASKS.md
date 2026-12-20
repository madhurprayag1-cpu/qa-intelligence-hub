# Agent task board

One task owner per row. Do not give two active tasks the same path, including shared and generated paths. A task claim is not permission to write. Record the owner's explicit approval before editing; stop if the approved scope changes.

| Task ID | Base SHA | Goal | Exact paths | Owner | Inputs and output | Dependencies | Acceptance criteria | Approval reference | Branch | State |
|---|---|---|---|---|---|---|---|---|---|---|
| RELEASE-CLOSURE | 9936b1b | Reconcile release documentation | README.md, docs/releases/v0.1.0-draft.md, .agents/TASKS.md | Integrator | Main CI, stored snapshot and deployment records → release draft and README | Independent verification | Revision-bound claims, accurate counts and valid links | Owner approved these three local edits in the Codex chat | codex/release-closure | Local edits verified, ready for PR review |
