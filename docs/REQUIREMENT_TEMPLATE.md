# Requirement template (one page)

Copy into a new issue using the **Feature request** form. Use synthetic data only.
Fill each box; the headings below are the form's headings and must not change.
Delete these notes when you submit.

**Title:** `[Feature]: <one plain sentence>`

### Problem statement
Who has the problem, what goes wrong today, and why it matters. Two to four
sentences. Say where it happens (screen, API, report).

### Proposed behavior
What should happen instead, in plain words. Include exact numbers, texts and
limits. Say what must **not** change.

### Testable acceptance criteria
One bullet per rule, each a single check that passes or fails. Write them as
Given / When / Then. Include at least one negative or edge case (empty, too long,
not allowed, missing). Up to 20 bullets, each different.

- Given <state>, When <action>, Then <exact result>
- Given <bad input>, When <action>, Then <exact refusal or message>

Avoid: fast, nice, easy, proper, appropriate, user-friendly, etc. They cannot be
tested and stop the run.

### Risks and dependencies
Write `None.` only if true. Otherwise say which applies: login or permissions,
payments or refunds, personal data, database change, security, new cost, another
system. Any of these stops the run and asks you.

---
**Also tell the agents (in the thread, not the issue):**
- Files or areas allowed to change (or "agent chooses inside frontend/src and tests")
- Deadline, if any
- "Merge and release when green" only for a small, low-risk change
