# Nightly checks

Two scheduled GitHub Actions workflows run outside the pull-request CI so that
PR feedback stays fast. Neither is a required PR check, and neither targets a
deployed environment.

| Workflow | Schedule (UTC) | Default state | Evidence artifact |
|---|---|---|---|
| `.github/workflows/nightly-performance.yml` | 02:17 daily + manual + PRs that change the scenario, thresholds, gate or workflow | On | `nightly-performance-evidence` |
| `.github/workflows/nightly-llm-eval.yml` | 03:43 daily + manual | Off (opt-in) | `live-llm-eval-evidence` |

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
with `budget_exhausted` and lists the cases it did not run. `ClaudeProvider`
caps output at 1024 tokens, so for Claude the reservation is a hard bound. The
Gemini and OpenAI providers send no output cap, so the run also stops as soon
as recorded spend passes the budget: the overshoot is at most one response. Token counts are
character-based estimates, so the reported cost is an estimate, not an invoice.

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

1. Add the provider's key as a repository secret: `ANTHROPIC_API_KEY`,
   `GEMINI_API_KEY` or `OPENAI_API_KEY`.
2. Optionally set repository variables `LIVE_LLM_EVAL_PROVIDER`
   (`claude` by default, model `claude-haiku-4-5`), `LIVE_LLM_EVAL_MODEL` and
   `LIVE_LLM_EVAL_BUDGET_USD`.
3. Run the workflow once manually, then set the repository variable
   `LIVE_LLM_EVAL_ENABLED` to `true` to turn on the nightly schedule.

Secrets are exposed only to runs of the default branch.

Troubleshooting `provider_error`: the reason shows the provider's own error.
A 401 means the key is wrong or revoked. A 400 on a well-formed request is
usually an account problem shown in the message, such as an exhausted credit
balance or a key from a workspace without access; fix it in the provider's
console, not in the code.

Limits: the groundedness and relevance metrics are lexical, so a correct but
heavily paraphrased answer can score lower than it deserves. The live
thresholds are therefore lower than the hermetic ones and live in their own
config.

Claude 5.x models are not priced in the config yet: they reject the
`temperature` that `ClaudeProvider` sends and can return thinking blocks before
the text block, which the provider does not parse. Using them needs a provider
change first (application code, so it needs owner review). An unexpected
response shape is reported as `provider_error`, not a crash.
