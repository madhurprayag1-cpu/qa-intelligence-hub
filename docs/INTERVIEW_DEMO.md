# Interview Demonstration Mode

Use this 12–15 minute technical walkthrough for Senior SDET, Quality Engineering, and AI Quality Platform interviews.

## Opening (1 minute)

> QA Intelligence Hub is a portfolio Quality Engineering platform. It has a synthetic system under test with five demo domains, tests at API, UI and database level, intentional defects that tests must catch, RAG evaluation, rule-based QA assistants that call no model, and a release quality gate in CI that fails when a check fails.

Start with [Architecture](ARCHITECTURE.md). Emphasize synthetic data, one interface for AI providers, and release checks that read real CI reports.

## Demo sequence

| Time | Show | Engineering point |
|---|---|---|
| 0–2 min | Dashboard and architecture | SUT, QA engine, AI engine, domain packs, evidence |
| 2–4 min | Domain registry and generated data | Five domain packs share one harness; a sixth needs small edits in the [listed core files](domain-extension-guide.md#3-what-a-new-domain-must-change) |
| 4–6 min | Intentional defect and RCA assistant (local) | Same request with and without the header; 27 of 29 switches change behaviour ([table](ARCHITECTURE.md#b-defect-engineering)) |
| 6–8 min | RAG evaluation | Relevance, groundedness, citations, truthful refusal; mock provider by default |
| 8–10 min | Playwright and locator suggestion | A rule-based suggestion to review; it changes no test |
| 10–12 min | Regression selector and strict gate | Change impact supplements mandatory full regression |
| 12–15 min | CI workflow and evidence | Backend, frontend, E2E, security, checkpoint, exact SHA; the ZAP scan runs in its own workflow |

## CLI fallback

```bash
python qa-engine/portfolio_demo.py
python qa-engine/portfolio_demo.py --json
```

The existing CLI runs seven local demonstration modules and exits non-zero if a module fails. The JSON mode is useful when discussing machine-readable reporting.

## Technical narrative
1. **Problem:** QA evidence is split across application layers, domain systems, AI behavior, security, and delivery.
2. **Design:** a modular monolith, five domain packs on one harness, and a synthetic SUT.
3. **Automation:** pytest and Playwright/TypeScript across the test pyramid.
4. **AI testing:** one provider interface, an offline mock, RAG evaluation, and an opt-in nightly evaluation of a live Gemini model outside the release gate.
5. **Governance:** exact-revision evidence, strict quality gate, and no promotion when a required check failed, was skipped or is missing.

## Keep claims precise
- CI and the release gate use the offline mock provider. Do not present mock scores as the quality of a live model.
- A local portfolio CLI passing does not mean production deployment or live-model integration has been verified.
- A test count belongs to one CI run and one commit. Read it from the run you show, never from a document.
- Coverage and mutation figures have a date and a scope: quote them as written in [QUALITY_METRICS.md](QUALITY_METRICS.md).
- The five QA assistants follow fixed rules. Say "rule-based assistants", not "AI agents".
- The payload pattern checker sends no HTTP request. The dynamic scan is OWASP ZAP ([DAST.md](DAST.md)).
- The locator suggestion and the stored example patches are proposals. Nothing applies them.
- Regression impact analysis does not override mandatory full release regression.
