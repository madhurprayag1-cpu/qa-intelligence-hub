# Nightly checks

This page covers two of the scheduled GitHub Actions workflows. They run outside
the pull-request CI so that PR feedback stays fast. Neither is a required PR
check, and neither targets a deployed environment. [ALERTING.md](ALERTING.md)
lists the other scheduled workflows. `load-stress-soak.yml` has no schedule: it
starts by hand only and had no run on GitHub on 25 Dec 2026. The numbers in
[PERFORMANCE.md](PERFORMANCE.md) come from a local run.

| Workflow | Schedule (UTC) | Default state | Evidence artifact |
|---|---|---|---|
| `.github/workflows/nightly-performance.yml` | 02:17 daily + manual + PRs that change the scenario, thresholds, gate or workflow | On | `nightly-performance-evidence` |
| `.github/workflows/nightly-llm-eval.yml` | 03:43 Mon-Sat (judge borderline) + 04:13 Sun (full judge) + manual | Off (opt-in) | `live-llm-eval-evidence` |

Both write a verdict to the job summary and upload JSON evidence that records
the tested revision (`GITHUB_SHA`) and run ID.

## Performance smoke

What runs: `tests/performance/locustfile.py` (search, ancillary catalog,
booking + payment, quality-gate evaluation) against the SUT started on the
runner with an ephemeral Postgres service, migrated and seeded with synthetic
data. The passenger token comes from `/auth/demo-session`, so the scenario
holds no credentials.

Thresholds: `.qa/perf-thresholds.json`, one profile per load shape. Each
profile sets the Locust load (`users`, `spawn_rate`, `run_time`) and limits for
the aggregate and for each endpoint: `max_p50_ms`, `max_p95_ms`, `max_p99_ms`,
`max_failure_ratio`, `min_requests`, `min_rps`. Pick a profile with the
`profile` input of a manual run.

Gate: `qa-engine/perf_gate.py check` reads Locust's `*_stats.csv`. It fails
(exit 1) when a limit is breached, and also when an endpoint that has limits
recorded no requests, because missing evidence is not a pass. Bad input exits 2.

Run locally:

```bash
export PYTHONPATH=.:backend:qa-engine:ai-engine
uvicorn app.main:app --app-dir backend --port 8000 &
locust -f tests/performance/locustfile.py --headless --host http://127.0.0.1:8000 \
  -u 10 -r 5 -t 60s --csv perf/locust --exit-code-on-error 0
python qa-engine/perf_gate.py check --stats-csv perf/locust_stats.csv --profile nightly-smoke
```

Limits: a GitHub-hosted runner is shared hardware, so the thresholds catch
large regressions (for example an N+1 query or a lock), not small ones. The
SUT and Locust share one machine.

## Live LLM evaluation (opt-in)

What runs: `ai-engine/run_live_llm_eval.py` sends the versioned RAG benchmark
(`ai-engine/rag_dataset.py`) through the same retrieval as the hermetic
benchmark, but generates answers with a real model through the provider
abstraction. It reuses the hermetic benchmark's per-case checks
(`run_rag_benchmark.score_case`), so the only difference is the model.
Questions with no indexed evidence are refused by retrieval and cost nothing.
Answers are not stored in the report, only scores.

Configuration: `.qa/live-llm-eval.json` holds the provider, model, price per
million tokens, budget per run (default 0.25 USD), and the thresholds. A model
with no price entry is refused. Prices are owner-maintained: check the
provider's price page before enabling a model.

Budget: before each call the run reserves the worst case (estimated prompt
tokens plus `max_output_tokens`). If that would exceed the budget the run stops
with `budget_exhausted` and lists the cases it did not run. `max_output_tokens`
is 1024, the output cap that the Claude and OpenAI providers send. Gemini gets a
cap of 4096, because its cap also counts thinking tokens, so one Gemini answer
can use more than was reserved. The run therefore also stops as soon as recorded
spend passes the budget: the overshoot is at most one response. Token counts are
character-based estimates, so the reported cost is an estimate, not an invoice.

Default provider: Gemini on the free tier of the Gemini API, model
`gemini-3.1-flash-lite`. The key comes from Google AI Studio and needs no card;
on the free tier the real cost is zero. If the key's Google project has billing
turned on, the estimate can undercount, because thinking tokens are billed as
output but not estimated. Gemini 3 models are meant to run at temperature 1.0
(lower values can make them loop), so the config sets `temperature` to 1.0 for
Gemini.
`gemini-2.5-flash` is no longer the default because Google limits 2.5 models to
past users and new keys get HTTP 404. `gemini-3.1-flash-lite` is scheduled to
shut down on 2027-05-07; its successor is `gemini-3.5-flash-lite`, which needs a
price entry before it can be selected.

Rate limits: free tiers cap requests per minute (the exact limits for a key are
shown in AI Studio). `min_seconds_between_calls` (5 s for Gemini, about 12
requests a minute) paces the calls, so a full run takes a few minutes. A call
rejected with HTTP 429 (rate limited) or 503 (model overloaded) is retried
`rate_limit_retries` times (2) after `rate_limit_wait_seconds` (30 s); an error
that persists, for example a daily quota that is used up, ends the run as
`provider_error`. The report counts the
retries under `usage.rate_limit_retries`.

Outcomes and exit codes:

| Status | Exit | Meaning |
|---|---|---|
| `passed` | 0 | All thresholds met |
| `skipped` | 0 | No API key; nothing was called. Not a pass. |
| `failed` | 1 | A threshold was missed |
| `budget_exhausted` | 1 | Budget reached before all cases ran |
| `provider_error` | 1 | A model call failed. Reports the HTTP status plus the provider's error type and message (redacted, at most 200 characters); no URLs or keys are logged |
| configuration error | 2 | Unknown provider, unpriced model, or invalid budget |

To enable it (repository owner):

1. Add the provider's key as a repository secret. For the default (Gemini),
   create a free key at aistudio.google.com and save it as `GEMINI_API_KEY`
   (Settings > Secrets and variables > Actions > New repository secret). Other
   providers use `ANTHROPIC_API_KEY` or `OPENAI_API_KEY`.
2. Optionally set repository variables `LIVE_LLM_EVAL_PROVIDER`
   (`gemini` by default, model `gemini-3.1-flash-lite`; `claude` uses
   `claude-haiku-4-5`), `LIVE_LLM_EVAL_MODEL` and `LIVE_LLM_EVAL_BUDGET_USD`.
3. Run the workflow once manually, then set the repository variable
   `LIVE_LLM_EVAL_ENABLED` to `true` to turn on the nightly schedule.

Secrets are exposed only to runs of the default branch.

Troubleshooting `provider_error`: the reason shows the provider's own error.
A 401 means the key is wrong or revoked; with Gemini a wrong key shows as a
400 "API key not valid", and a 403 means the key's project has no access. A 404 on a Gemini model
usually means the model is not available to new keys (as with the 2.5 models).
A 429 that survives the retries means the free-tier quota is used up. A 400 on a well-formed request is
usually an account problem shown in the message, such as an exhausted credit
balance or a key from a workspace without access; fix it in the provider's
console, not in the code.

What the scores mean (same in the hermetic benchmark and the live run):

| Metric | Gated | How it is computed |
|---|---|---|
| `groundedness` | aggregate only | Claim level: the answer is split into sentences; a sentence counts as supported when at least 75% of its claim words are in the retrieved context, every number in it matches a context number exactly (`4` also matches `four`), and every negation is in the context. `not`, `no`, `non`, `never` and `n't` count as one negation, and the context is checked as a whole, so a negated claim is not caught when the context negates something else. A leading "Yes,"/"No." is not a claim, and a sentence that only says the context is silent ("The context does not specify ...") is not scored unless it also states a number the context lacks. Score = supported sentences / scored sentences. |
| `term_groundedness` | per case | The older word-overlap score (distinct claim words found in the context). Each answerable case's `min_groundedness` check still uses it (the case report's `min_groundedness_metric` says so), so the nightly pass rate is unchanged; one invented sentence barely moves it. |
| `fact_recall` | no | Share of the case's `expected_facts` that the answer states. Each case has a `reference_answer` written from its corpus document; `tests/ai/test_rag_reference_answers.py` checks every fact against the document text. Missing facts are listed per case as `missing_facts` (labels from the dataset, never the answer). |
| `retrieval_recall_at_k`, `retrieval_mrr` | no | Document-level recall@3 and MRR of the retrieved chunks against the case's expected source document. |
| `context_relevance`, `citation_accuracy`, `truthful_refusal` | yes | Unchanged. |

Fact recall and the retrieval metrics exist only for answerable cases, so their
averages are over those cases. They are reported, not gated: thresholds can be
added to `.qa/live-llm-eval.json` once a few nightly runs show their normal range.

Limits: all metrics are deterministic and lexical (no LLM judge), so a correct
but heavily paraphrased answer can score lower than it deserves; for example
"inspects" is not matched to "inspection". The live thresholds are therefore
lower than the hermetic ones and live in their own config. Retrieval in both
runs uses the hashed-term mock embedder (`MockEmbeddingProvider`): the backend
has no real embedding provider yet, so the retrieval metrics measure that
embedder, not a production one. The report's `metadata.embedding_provider`
says so.

Claude 5.x models are not priced in the config yet: they reject the
`temperature` that `ClaudeProvider` sends and can return thinking blocks before
the text block, which the provider does not parse. Using them needs a provider
change first (application code, so it needs owner review). An unexpected
response shape is reported as `provider_error`, not a crash.
