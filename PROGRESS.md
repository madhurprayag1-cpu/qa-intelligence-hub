# Progress Log

Short log so work can resume after a limit or restart (AGENTS.md section 42).
Newest entry first. Keep each entry to a few lines.

## 2026-12-14 — Owner working preferences

- Branch: `claude/sweet-hopper-vk8y99`
- Done: added AGENTS.md section 42 "How to Work for Me"; created this log.
- Validation: `python qa-engine/policy_lint.py`, `pytest tests/test_governance_controls.py`.
- PR #146 opened. All checks pass except CI `security` (Gitleaks) and `checkpoint`.
- Blocker: Gitleaks scans every fetched branch. It flags 3 fake keys in
  `tests/api/test_qa_platform.py:199-201`, commit 3b45e4f on branch
  `fix/ai-key-preview` (PR #145). That is not part of PR #146.
- Next: owner fixes PR #145's history (or approves a scan-scope change), then re-run CI on #146 and merge.
