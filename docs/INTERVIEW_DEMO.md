# Interview Demonstration Mode

Use this 12–15 minute technical walkthrough for Senior SDET, Quality Engineering, and AI Quality Platform interviews.

## Opening (1 minute)

> QA Intelligence Hub is a modular Quality Engineering platform, not a collection of unrelated test scripts. It combines a synthetic SUT, API/UI/database validation, domain packs, AI/RAG evaluation, specialist QA agents, security checks, regression selection, and a fail-closed release quality gate.

Start with [Architecture](ARCHITECTURE.md). Emphasize synthetic data, provider-independent interfaces, and evidence-driven release controls.

## Demo sequence

| Time | Show | Engineering point |
|---|---|---|
| 0–2 min | Dashboard and architecture | SUT, QA engine, AI engine, domain packs, evidence |
| 2–4 min | Domain registry and generated data | Five domain packs use a shared test harness |
| 4–6 min | Intentional defect and RCA | Reproducibility, evidence, traceability |
| 6–8 min | RAG evaluation | Relevance, groundedness, citations, truthful refusal |
| 8–10 min | Playwright / UI healing path | Locator recovery remains bounded and validated |
| 10–12 min | Regression selector and strict gate | Change impact supplements mandatory full regression |
| 12–15 min | CI workflow and evidence | Backend, frontend, E2E, security, checkpoint, exact SHA |

## CLI fallback

```bash
python qa-engine/portfolio_demo.py
python qa-engine/portfolio_demo.py --json
```

The existing CLI runs seven local demonstration modules and exits non-zero if a module fails. The JSON mode is useful when discussing machine-readable reporting.

## Technical narrative
1. **Problem:** QA evidence is split across application layers, domain systems, AI behavior, security, and delivery.
2. **Design:** modular platform core, pluggable domain packs, and a synthetic SUT.
3. **Automation:** pytest and Playwright/TypeScript across the test pyramid.
4. **AI testing:** provider abstraction, offline mock mode, RAG evaluation, and agent boundaries.
5. **Governance:** exact-revision evidence, strict quality gate, and no promotion on failed, skipped, missing, or stale mandatory checks.

## Keep claims precise
- The documented release baseline uses `HERMETIC_OFFLINE_MOCK`; live Gemini, Claude, and OpenAI are not configured in that baseline.
- A local portfolio CLI passing does not mean production deployment or live-model integration has been verified.
- The 650/650 evidence belongs to December 5, 2026 run #47537805885 on SHA `9a5d55e2b0f2713afe8f75a5f06472e6da3b1cab`; do not attribute it to later commits.
- Treat UI healing as a bounded capability path, not unrestricted production code modification.
- Regression impact analysis does not override mandatory full release regression.
