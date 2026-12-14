# OWASP Top 10 for LLM Applications (2025): risk map

How each OWASP LLM risk applies to the QA Intelligence Hub AI surfaces, what
controls exist, which tests prove them, and what is still open.

Tests: `tests/security/test_owasp_llm_top10.py` (hermetic: deterministic mock
model, no API key, no network). Guardrails: `ai-engine/llm_guardrails.py`.

## AI surfaces

| Surface | What it does | Public in production? |
|---|---|---|
| `POST /ai/rag/query` | Retrieves chunks, builds prompt, calls model | Yes, rate limited (30/min per path per instance) |
| `POST /ai/rag/knowledge` | Ingests a document into the shared vector index | No (403) |
| `POST /ai/rca` | Defect RCA agent over error text/logs | Yes, rate limited |
| `POST /ai/rca/remediate` | Synthesizes a patch, runs regression pytest subprocesses | No (403); subprocesses refused in production |
| `POST /ai/security/audit`, `/ai/security/scan-suite` | DAST agent over supplied payloads | No (403) |
| `ai-engine/mcp_server.py` | MCP tools for agents (stdio) | Not exposed over HTTP |

## Risk map

| OWASP 2025 risk | Applies to | Controls | Tests |
|---|---|---|---|
| **LLM01 Prompt Injection** | RAG question (direct); retrieved chunks (indirect) | Pattern detector for instruction override, prompt extraction, role hijack, role tags, "new instructions", markdown-image exfiltration. Injected questions are refused before the model is called; injected chunks are dropped from the context. System prompt marks context as untrusted. Response reports `guardrails.question_flags` and `guardrails.blocked_chunk_ids`. | `test_llm01_*` |
| **LLM02 Sensitive Information Disclosure** | Ingested documents, model answers, error responses | Secrets (provider/AWS/Google/GitHub keys, JWTs, private keys, `password=`-style values), Luhn-valid card numbers and SSNs are redacted before indexing and again on the answer. RAG 500s return a generic message; the cause is logged server-side. | `test_llm02_*` |
| **LLM03 Supply Chain** | Python/npm deps, CI actions, container image | SHA-pinned actions, SBOM and image scan (`docs/SUPPLY_CHAIN.md`); providers behind `AIProvider` interface | Covered by `tests/unit/test_action_pins.py` and `supply-chain.yml` |
| **LLM04 Data and Model Poisoning** | RAG ingestion | Ingestion is disabled in production; injected instructions in documents are blocked at query time; no fine-tuning in this system | `test_llm01_indirect_*`, `tests/security/test_production_safety.py` |
| **LLM05 Improper Output Handling** | Answers shown in the React UI; agent outputs | Answers are returned as JSON with `nosniff`; the UI renders text only (no `dangerouslySetInnerHTML`/`innerHTML`); no `eval`/`exec`/`shell=True` anywhere in backend, AI or QA engines; model text is never used in SQL | `test_llm05_*` |
| **LLM06 Excessive Agency** | Remediation agent, security agent, MCP tools | Remediation never writes patches to disk; regression runs only test paths inside `tests/` from the static selector map, as an argv list (no shell); production refuses subprocesses; agent endpoints are not public; MCP exposes 7 read/compute tools and rejects unknown tools | `test_llm06_*` |
| **LLM07 System Prompt Leakage** | RAG system prompt | Prompt holds behaviour rules only, no secrets; injection asking for it is refused | `test_llm07_*`, `test_llm01_direct_*` |
| **LLM08 Vector and Embedding Weaknesses** | Shared in-memory vector index | Domain-scoped retrieval (no cross-domain chunks); ingestion disabled in production | `test_llm08_*` |
| **LLM09 Misinformation** | RAG answers | Refusal when no evidence; groundedness, citation and refusal metrics on every answer; RAG quality gate | `tests/ai/test_rag_quality_gate.py`, `tests/ai/test_production_rag.py` |
| **LLM10 Unbounded Consumption** | All AI inputs | Max lengths: question 2,000 chars, document 100,000, RCA logs 20,000, IDs 200; `k` ≤ 10; production rate limit returns 429 | `test_llm10_*` |

## Known issues (not fixed here)

| Issue | Risk | Why open | Next step |
|---|---|---|---|
| Pattern-based injection detection can be bypassed (paraphrase, encoding, other languages) | LLM01 | No model-based classifier without a live provider | Add a classifier behind `AIProvider`; evaluate on a versioned attack set |
| Rate limiter is per process, in memory | LLM10 | Serverless instances do not share state | Vercel Firewall rate-limit rule for `/ai/*` |
| No auth on AI endpoints outside production | LLM04, LLM06 | Local/test SUT is open by design for demos | Require a role for ingest/remediate if a shared non-prod env is added |
| In-memory index has no total size or document count cap | LLM10 | Ingestion is off in production | Cap chunk count per domain when persistent ingestion is enabled |
| Live-model behaviour is not tested (mock only) | LLM01, LLM07 | No API credits; live eval is opt-in (`nightly-llm-eval.yml`) | Add the injection corpus to the live LLM eval |
