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
| Real Gemini embeddings for the live run | Nightly, with the live run | Yes (about 2 batched calls), falls back to the mock | `ai-engine/embedding_eval.py`, `GeminiEmbeddingProvider` in `backend/app/core/ai_provider.py` |
| Embedding path and fallbacks | Every CI run | No (fake HTTP API) | `tests/ai/test_live_llm_eval_embeddings.py`, `tests/unit/test_gemini_embedding_provider.py` |

The nightly runs only on the default branch, only when the repository variable
`LIVE_LLM_EVAL_ENABLED` is `true` (or on a manual run on the default branch), and only
when the provider's key secret is set. Without the key it writes a `SKIPPED` report,
which is not a pass. A manual run dispatched from any other branch gets no provider key:
the `branch-dispatch-refused` job fails it with a notice. Verify eval changes on a branch
with PR CI (`tests/ai`, mocked providers). This file cannot stop a write user from
pushing a different workflow to a branch; to fence the keys fully, the owner can move them
to secrets of a GitHub environment whose deployment branches are limited to the default
branch and add `environment:` to the `live-llm-eval` job (not done: repository setting).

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

`hallucination_rate`, `fact_recall`, `term_groundedness`, retrieval recall/MRR,
`reference_similarity` and `embedding_groundedness` are reported, not gated.

## Live run results (13 to 25 December 2026)

Every run of `nightly-llm-eval.yml` up to 2026-12-25 16:30 UTC. Date, trigger and
conclusion come from the GitHub Actions API; status and cases passed come from the summary
in each job log. Both were read on 2026-12-25. This table is typed by hand and is not
updated automatically.

| Started (UTC) | Run | Trigger | GitHub conclusion | Report status | Cases passed | Note |
|---|---|---|---|---|---|---|
| 2026-12-13 12:38 | [49110543883](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/49110543883) | manual | success | SKIPPED | not run | No provider key was set, so no model was called. Green, but not a pass. |
| 2026-12-13 17:43 | [49142241382](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/49142241382) | manual | failure | PROVIDER_ERROR | 0 of 15 ran | Claude `claude-haiku-4-5`: HTTP 400 on the first case. |
| 2026-12-14 02:59 | [49202199501](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/49202199501) | manual | failure | PROVIDER_ERROR | 0 of 15 ran | Claude `claude-haiku-4-5`: HTTP 400 on the first case. |
| 2026-12-14 15:02 | [49316488635](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/49316488635) | manual | failure | FAILED | 9/15 | First run on Gemini. Below the 0.8 case pass rate. |
| 2026-12-14 15:20 | [49320429989](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/49320429989) | manual | failure | FAILED | 9/15 | Same six cases failed. |
| 2026-12-14 16:11 | [49331421646](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/49331421646) | manual | success | PASSED | 14/15 | First run after the scorer and dataset change in #137. |
| 2026-12-14 20:01 | [49379733975](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/49379733975) | schedule | success | PASSED | 12/15 | Exactly at the 0.8 minimum. |
| 2026-12-16 14:53 | [49825345551](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/49825345551) | schedule | failure | FAILED | 11/15 | Gates scored real-embedding retrieval; see "Retrieval floor". |
| 2026-12-16 16:33 | [49847577609](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/49847577609) | manual, branch | failure | FAILED | 11/15 | Diagnostic run on a branch; same four cases failed. |
| 2026-12-16 16:46 | [49850460572](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/49850460572) | manual, branch | success | PASSED | 15/15 | Branch run with the change merged in #256. |
| 2026-12-17 10:35 | [50033027305](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/50033027305) | schedule | success | PASSED | 15/15 | |
| 2026-12-18 10:04 | [50272357570](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/50272357570) | schedule | success | PASSED | 15/15 | |
| 2026-12-19 09:39 | [50471844194](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/50471844194) | schedule | success | PASSED | 15/15 | |
| 2026-12-20 10:03 | [50611020235](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/50611020235) | schedule | success | PASSED | 15/15 | Sunday run: the LLM judge graded all 24 calibration items. |
| 2026-12-21 11:13 | [50788143863](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/50788143863) | schedule | success | PASSED | 15/15 | |
| 2026-12-22 10:48 | [51038226426](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/51038226426) | schedule | success | PASSED | 15/15 | |
| 2026-12-23 10:56 | [51314955294](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/51314955294) | schedule | failure | PROVIDER_ERROR | 1/15 (14 not run) | Gemini timed out twice on the second case, so the run stopped. |
| 2026-12-24 10:56 | [51570262045](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/51570262045) | schedule | success | PASSED | 14/15 | RAG-PARA-01 failed. |
| 2026-12-25 11:07 | [51775322417](https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/51775322417) | schedule | success | PASSED | 15/15 | |

How to read it:

- 19 runs: 12 green and 7 red on GitHub. One green run was a skip, so 11 runs passed.
- Three red runs were provider errors, not wrong answers. Four red runs scored all 15
  cases and missed the thresholds.
- So 15 runs scored the full set, and 11 of those met the thresholds.
- The runs are not like-for-like. They ran on different commits, and the scorer, the
  retrieval setup and some dataset keywords changed in between (#137 on 2026-12-14, #250
  and #256 on 2026-12-16). Those changes are part of why later runs pass. #256 did not
  change a threshold.
- The set is 15 short questions on synthetic documents, asked once per run. It is a
  regression check, not a measure of how good the model is on real questions.

Not known from this record:

- The exact model version before 2026-12-16: those reports did not record it.
- How the model does on questions written after the documents were fixed: there is no
  held-out question set.
- The answers themselves: reports do not store them. Evidence artifacts are kept for 30
  days, so the detail behind older rows will expire.

**Dataset and documents were aligned.** Commit `4fc56aa` (2026-10-17), which added the
benchmark to the strict gate, also edited three airline documents, one telecom document
and two benchmark questions so that they match. A high score therefore partly reflects
that alignment.

## Reference answers

Each of the 15 cases in `ai-engine/rag_dataset.py` has a `reference_answer` written from
the corpus document it should retrieve (for a refusal case, the expected behaviour and
why no document answers it). Two scores use it:

| Score | How | Cases |
|---|---|---|
| `fact_recall` | share of the case's `expected_facts` (taken from the reference) that the answer states, exact matching | answerable (9) |
| `reference_similarity` | cosine similarity of the answer's embedding to the reference answer's | all 15; a truthful refusal of a refusal case scores 1.0 |

`tests/ai/test_rag_reference_answers.py` checks every reference fact against the corpus.

## Embeddings: real retrieval in the live run

Until gap item M12 the live run retrieved with the hashed-term mock embedder, so real
retrieval was never measured. Now, when `GEMINI_API_KEY` is set, the live run uses real
Gemini embeddings (`GeminiEmbeddingProvider`, Gemini API `batchEmbedContents`, model from
`GEMINI_EMBEDDING_MODEL`, default `gemini-embedding-001`, 768 dimensions), whatever
model answers the questions: for a shadow retrieval that is reported, not gated, and for
the embedding metrics (see "Gated retrieval vs shadow retrieval" below).

* **Up front, one batched call:** the 25 corpus chunks (task type `RETRIEVAL_DOCUMENT`),
  the 15 questions (`RETRIEVAL_QUERY`) and the 15 reference answers
  (`SEMANTIC_SIMILARITY`). The corpus is embedded once per run.
* **After the cases, one batched call:** the answers (`SEMANTIC_SIMILARITY`) and their
  claims (`FACT_VERIFICATION`), for the embedding metrics. Truthful refusals are skipped.
* **Calls per nightly run:** 2 HTTP calls and roughly 60 to 120 texts (a call retried
  after a 429/503 counts again; at most one retry per call, so 4 at worst). Well inside the Gemini free
  tier. The report records `usage.embedding_http_calls` and `usage.embedding_texts`, and
  the job summary prints them.

**Fallback, never a failure.** An HTTP 429, 503, a timeout (connect 3 s, read 15 s) or any
other embedding error falls back to the mock embedder and the run carries on. If it
happens up front, retrieval and the metrics use the mock; if it happens after the cases,
retrieval stayed real and only the embedding metrics use the mock. Vectors of the two
embedders are never compared with each other. The report's `metadata` says what
happened:

| Field | Meaning |
|---|---|
| `embedding_provider` | embedder retrieval used: `gemini:<model>` or `mock_hashed_terms` |
| `embedding_metrics_provider` | embedder the embedding metrics used |
| `embedding_requested` | embedder the run tried to use |
| `embedding_fallback_reason` | why it fell back (for example `rate_limited, HTTP 429`), or `null` |
| `embedding_fallback_stage` | `retrieval` or `metrics`, or `null` |
| `retrieval_min_score` | retrieval similarity floor used |

**Gated retrieval vs shadow retrieval (W22 LE1).** The gates score the retrieval the
deployed app uses: `rag.RAGPipeline` (and so `/ai/rag`) embeds with the hashed-term mock,
so `.qa/live-llm-eval.json` sets `"gated_retrieval_embedder": "mock"` (floor 0.25). Real
Gemini embeddings then run a **shadow retrieval**: every case is retrieved again with real
vectors (the ones embedded up front, no extra HTTP call, no model call) and scored on
retrieval alone: top similarity, refusal at the real floor, citation accuracy, recall@k and
MRR. It is reported, not gated (`report.shadow_retrieval`, the "Retrieval per case" table
and one summary line in the job summary).

**Retrieval floor.** Below the floor the pipeline refuses. Real embeddings score unrelated
texts much higher than the mock, so they need a higher floor; the default is 0.6
(`LIVE_LLM_EVAL_EMBEDDING_MIN_SCORE`). Nightly 49825345551 (2026-12-16) gated on real
retrieval at 0.6 and failed: refusal cases RAG-ADV-02 (top similarity 0.6693) and
RAG-REF-01 (0.6221) retrieved evidence and were answered, and citation accuracy fell to
0.8889. Dispatched run 49847577609 measured every case: the lowest answerable case,
RAG-PARA-01, scores 0.6213, below RAG-ADV-02, so **no floor separates the cases** and a
similarity floor cannot decide those refusals with real embeddings. The shadow summary
checks this every run (`separability`: lowest answerable vs highest refusal case whose
refusal the floor decides; a question the injection guardrail flags is left out) and names
a midpoint floor once one exists. Separability and the floor use the unrounded scores, and
the floor is rounded to the fewest digits that keep it above the highest refusal score and
at or below the lowest answerable score (retrieval keeps scores at or above the floor). Set `gated_retrieval_embedder` to `real` only after the
shadow shows a separating floor with margin, or after the pipeline refuses such requests
by policy rather than by similarity.

**Switches** (repository variables, passed by the workflow): `LIVE_LLM_EVAL_EMBEDDINGS`
(`gemini`, the default, or `mock`), `LIVE_LLM_EVAL_EMBEDDING_MIN_SCORE`,
`GEMINI_EMBEDDING_MODEL`. A bad value is a configuration error (exit 2).

**Embedding metrics** (reported, not gated; compare only runs with the same embedder):

| Metric | How |
|---|---|
| `reference_similarity` | answer vs reference answer, see above |
| `embedding_groundedness` | for each answer claim (the same claims the claim-level `groundedness` scores), the best cosine similarity to any retrieved chunk; mean over the claims. It sits next to the word-overlap scores: it accepts paraphrase, but it cannot see a changed number or a flipped negation, so it does not replace them |

With the mock embedder these two are a hashed-term (lexical) proxy, not semantic scores.

## History and trend

The workflow does not commit results. It keeps a bounded history file
(`live-llm-eval-history.json`, last `history_max_runs` = 30 runs) in the Actions cache
between runs, and copies it into the `live-llm-eval-evidence` artifact of every run.
If the cache is evicted (unused for 7 days), the next run starts a new history and the
summary says so.

Each entry holds: run id, commit, time, status, provider, model, reported model version,
prompt-set hash, sampling, case pass rate and metric scores, per-domain pass rates,
estimated cost, call count, the embedders (`embedding_provider` for retrieval,
`embedding_metrics_provider` for `reference_similarity` and `embedding_groundedness`,
`embedding_fallback` true/false, `embedding_http_calls`; the fallback reason stays in the
report only) and the LLM judge's mode (`judge_mode`), items judged
(`judge_items_judged` of `judge_items_total`), calls and agreement. It never holds
answers, failure reasons or keys. Compare `judge_agreement` only between runs with the
same `judge_mode`: a borderline run judges only the hard items, so its agreement is
lower by design and is not comparable with a full-pass figure.

The job summary has a trend line against the previous scored run (passed or failed;
error and budget runs are kept but skipped for comparison):

```
Trend vs previous run 123 (2026-12-13T03:43:00+00:00): case_pass_rate 0.9 (+0.1), groundedness 0.75 (+0.05), ..., est. cost $0.0120 (previous $0.0100).
```

If the prompt-set hash, the reported model version or the embedder changed, the line says
the comparison is not like-for-like. History entries written before the embedding change
have no `embedding_provider`; they count as `mock_hashed_terms`. The deltas of
`reference_similarity` and `embedding_groundedness` are shown only when the same
embedder scored both runs (`embedding_metrics_provider`); otherwise the line says they
were not compared (for example Gemini on one night and the mock fallback the next, while
retrieval stays on the mock). Entries with `embedding_provider` but no
`embedding_metrics_provider` count as not recorded. To read the history, download the artifact and open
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
| term_groundedness (reported) | 16/24 = 0.667 | 0.6 | changed numbers, negation |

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
scorers disagree with each other). Today 8 of 24 items are borderline (CAL-11 to CAL-18;
CAL-24 is settled since term_groundedness leaves abstention sentences out, W22 LE1). The
order is fixed, no randomness: items the gated groundedness scorer gets wrong first
(CAL-11), then round-robin over categories, so the nightly judges CAL-11, CAL-12, CAL-16,
CAL-13 and CAL-17. If no item is borderline, no judge call is made and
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
