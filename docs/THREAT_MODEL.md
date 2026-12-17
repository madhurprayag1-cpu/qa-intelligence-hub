# Threat Model (STRIDE)

**Scope:** the FastAPI backend (`backend/app`), its Vercel entry point (`api/index.py`),
the React frontend's handling of tokens (`frontend/src/api.ts`), the AI provider
calls (`backend/app/core/ai_provider.py`), and the GitHub Actions workflows.
**Verified against:** commit `7f3ad30` (2026-12-14); identity and authorization rows re-checked for roadmap P1-6 (bearer token only, staff roles) on 2026-12-15. Every statement below cites the
code or test it was read from. This is a design review, not a penetration test.
**Companion:** [`ASVS_MAPPING.md`](ASVS_MAPPING.md) maps the same evidence to
OWASP ASVS 4.0.3. Route-level policy is owned by
[`SECURITY_ENDPOINT_INVENTORY.md`](SECURITY_ENDPOINT_INVENTORY.md); LLM risks by
[`security/OWASP_LLM_TOP10.md`](security/OWASP_LLM_TOP10.md).

## 1. System and data

The hub is a public portfolio demo. All business data is synthetic (demo users in
`DEMO_USERS`, `backend/app/core/auth.py`; seeded catalogs; healthcare, fintech,
telecom and ecommerce "systems under test"). Several routers contain **intentional
defects** that a caller can switch on with the `X-Simulate-Defect` header, so QA
tests can prove they detect them (for example `HealthcareDefectType` in
`backend/app/routers/healthcare.py`).

Two runtime modes matter for every threat below:

| Mode | How it is selected | What changes |
|---|---|---|
| **Protected** (public demo) | `is_production_runtime()` is true when `ENVIRONMENT` is `production`/`prod` **or** `VERCEL_ENV` is `production`/`preview` (`backend/app/core/production_safety.py`) | `ProductionSafetyMiddleware` denies all writes except an allowlist of 12 POST paths, returns 404 for sensitive GETs, strips `X-Simulate-Defect`, `X-User-Role`, `X-User-Id`, and rate-limits public POSTs. `get_current_domain_user` requires a bearer token. Startup DDL is skipped. |
| **Local / CI** | Anything else (default `environment="development"`, `backend/app/core/config.py`) | No access policy beyond each route's own dependencies. Those dependencies are the same as in protected mode: every write and sensitive read needs a bearer token (401 without), staff routes need their role (403 otherwise), and `X-User-Role` / `X-User-Id` never create an identity (roadmap P1-6). `/auth/login` works with the demo accounts. Defect injection works. |

Assets, highest value first: `JWT_SECRET`; AI provider keys (`GEMINI_API_KEY`,
`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`); `DATABASE_URL`; CI secrets
(`CI_POSTGRES_*`, `SLACK_WEBHOOK_URL`, provider keys in `nightly-llm-eval.yml`);
synthetic personal-style records (patients with SSN fields, bank accounts,
bookings, payments); integrity of quality-gate history; availability of the demo.

## 2. Trust boundaries

| ID | Boundary | Crossed by |
|---|---|---|
| TB1 | Internet / browser to API | All HTTP calls; `CORSMiddleware` then `ProductionSafetyMiddleware` then `ObservabilityMiddleware` (outermost first, confirmed from `app.user_middleware`) |
| TB2 | Anonymous to authenticated identity | Bearer JWT only (`decode_access_token` via `get_current_user` / `get_current_domain_user`), in every runtime |
| TB3 | Role to role and owner to owner (authorization) | `require_roles`, per-router role and `owner_user_id` checks |
| TB4 | API to database | SQLAlchemy ORM via `get_db`; `DATABASE_URL` from env |
| TB5 | API to third-party LLM providers | `httpx` calls in `ai_provider.py`; prompts built from user text and RAG chunks |
| TB6 | Browser storage | JWT in `localStorage` key `qa_auth_token` (`frontend/src/api.ts`) |
| TB7 | Source / CI / deploy pipeline | GitHub Actions (production migrations only in the dispatch-only `migrate-production.yml`, secret `PRODUCTION_DATABASE_URL`), Vercel build (no migrations), Render (`render.yaml`) |

## 3. STRIDE per boundary

Status words: **Mitigated** (control in code and a test), **Partial** (control
exists but with a stated hole), **Open** (no control).

### TB1 Internet to API

| STRIDE | Threat | Control and evidence | Status |
|---|---|---|---|
| S | Cross-origin site calls the API with the user's credentials | Exact origin list, `allow_credentials=False`, no wildcard regex (`backend/app/main.py`); `test_cors_does_not_trust_arbitrary_vercel_subdomains` | Mitigated |
| T | Anonymous caller writes or mutates shared state | Protected mode denies `PUT/PATCH/DELETE` and any POST not in `PUBLIC_READ_ONLY_POST_PATHS`; `test_production_blocks_booking_and_payment_mutations`, `test_production_blocks_persistent_ai_and_qa_operations`, `test_public_post_allowlist_only_contains_documented_post_routes` | Mitigated (protected mode) |
| T | Caller switches on an intentional defect in the public demo | `X-Simulate-Defect` stripped in protected mode; `test_production_disables_intentional_defect_injection` | Mitigated (protected mode) |
| R | Requests cannot be traced | `ObservabilityMiddleware` adds `X-Request-ID` and logs failures. It is the **innermost** middleware, so 403/404/429 answers produced by `ProductionSafetyMiddleware` carry no request ID and are not counted in `RuntimeMetrics`. The client-supplied `X-Request-ID` is accepted unvalidated. | Partial |
| I | Sensitive records read anonymously | `_SENSITIVE_GET_PATTERNS` returns 404 for bookings, payments, healthcare, fintech, ecommerce orders, telecom subscribers, incidents, requirements, runtime metrics (GET and HEAD); `test_sensitive_record_reads_are_not_public`, `test_head_requests_do_not_probe_sensitive_records` | Mitigated (protected mode) |
| I | Stack traces or paths leak on startup failure | `api/index.py` returns a generic 503 with `no-store`; `test_bootstrap_failure_response_is_generic_and_non_cacheable` | Mitigated |
| I | API schema is public | `/docs`, `/redoc`, `/openapi.json` are enabled (FastAPI defaults) and routed in `vercel.json`. Accepted for a portfolio demo; inventory test keeps every route classified (`test_openapi_routes_are_fully_classified_in_security_inventory`) | Accepted |
| D | Flooding public POSTs or `/auth/demo-session` | 30 requests per 60 s per `client.host` + path, **per process** (`ProductionSafetyMiddleware._rate_limited`); `test_public_post_rate_limit_returns_429_and_retry_after`. Serverless instances do not share memory, GETs are not limited, and `request.client.host` may be a proxy address depending on the platform. No app-level body-size cap; `GroundednessRequest.answer/context` have no `max_length`. | Partial |
| E | Caller sets their own role through headers | Identity and role come only from the signed token: `get_current_domain_user` requires a bearer token in every runtime, and protected mode also strips `X-User-Role` / `X-User-Id`; `test_domain_user_outside_production_requires_bearer_token`, `test_domain_user_in_production_requires_bearer_token`, `test_production_domain_identity_cannot_be_forged_with_headers` | Mitigated |
| T | Anonymous caller writes or reads sensitive data off Vercel (Docker, Render, local) | Every write and sensitive read has an auth dependency (roadmap P1-6); `test_p1_6_anonymous_gets_401_off_vercel` asserts an exact 401 on all 45 such routes and `test_authz_matrix` asserts every denial, with no known gaps left | Mitigated |

### TB2 Anonymous to authenticated

| STRIDE | Threat | Control and evidence | Status |
|---|---|---|---|
| S | Forged or tampered token | HMAC-SHA256 over header and payload, `hmac.compare_digest`, algorithm fixed server-side (header `alg` is never read), `exp` required (`decode_access_token`); `test_decode_rejects_tampered_payload`, `test_decode_rejects_signed_token_without_exp_claim`, `test_tampered_jwt_token_rejection` | Mitigated |
| S | Weak or default signing key | In `ENVIRONMENT=production` the key must be 32+ chars and not `change-me` (`_jwt_secret`); `test_jwt_secret_production_validation`. **Gap:** this check reads only `settings.environment`, not `VERCEL_ENV`. On Vercel without `ENVIRONMENT=production`, a short `JWT_SECRET` is accepted, and an empty one falls back to a random per-process key (tokens then fail across instances). | Partial |
| S | Guessing demo passwords | `/auth/login` returns 503 when `ENVIRONMENT` is production and is not in the public POST allowlist, so it is 403 in any protected mode. Locally the passwords are fixed strings in `DEMO_USERS`, compared in plain text, with no lockout. | Mitigated (protected mode); by design locally |
| S | Local identity spoofing | Removed (roadmap P1-6): a caller without a token gets 401 in every runtime, and headers never choose the identity (`get_current_domain_user`; `test_domain_user_outside_production_requires_bearer_token`). The UI gets a passenger token from `/auth/demo-session`; staff actions need `/auth/login`, which works only locally and in CI. | Mitigated |
| R | No record of who logged in | No authentication event logging in `routers/auth.py`. | Open |
| I | Credentials disclosed | `/auth/demo-users` returns role, name, email only, and 404 in production; `test_demo_users_endpoint_never_exposes_credentials` | Mitigated |
| D | Token minting flood | `/auth/demo-session` is rate-limited like other public POSTs (see TB1 D). | Partial |
| E | Long-lived stolen token | 24 h expiry (`TOKEN_EXPIRY_SECONDS`); no server-side revocation or logout; `logout()` only clears the browser copy. | Partial |

### TB3 Authorization (role and owner)

| STRIDE | Threat | Control and evidence | Status |
|---|---|---|---|
| E | Passenger overrides the quality gate | `require_roles(["release_manager","admin"])` on `POST /quality-gate/override`; `test_rbac_passenger_cannot_override_quality_gate` | Mitigated |
| E | Passenger (or the UI's demo session) runs a staff operation | `require_roles` on every staff route (roadmap P1-6): `qa_engineer` for resets, domain switch, orchestrator, stress test, test runner, requirements analysis, observations ingest, the 4 AI admin routes and SWIFT transfers; `qa_engineer` or `release_manager` for quality-gate evaluate and incident resolve; `admin` for product create. A passenger gets 403 (`test_authz_matrix`); the UI then offers a "Sign in as QA engineer" form instead of running the action. | Mitigated |
| E | Admin bypass is implicit | `require_roles` always lets `admin` through even when not listed; `test_require_roles_always_allows_admin` pins this. | Accepted (documented) |
| I | Passenger reads another user's booking or payment | Owner checks in bookings and payments; `test_idor_passenger_cannot_inspect_other_passenger_booking`, `test_passenger_cannot_create_or_read_payment_for_another_users_booking` | Mitigated |
| I | **Full SSN returned by the patient API** | See section 4, finding F1. | Open (local/CI); blocked in protected mode |
| I | **Patient list not scoped when the caller owns no DB rows** | See section 4, finding F2. | Open (local/CI); blocked in protected mode |
| E | Access checks fail open on errors | Healthcare, fintech and other domain routers wrap DB reads in `except Exception: pass` and fall back to in-memory stores. In `get_patient`, if the DB lookup fails the owner check is skipped (it runs only `if db_patient`). | Open (local/CI) |
| E | Role defaults favour access | `get_patient` and `get_account` (fintech) still read `X-User-Role` for a `passenger` token (defaults `practitioner_assigned` / `account_owner`), but only to deny (`unauthorized`, `guest`, ...); it never grants access, and the owner check always runs after it. | Mitigated |

### TB4 API to database

| STRIDE | Threat | Control and evidence | Status |
|---|---|---|---|
| T | SQL injection | SQLAlchemy ORM queries with bound parameters throughout routers; `test_sql_injection_defense` | Mitigated |
| T | Schema changes from request-serving code | Startup DDL runs only outside protected mode (`backend/app/main.py`); `test_deployed_startup_skips_runtime_schema_ddl`. Builds do not migrate; production migrations run only in `migrate-production.yml` (manual dispatch, green-SHA check, `vercel_migrate.py --apply`). | Mitigated |
| I | DB error text leaks values | `DataError` handler returns a fixed 422 and logs only the error class (`backend/app/core/errors.py`) | Mitigated |
| I | Sensitive fields stored unmasked | Patient table stores only `ssn_masked` (`backend/app/models/healthcare.py`); `phone_masked` column is filled with the **raw** phone value in `create_patient` (`phone_masked=phone`). | Partial |
| D | Stalled database hangs requests | Connect timeout and readiness statement timeout (`db_connect_timeout_seconds`, `health_db_statement_timeout_ms` in `config.py`) | Mitigated |

### TB5 API to LLM providers

| STRIDE | Threat | Control and evidence | Status |
|---|---|---|---|
| T | Prompt injection via question or RAG chunk | Guardrails in `ai-engine/llm_guardrails.py`; tests in `tests/security/test_owasp_llm_top10.py`. Owned by `security/OWASP_LLM_TOP10.md`. | Mitigated (see owner doc) |
| I | Provider key exposed to clients | `/qa/ai/providers/status` returns only `configured: bool` (`routers/qa/runtime.py`). | Mitigated |
| I | Gemini key in URL | `GeminiProvider` puts the key in the `?key=` query string. A generic exception's `str(e)` is returned in `AIResponse.text`. No test shows the key reaching a client, but the key travels in a URL that proxies and error messages may record. | Partial |
| D | Unbounded prompt cost | `max_length` caps on RAG and RCA inputs (`routers/ai.py`); 30 s `httpx` timeout | Mitigated (except groundedness inputs, TB1 D) |

### TB6 Browser storage

| STRIDE | Threat | Control and evidence | Status |
|---|---|---|---|
| I | XSS steals the bearer token | Token kept in `localStorage` (readable by any script on the origin). React renders text; no `dangerouslySetInnerHTML` / `innerHTML` in `frontend/src`. `vercel.json` enforces `script-src 'self'` plus the hash of the one inline theme script (with `object-src 'none'`, `base-uri 'self'`, `frame-ancestors 'none'`) on every path except `/docs` and `/redoc`, which keep only `frame-ancestors 'none'` because Swagger UI and ReDoc load CDN and inline scripts; the other directives (`default-src`, `style-src`, `font-src`, `img-src`, `connect-src`, `form-action`) are still report-only. Fonts are self-hosted, so `index.html` loads no third-party CSS. Evidence: `tests/unit/test_vercel_security_headers.py`. | Partial (token still in `localStorage`) |
| T | Clickjacking of API responses | `X-Frame-Options: DENY`, `nosniff`, `Referrer-Policy: no-referrer`, `Permissions-Policy` on API responses (`_secure_headers`); `test_security_headers_are_set_on_public_responses`. `vercel.json` also sets HSTS, `X-Frame-Options: DENY`, `nosniff`, `Referrer-Policy` and `Permissions-Policy` on every path served by Vercel, and CSP `frame-ancestors 'none'`. Unknown non-API paths get a real 404 (`dist/404.html`), not a soft 200 from an SPA catch-all. | Mitigated |

### TB7 Source, CI and deploy

| STRIDE | Threat | Control and evidence | Status |
|---|---|---|---|
| T | Compromised third-party action | Actions pinned to full SHAs with version comments (`qa-engine/action_pins.py`, `tests/unit/test_action_pins.py`); Gitleaks binary checked by SHA-256 in `ci.yml` | Mitigated |
| T | Malicious dependency | `pip-audit`, `npm audit --audit-level=high`, Bandit (`ci.yml` job `security`), SBOM and Grype (`supply-chain.yml`), CodeQL. Scanners are installed with `--upgrade`, so results drift (gap S16). | Partial |
| I | Secret committed to git | Gitleaks with `--redact` on full history (`ci.yml`); `.gitleaksignore` exists. Render keys use `sync: false` / `generateValue` (`render.yaml`). | Mitigated |
| I | Secrets reach untrusted code | `workflow_dispatch` runs of `ci.yml` get throwaway DB credentials, not repository secrets (comment and expressions in `ci.yml`); no `pull_request_target` trigger in any workflow. | Mitigated |
| E | Over-privileged workflow token | Most workflows set `permissions: contents: read` or `{}`. `ci.yml` sets it only on the `security` job; `backend`, `frontend`, `checkpoint` jobs inherit the repository default. `publish-test-evidence.yml` has `contents: write` by design. | Partial |
| E | Unreviewed merge to main | Since Dec 17 2026 the `Protect main branch` ruleset requires 14 checks, including CodeQL (`Analyze (python)`, `Analyze (javascript-typescript)`) and actionlint (`workflow-lint`), plus resolved review threads (gap S17). API fuzz is not required: its workflow runs only when API paths change. | Mitigated (GitHub setting, read Dec 17 2026; not testable from the repo) |

## 4. Known gaps (honest list)

Findings were reproduced with `fastapi.testclient.TestClient` against commit
`7f3ad30` in local mode. In protected mode every route below is blocked by
`ProductionSafetyMiddleware` (POST `/healthcare/patients` is 403; GET
`/healthcare/patients` and `/healthcare/patients/{id}` are 404), so the public
demo does not expose them. They do affect local runs, CI, and any deployment that
is not recognised as protected.

**F1. `GET /healthcare/patients/{id}` returns the full SSN (`ssn_raw`).**
`create_patient` copies the whole request body (`stored = dict(patient_data)`),
adds `ssn_masked`, and keeps the caller's `ssn_raw` field. `FHIRPatient` accepts
the extra field, and the dict is saved in `_PATIENT_STORE`. `get_patient` returns
that in-memory dict unchanged (`if patient: return patient`), so the response has
both `ssn_masked: "***-**-6789"` and `ssn_raw: "123-45-6789"`. The `POST` response
echoes it too. Who can read it: the record owner, any `admin`/`practitioner`
caller, and, when the DB lookup fails (it is wrapped in `except Exception: pass`),
any caller whose role passes the first check, because the owner check runs only
when a DB row was found. This is **not** behind `X-Simulate-Defect`; the
documented defect `PHI_EXPOSURE_UNMASKED_SSN` is a separate, opt-in leak into
`ssn_masked`. `tests/api/test_multidomain_persistence.py` sends `ssn_raw` but only
asserts `ssn_masked`, so no test catches this. Fix direction: drop `ssn_raw` (and
any other raw identifier) before storing, and return an explicit response model.

**F2. `GET /healthcare/patients` falls back to every in-memory patient.**
`list_patients` returns DB rows only `if db_patients:`; when a non-clinician owns
no rows (or the query raises) it returns `list(_PATIENT_STORE.values())` with no
owner filter. Reproduced: user 101 creates a patient with `ssn_raw`; user 555
(`passenger`) lists patients and receives user 101's record including
`ssn_raw`. The same fall-back shape exists in `list_observations` and
`list_appointments` (return the whole store).

**F3. Raw phone stored in `phone_masked` column.** `create_patient` writes the
unmasked `telecom` phone into `HealthcarePatientModel.phone_masked`, and
`list_patients` returns it as `phone`.

**F4. JWT secret strength check ignores `VERCEL_ENV`.** See TB2 S.

**F5. No server-side token revocation**; 24 h tokens stay valid after logout.

**F6. Rate limiting is per process and covers only public POSTs** in protected
mode; relies on Vercel Firewall for real limits (stated in
`production_safety.py` docstring and `SECURITY_ENDPOINT_INVENTORY.md`).

**F7. Bearer token in `localStorage`.** Partly mitigated: `vercel.json` sets
HSTS and enforces CSP `script-src` (except `/docs` and `/redoc`); the other
CSP directives are still report-only.

**F8. Access checks fail open on exceptions** in domain routers (TB3 E).

**F9. Blocked requests are not logged** with a request ID (TB1 R); no
authentication event log (TB2 R).

**F10. Gemini API key sent as a URL query parameter** (TB5 I).

**F11. `ci.yml` jobs other than `security` have no explicit `permissions`.**

## 5. Assumptions

- The public deployment is always in protected mode. On Vercel this rests on
  `VERCEL_ENV`; on Render on `ENVIRONMENT=production` (`render.yaml`). If a
  deployment matches neither, every local-mode risk above becomes public.
- TLS termination, HSTS on platform domains, and edge rate limiting are provided
  by Vercel / Render and are not visible in this repository.
- All data is synthetic; findings are rated as if it were real, because the
  project demonstrates production patterns.

## 6. Keeping this current

Re-verify when `auth.py`, `production_safety.py`, `main.py` middleware, a
router's auth dependency, or a workflow's `permissions` changes. Update the
"Verified against" commit at the top.
