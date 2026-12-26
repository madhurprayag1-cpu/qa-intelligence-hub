# README evidence history

Test and release text that stood in the top-level README until 25 December 2026.
**Historical. Not current evidence, not a certification.** The numbers were true
for the commits and dates they name. Words such as "latest", "current", "live"
and "verified" mean those dates, not today. Only the relative links were changed,
so that they work from this folder. For the current numbers see
[Test results](../../README.md#test-results) in the README; the first section
below holds the stored record they come from.

## Record behind the README numbers

The README names one dated CI run. `.qa/evidence/latest_evidence.json` moves to a
newer run every week, so this page keeps the record of the run that the README
names. `tests/unit/test_readme_facts.py` compares the README with it.

Word for word from [`latest_evidence.json` in commit `f493e06`](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/blob/f493e063118a99dd5469a0da3772a6783827ce7e/.qa/evidence/latest_evidence.json):

```json
{
  "run_id": "RUN-CI-50598718787-CEE18089",
  "total_tests": 5362,
  "passed_tests": 5362,
  "failed_tests": 0,
  "skipped_tests": 0,
  "pass_rate": 100.0,
  "total_duration_sec": 618.326,
  "timestamp": "2026-12-20T07:55:56.109Z",
  "environment": "github_actions_ci",
  "commit_sha": "cee180894d35f9feea70765cf4d976abea9129ac",
  "source": {
    "provider": "GitHub Actions",
    "workflow_run_id": 50598718787,
    "workflow_run_url": "https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/50598718787",
    "tested_revision": "cee180894d35f9feea70765cf4d976abea9129ac",
    "backend_junit_cases": 5197,
    "playwright_cases": 165,
    "flaky_playwright_cases": 0,
    "evidence_method": "Generated in CI from this run's JUnit XML and Playwright JSON reports; no synthetic test records."
  },
  "records_file": ".qa/evidence/RUN-CI-50598718787-CEE18089.json.gz.b64",
  "records_encoding": "gzip+base64"
}
```

Not in that file, counted or read from the same run:

| Fact | Value | Source |
|---|---|---|
| Distinct tests | 2616 | [Stored test records](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/blob/f493e063118a99dd5469a0da3772a6783827ce7e/.qa/evidence/RUN-CI-50598718787-CEE18089.json.gz.b64): a parametrized Pytest test counts once |
| Access matrix results | 1041 | The same records: results of `test_authz_matrix` |
| Frontend unit tests (Vitest) | 385 | Job log of the CI run |

To move the README to a newer run, replace the JSON and the table here and edit
the README in the same pull request.

## From the top of the README

> **Verified production release CI (2026-12-05)**: [GitHub Actions run #47537805885](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/47537805885) passed on `9a5d55e2b0f2713afe8f75a5f06472e6da3b1cab`: **568/568 Pytest + 82/82 Playwright = 650/650 tests**, with zero failures or skips. All five required CI jobs succeeded.
>
> **Production verification (2026-12-09)**: [PR #30](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/pull/30) is merged and live. Vercel reports READY; the live [health](https://qa-intelligence-hub-flax.vercel.app/health) and [serving revision](https://qa-intelligence-hub-flax.vercel.app/qa/release/serving-revision) endpoints confirm production health and the exact release SHA.
>
> **Release gate**: Require all mandatory backend, frontend, Playwright, security, and checkpoint jobs to pass, with zero failed or skipped mandatory tests and evidence bound to the exact revision. A green check for an earlier commit is not evidence for a later one.
>
> **Current CI and stored evidence**. [December 20 CI](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/50594528531) passed on `9936b1b`. The latest committed execution snapshot records **5,297 passed tests** from [December 17 CI](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/50133650596) on `c5d9e72`. The Test Explorer flags historical or unknown evidence when it cannot match the snapshot to the serving revision. Release decisions require CI evidence for the release revision.
>
> **AI provider mode**: Tests and CI use `HERMETIC_OFFLINE_MOCK`, a deterministic offline mock; the backend also defaults to the mock provider when `AI_PROVIDER` is not set. Separately, an opt-in workflow ([`nightly-llm-eval.yml`](../../.github/workflows/nightly-llm-eval.yml)) runs the RAG benchmark against a live model, Gemini on the free tier by default (`GEMINI_API_KEY`), with a cost budget and an 80% case pass-rate target ([`.qa/live-llm-eval.json`](../../.qa/live-llm-eval.json)). This live eval is not part of the release gate, and recent runs have not all met the target. Claude and OpenAI providers exist in code but no workflow uses them by default.

## From the section "Test Pyramid"

The capability catalog contains **5,325 collected entries** across 12 layers. The [committed execution snapshot](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/50133650596) records **5,297 passing test results** from its own tested revision. The catalog tracks capabilities and the snapshot records execution outcomes.

## From the section "Production Deployment"

The active production topology is a **unified Vercel deployment** serving the React frontend and FastAPI API from the same project, backed by Neon PostgreSQL. The canonical production alias is:

**https://qa-intelligence-hub-flax.vercel.app**

Verified release baseline ([PR #30](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/pull/30), deployed December 5; live checks repeated December 9, 2026):
- **Release SHA:** `9a5d55e2b0f2713afe8f75a5f06472e6da3b1cab`. Check the live [serving revision](https://qa-intelligence-hub-flax.vercel.app/qa/release/serving-revision) for the deployed SHA.
- **Release CI:** [GitHub Actions run #47537805885](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/47537805885) passed frontend, backend, Playwright E2E, security, and checkpoint jobs. **568 Pytest + 82 Playwright = 650/650 passed**, zero failures or skips.
- **AI mode:** `HERMETIC_OFFLINE_MOCK`; live providers were not part of this release check (the live Gemini eval runs separately, as described above).
- **Live checks:** The production health endpoint returned healthy, and the serving-revision endpoint returned the exact verified SHA.

This baseline report is not external OWASP or PCI DSS certification. Mutating E2E tests remain restricted to isolated environments.

### Current repository evidence

- **Committed Test Explorer snapshot**. [December 17 CI](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/50133650596) recorded 5,132 Pytest and 165 Playwright passes on `c5d9e72`, with zero failed or skipped tests. CI generated the snapshot from JUnit XML and Playwright JSON.
- **Capability catalog**. At `9936b1b`, the catalog contains 5,325 entries, with 5,236 VERIFIED and 89 UNVERIFIED against the committed snapshot.
