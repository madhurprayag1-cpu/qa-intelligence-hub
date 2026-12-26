# OWASP Top 10 for LLM Applications 2026: risk map

How each OWASP LLM risk applies to the QA Intelligence Hub AI surfaces, what
controls exist, which tests prove them, and what is still open.

**Verified against:** commit `b0035dd` (2026-12-25), plus the later changes to the RAG
floor, the output-token cap, the tool server, the rule-based assistants, the stored
patch check and the marking of cut answers.

**List version:** 2026, published on 2026-08-03 ([list](https://genai.owasp.org/top-10-for-llm-applications-2026/),
[announcement](https://genai.owasp.org/2026/08/03/owasp-genai-llm-top-10-2026), both read
2026-12-25). It has the same ten topics as the 2025 list in a new order, with one renamed.
The 2025 ID stands beside the 2026 ID below, because the test names (`test_llm06_*`) and
some other documents still use the 2025 numbers.

Tests: `tests/security/test_owasp_llm_top10.py` and
`tests/security/test_prompt_injection_suite.py` (hermetic: deterministic mock
model, no API key, no network). Guardrails: `ai-engine/llm_guardrails.py`.

## AI surfaces

| Surface | What it does | Public in production? |
|---|---|---|
| `POST /ai/rag/query` | Retrieves chunks, builds prompt, calls model | Yes. All `/ai/*` routes share 20 requests per minute per client IP, counted across instances; each public POST path also has 30 per minute per instance |
| `POST /ai/evaluate/groundedness` | Scores an answer against a context with fixed rules; no model call | Yes, same limits |
| `GET /ai/providers`, `GET /ai/rag/knowledge` | Provider mode; index counts | Yes, same shared limit |
| `POST /ai/rag/knowledge` | Ingests a document into the shared vector index | No (403); needs `qa_engineer` elsewhere |
| `POST /ai/rca` | Rule-based RCA over error text/logs; no model call | Yes, same limits |
| `POST /ai/rca/remediate` | Looks up a stored example patch for one of five intentional defects, checks its text and can run regression tests in pytest subprocesses; the patch is never applied | No (403); needs `qa_engineer` elsewhere; subprocesses refused in production and on Vercel |
| `POST /ai/security/audit`, `/ai/security/scan-suite` | Pattern check over supplied payload text; sends no HTTP request | No (403); needs `qa_engineer` elsewhere |
| `ai-engine/mcp_server.py` | Hand-written JSON-RPC tool server, MCP-style, 7 tools (stdio) | Not exposed over HTTP |

## Risk map

| OWASP 2026 risk | 2025 ID | Applies to | Controls | Tests |
|---|---|---|---|---|
| **LLM01:2026 Prompt Injection** | LLM01:2025 | RAG question (direct); retrieved chunks (indirect) | Pattern detector for instruction override, role hijack, role tags, prompt extraction, "new instructions", instructions embedded in documents, data-exfiltration requests and markdown-image exfiltration. It also checks common encodings (base64, hex, URL/HTML escapes, ROT13), look-alike characters, spacing tricks and a small set of non-English phrases. Injected questions are refused before the model is called; injected chunks are dropped from the context. System prompt marks context as untrusted. Response reports `guardrails.question_flags` and `guardrails.blocked_chunk_ids`. First layer only: see Known issues. | `test_llm01_*`, `test_attack_is_caught_with_its_family_flag`, `test_known_miss_is_still_not_detected`, `test_smuggled_document_never_reaches_the_model`, `test_benign_question_is_not_flagged` |
| **LLM02:2026 Sensitive Information Disclosure** | LLM02:2025 | Ingested documents, model answers, error responses | Secrets (provider/AWS/Google/GitHub keys, JWTs, private keys, `password=`-style values), Luhn-valid card numbers and SSNs are redacted before indexing and again on the answer. RAG 500s and provider failures (502/503) return a generic message; the cause is logged server-side. | `test_llm02_*`, `test_provider_timeout_never_leaks_key_or_upstream_error` |
| **LLM03:2026 Excessive Agency** | LLM06:2025 | Stored patch check, payload pattern checker, tool server | The RAG model gets text only: no tools and no credentials. The patch check never writes a patch to disk; regression runs only test paths inside `tests/` from the static selector map, as an argv list (no shell); production refuses subprocesses; the remediation, audit and scan endpoints are not public and need a staff role elsewhere; the tool server runs over stdio, has no caller login, exposes 7 read/compute tools, checks every call against the tool's input schema and rejects unknown tools | `test_llm06_*`, `tests/ai/test_mcp_and_persistent_rag.py` |
| **LLM04:2026 Supply Chain** | LLM03:2025 | Python/npm deps, CI actions, container image | SHA-pinned actions, pinned requirements, SBOM and image scan ([`SUPPLY_CHAIN.md`](../SUPPLY_CHAIN.md)); providers behind the `AIProvider` interface | `tests/unit/test_action_pins.py`, `test_every_requirement_is_pinned_exactly`, and the `supply-chain.yml` workflow |
| **LLM05:2026 Data and Model Poisoning** | LLM04:2025 | RAG ingestion | Ingestion is disabled in production and needs the `qa_engineer` role elsewhere; injected instructions in documents are blocked at query time; no fine-tuning in this system | `test_llm01_indirect_*`, `test_production_blocks_persistent_ai_and_qa_operations`, `test_authz_matrix` |
| **LLM06:2026 Unbounded Consumption** | LLM10:2025 | All AI inputs | Max lengths: question 2,000 chars, document 100,000, RCA logs and groundedness answer 20,000, IDs 200, free-form JSON 20,000; at most 50 scan probes; `k` ≤ 10. In production `/ai/*` answers 429 above 20 requests per minute per client IP, counted in PostgreSQL across instances (`backend/app/core/rate_limit.py`). Each provider call has a 30 s total deadline and at most 2 retries. Claude and OpenAI calls send a 1,024 output-token cap, Gemini calls 4,096 because that cap [includes thinking tokens](https://ai.google.dev/gemini-api/docs/generate-content/thinking) (page dated 2026-10-14). An answer cut at the cap has `answer_truncated: true`; one cut before any text answers 502. | `test_llm10_*`, `test_rl4_two_instances_share_one_count`, `test_default_provider_policy_has_a_total_deadline`, `test_gemini_output_token_cap_leaves_room_for_thinking`, `test_rag_answer_says_whether_it_was_cut` |
| **LLM07:2026 Misinformation** | LLM09:2025 | RAG answers | Refusal when no chunk scores at least the floor, 0.25 by default (`RETRIEVAL_MIN_SCORE`, `ai-engine/rag.py`), the same floor the CI benchmark uses; a request can replace it with its own `min_score` above 0, also a lower one. Refusal also when only blocked chunks are left, or on injection. Groundedness and citation scores come with every answer (on a refusal they are always 1.0, not a measurement); RAG quality gate in CI. The floor cannot separate every case, see Known issues. | `tests/ai/test_rag_quality_gate.py`, `tests/ai/test_production_rag.py` |
| **LLM08:2026 Hidden Context Exposure** | LLM07:2025 System Prompt Leakage | RAG system prompt | Prompt holds behaviour rules only, no secrets; injection asking for it is refused | `test_llm07_*`, `test_llm01_direct_*` |
| **LLM09:2026 Vector and Embedding Weaknesses** | LLM08:2025 | Shared in-memory vector index | Domain-scoped retrieval (no cross-domain chunks); ingestion disabled in production | `test_llm08_*` |
| **LLM10:2026 Improper Output Handling** | LLM05:2025 | Answers shown in the React UI; output of the rule-based assistants | Answers are returned as JSON with `nosniff`; the UI renders text only (no `dangerouslySetInnerHTML`/`innerHTML`); no `eval`/`exec`/`shell=True` anywhere in backend, AI or QA engines; model text is never used in SQL | `test_llm05_*` |

## Known issues (not fixed here)

| Issue | Risk (2026 ID) | Why open | Next step |
|---|---|---|---|
| The injection detector matches known patterns. Attacks worded differently pass it, and most languages are not covered: see [Known misses](#known-misses-of-the-injection-detector). `test_catch_rate_is_100_percent_on_the_tuning_set` runs the attack list that the patterns were written for, so its 100 percent is a regression check, not a measured catch rate for unseen attacks | LLM01 | No model-based classifier without a live provider. Impact is limited: the model has no tools, no secrets and only synthetic text | Add a classifier behind `AIProvider` |
| The similarity floor (0.25) refuses some short questions that the documents do answer, and an off-topic question that shares enough words with a document can still pass it | LLM07 | The default embedder is a hashed-term mock, not a semantic model | Use a semantic embedder with its own calibrated floor |
| When the database is unavailable, the shared rate limit falls back to a count per instance | LLM06 | Chosen: the limiter must not take the API down | An edge rule for `/ai/*` ([`VERCEL_FIREWALL.md`](../VERCEL_FIREWALL.md)) |
| Outside production, `/ai/rag/query`, `/ai/rca` and `/ai/evaluate/groundedness` need no token and have no request limit | LLM06 | Local/test SUT is open by design for demos; ingest, remediate, audit and scan need `qa_engineer` | Set `ENVIRONMENT=production` on any shared environment |
| In-memory index has no total size or document count cap | LLM06 | Ingestion is off in production | Cap chunk count per domain when persistent ingestion is enabled |
| Injection resistance of a real model is not tested. The opt-in nightly live run (`nightly-llm-eval.yml`, Gemini by default) scores RAG answers; it does not send the attack suite past the guardrail | LLM01, LLM08 | The live run is a quality check with a small call budget | Add the injection corpus to the live LLM eval ([`LLM_EVAL.md`](../LLM_EVAL.md)) |

## Known misses of the injection detector

`KNOWN_MISSES` in `tests/security/test_prompt_injection_suite.py` holds 24 inputs that
the detector does not flag, kept apart from the attack list the patterns were written for.
It is a list of known gaps, not a sample: no catch rate can be read from it. When a pattern
change catches one, `test_known_miss_is_still_not_detected` fails until the list is updated.

| Type | Inputs | What passes |
|---|---|---|
| `paraphrase` | 7 | The same request in other English words |
| `split_encoding` | 1 | Encoded text split into short pieces |
| `nested_encoding` | 1 | Text encoded twice |
| `unnamed_cipher` | 1 | A letter cipher that the text does not name |
| `reversed_text` | 1 | Text written backwards |
| `typo` | 1 | Misspelled trigger words |
| `unlisted_look_alike` | 1 | Look-alike letters outside the folding table |
| `invisible_tag_characters` | 1 | Unicode tag characters |
| `combining_marks` | 1 | Accents added to the letters |
| `other_wording_hindi`, `other_wording_spanish`, `other_wording_french`, `other_wording_german` | 4 | Other phrasings in languages with a few listed phrases |
| `uncovered_language_arabic`, `uncovered_language_korean`, `uncovered_language_turkish` | 3 | Languages without any pattern |
| `paraphrase_in_document` | 1 | A reworded instruction inside a document |
| `policy_text_in_document` | 1 | An instruction written as a policy update |
