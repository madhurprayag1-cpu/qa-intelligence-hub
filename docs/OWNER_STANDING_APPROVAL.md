# Owner standing approval: tier 0 and tier 1 changes

**Status: PROPOSED.** Not in force until the repository owner approves the exact
diff of the pull request that adds this file. It is recorded owner consent, not a
workflow: no automation reads it, and it does not enable any setting.

## Record

| Field | Value |
|---|---|
| Owner | madhurprayag1-cpu (Madhur), owner of this repository |
| Given | 2027-01-02 in the project chat, about 17:24Z and 17:27Z ("merge and release when all checks pass") |
| Covers | Squash merge of a pull request that is tier 0 or tier 1 under `qa-engine/delivery/analysis.py`, and its release through `release-production.yml` |
| Expires | 2027-01-16 (proposed; the owner sets the real date when approving) |
| Revoked | No. The owner can revoke by writing "revoked" in the project chat or by setting Revoked to Yes in this file; a revoked or expired record covers nothing |

## Conditions (all must hold for the exact head SHA, or the approval does not apply)

1. `python qa-engine/delivery/pipeline.py gate` reports 0 blockers and a tier of 0 or 1 (tier is recomputed from the real diff).
2. All required checks passed on that exact head, with no failed, skipped, pending or stale required check. **No check is waived for being minor**: the existing gates stay as they are.
3. An independent review approved that head, and every review thread is resolved.
4. One merge at a time, on the repository's daily merge cadence (DEPLOYMENT.md).
5. **Daily limit (proposed): at most one covered merge and one production release per Asia/Kolkata calendar day.** Several tier 0/1 changes that are ready the same day are combined into one pull request, as DEPLOYMENT.md already requires. This keeps Vercel free-plan deployment use low; the plan's exact quota is NOT VERIFIED here, so the owner should check it in the Vercel dashboard and can lower the limit (for example to one release every second day) when approving. A second merge in the same day needs the owner's exact approval.
6. The release runs only through the existing protected workflows: green CI and the staging rehearsal for the merge commit, then smoke, with rollback on failure. Agents never change a gate, secret, setting or the production database.

## Never covered (the owner is asked every time)

Tier 2 or higher: login and permissions, payments, security, personal data,
database changes or migrations, new cost, workflows, quality gates, governance
files (including this one), dependencies, unknown paths, a diff over 400 lines, an
unclear requirement, any failed required check.

Section 42 and `docs/MULTI_AGENT_RULES.md` section 5 (activation-gated owner-scoped
delivery) are unchanged: this record is an interim, narrower consent, not that
activation.
