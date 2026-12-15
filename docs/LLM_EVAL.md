# LLM evaluation

What the repo measures about its LLM features, what runs where, and what is synthetic.

## What runs where

| Check | When | Calls a real model? | Code |
|---|---|---|---|
| Hermetic RAG benchmark | Every CI run | No (mock provider) | `ai-engine/run_rag_benchmark.py`, `tests/ai/` |
| Scorer calibration | Every CI run | No | `ai-engine/calibration_set.py`, `tests/ai/test_llm_calibration.py` |
| Mock-vs-live parity | Every CI run | No (fake HTTP API) | `tests/ai/test_llm_calibration.py` |
| Multi-agent handoff and tool-call harness | Every CI run | No | `ai-engine/agent_evaluation.py`, `tests/ai/test_agent_handoff_eval.py` |
| Live LLM evaluation (+ LLM judge) | Nightly, opt-in (full judge pass on Sunday) | Yes, budgeted | `ai-engine/run_live_llm_eval.py`, `.github/workflows/nightly-llm-eval.yml` |

The nightly runs only on the default branch, only when the repository variable
`LIVE_LLM_EVAL_ENABLED` is `true` (or on a manual run), and only when the provider's
key secret is set. Without the key it writes a `SKIPPED` report, which is not a pass.

## The nightly live run

Config: `.qa/live-llm-eval.json`. Default provider Gemini (free tier), model
`gemini-3.1-flash-lite`, budget 0.25 USD per run (cost is an estimate).

**Determinism.** Each provider gets a fixed temperature and, where the API takes one,
a fixed seed (`seed`, default 1729):

| Provider | Temperature | Seed sent |
|---|---|---|
| Gemini | 1.0 | yes (`generationConfig.seed`) |
| OpenAI | 0.0 | yes (`seed`) |
| Claude | 0.0 | no (the API has no seed) |

Gemini 3 stays at 1.0 because Google advises against lower temperatures for those
models (they can loop). So a Gemini run is seeded, not greedy. Seeds are best effort on
every provider: the same seed does not guarantee the same answer, so read single-run
changes with care and look at the trend.

**What each report records** (`metadata`): sampling settings, the exact model version
the provider reported in its responses (`model_version_reported`, e.g.
`gemini-3.1-flash-lite-001`; `not_reported` when the API did not say), and
`prompt_set_hash`, a SHA-256 of the dataset cases, the RAG system prompt and the
retrieval k. Same hash = same questions under the same instructions.

## Thresholds

Overall (fail the run when missed):

| Signal | Minimum |
|---|---|
| case pass rate | 0.8 |
| groundedness | 0.6 |
| context_relevance | 0.5 |
| citation_accuracy | 0.9 |
| truthful_refusal | 0.9 |

Per category, minimum case pass rate per dataset `domain` (`category_thresholds`):

| Domain | Cases | Minimum |
|---|---|---|
| airline | 7 | 0.7 |
| fintech | 3 | 0.66 |
| healthcare | 2 | 0.5 |
| unsupported | 1 | 1.0 |

`ecommerce` and `telecom` have one case each: they are reported, not gated, because a
single case would make the gate all-or-nothing. Every domain and dimension is reported
in `categories`. A case that did not run counts as not passed. A failed category names
its cases, for example:

```
Thresholds not met: domain 'healthcare' case pass rate 0.5 < 1.0 (1/2 passed; failed: RAG-STD-02)
```

`hallucination_rate`, `fact_recall`, `term_groundedness` and retrieval recall/MRR are
reported, not gated.

## History and trend

The workflow does not commit results. It keeps a bounded history file
(`live-llm-eval-history.json`, last `history_max_runs` = 30 runs) in the Actions cache
between runs, and copies it into the `live-llm-eval-evidence` artifact of every run.
If the cache is evicted (unused for 7 days), the next run starts a new history and the
summary says so.

Each entry holds: run id, commit, time, status, provider, model, reported model version,
prompt-set hash, sampling, case pass rate and metric scores, per-domain pass rates,
estimated cost, call count and the LLM judge's mode (`judge_mode`), items judged
(`judge_items_judged` of `judge_items_total`), calls and agreement. It never holds
answers, failure reasons or keys. Compare `judge_agreement` only between runs with the
same `judge_mode`: a borderline run judges only the hard items, so its agreement is
lower by design and is not comparable with a full-pass figure.

The job summary has a trend line against the previous scored run (passed or failed;
error and budget runs are kept but skipped for comparison):

```
Trend vs previous run 123 (2026-12-13T03:43:00+00:00): case_pass_rate 0.9 (+0.1), groundedness 0.75 (+0.05), ..., est. cost $0.0120 (previous $0.0100).
```

If the prompt-set hash or the reported model version changed, the line says the
comparison is not like-for-like. To read the history, download the artifact and open
the JSON; `runs` is oldest first.

## LLM-as-judge and calibration

`ai-engine/llm_judge.py` has one interface for three judges of "is this answer supported
by this context?": the deterministic scorers, an LLM judge through the provider
abstraction, and `FakeJudgeProvider`, a deterministic offline fake used in tests.

**Calibration set (synthetic).** `ai-engine/calibration_set.py` holds 24 items written
by hand for this repo (AI-assisted), each labelled grounded or ungrounded by a stated
rule. None come from real users, real model output or independent raters, so agreement
on it is a sanity check of the scorers, not a measure of agreement with people.

Stated agreement floors (CI, `tests/ai/test_llm_calibration.py`):

| Scorer | Agreement today | Floor | Known disagreements |
|---|---|---|---|
| groundedness (claim-level, gated) | 23/24 = 0.958 | 0.95 | CAL-11 synonyms only |
| term_groundedness (reported) | 15/24 = 0.625 | 0.6 | changed numbers, negation, abstention |

The known disagreements are listed by id in the test, so a scorer change that adds or
fixes one fails the test until the list is updated. Flipped negations (CAL-16/17) are
caught: each answer clause is compared with its best-matching context clause, and a
negation added or dropped marks the claim unsupported. Polarity is word-based, so an
antonym ("excluded" for "not included") also reads as a flip.

**Live judge.** With `judge.enabled` (on in the repo config), after a completed nightly
run the same budgeted provider grades calibration items as an LLM judge. How many depends
on the judge mode (`judge.mode` in `.qa/live-llm-eval.json`, or `--judge-mode`, which
wins over the config):

| Mode | Items judged | When |
|---|---|---|
| `borderline` (default) | only items the deterministic scorers cannot settle, at most `judge.max_calls_nightly` (5) | Monday to Saturday, 03:43 UTC |
| `full` | all 24 items | Sunday, 04:13 UTC (weekly) |
| `off` | none | manual runs only |

An item is borderline when a deterministic scorer disagrees with its label (or the
scorers disagree with each other). Today 9 of 24 items are borderline (CAL-11 to CAL-18
and CAL-24). The order is fixed, no randomness: items the gated groundedness scorer gets
wrong first (CAL-11), then round-robin over categories, so the nightly judges CAL-11,
CAL-12, CAL-16, CAL-24 and CAL-13. If no item is borderline, no judge call is made and
the report says so (`no_borderline_items`); that is not a failure. `{"enabled": true}`
alone still works and means borderline mode.

LLM-judge calls per run: before, 24 every night (168 a week). Now 5 Monday to Saturday
and 24 on Sunday (54 a week). The main evaluation's own calls are unchanged.

The report's `judge_calibration` records `mode`, `items_total`, `items_selected`,
`items_judged`, `items_skipped` (with the ids and reasons in `skipped`) and
`model_calls`, and gives the agreement with the labels over the judged items only, per
category, with the ids it got wrong. The summary says "n of N items judged". It is
reported, not gated, and it never changes the run's status. A judge call still rate
limited (HTTP 429/503) after the retries stops the judge pass: that item is marked
`rate_limited`, the rest `not_run_after_rate_limited`, and none counts as a
disagreement. An exhausted budget (`budget_exhausted`) or another provider error stops
it the same way.

To run a full judge pass by hand: Actions, "Nightly Live LLM Evaluation", Run workflow,
judge mode `full`. Locally: `python ai-engine/run_live_llm_eval.py --judge-mode full`.

**Mock-vs-live parity.** A CI test runs the same evaluation code twice: once with the
offline fake provider and once with the real Gemini provider class against a fake HTTP
API (no network). The two reports must have identical schemas and scores, and the live
path must send the configured seed and temperature and record the reported model version.

## Multi-agent handoff and tool-call harness

`evaluate_multi_agent_handoffs` in `ai-engine/agent_evaluation.py` runs a three-agent
pipeline (triage, defect RCA, reporter) over three scenarios and scores the recorded
trace for: the right tools called (and only tools each agent may use), valid arguments
(required, typed, non-empty, no unknown ones), call order, handoff context (the receiver
got every key it needs) and the final diagnosis.

This is a deterministic harness, not a live-agent benchmark: the agents are rule-based,
the tools read fixed synthetic data and no model is called. Its value is the evaluator:
tests break one thing at a time in a good trace and check that the evaluator names it.
A real LLM-driven orchestrator can be scored later by producing the same trace format.
