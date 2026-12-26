# Threat Model (STRIDE)

**Scope:** the FastAPI backend (`backend/app`), its Vercel entry point (`api/index.py`),
the React frontend's handling of tokens (`frontend/src/api.ts`), the AI provider
calls (`backend/app/core/ai_provider.py`), and the GitHub Actions workflows.
**Verified against:** the code in the same commit as this file, last checked on
2026-12-25. Every statement below cites the code or test it was read from. This is a
design review, not a penetration test, and it describes the code, not a particular
deployment.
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
| **Protected** (public demo) | `is_production_runtime()` (`backend/app/core/production_safety.py`) fails closed. It is true when `ENVIRONMENT` or `APP_ENV` is set to anything outside the development names (`development`, `dev`, `local`, `test`, `testing`, `ci`), on any Vercel runtime except `vercel dev`, or when a marker of Render, Cloud Run, Fly.io, Railway, Heroku, AWS Lambda or Azure is present (`HOSTED_RUNTIME_MARKERS`); `tests/unit/test_production_detection_fail_closed.py` | `ProductionSafetyMiddleware` denies all writes except an allowlist of 12 POST paths, returns 404 for sensitive GETs, strips `X-Simulate-Defect`, `X-User-Role`, `X-User-Id`, and rate-limits public POSTs. The shared limits on `/ai/*` and `POST /qa/*` apply. Start-up refuses a weak `JWT_SECRET` (`_jwt_secret`) and a `DATABASE_URL` that is not PostgreSQL (`validate_settings`, `backend/app/core/config.py`). |
| **Local / CI** | Every signal above says development (default `environment="development"`, `backend/app/core/config.py`) | No access policy beyond each route's own dependencies. Those dependencies are the same as in protected mode: every write and sensitive read needs a bearer token (401 without), staff routes need their role (403 otherwise), and `X-User-Role` / `X-User-Id` never create an identity (roadmap P1-6). `/auth/login` works with the demo accounts. Defect injection works. |

Assets, highest value first: `JWT_SECRET`; AI provider keys (`GEMINI_API_KEY`,
`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`); `DATABASE_URL`; CI secrets
(`CI_POSTGRES_*`, `SLACK_WEBHOOK_URL`, provider keys in `nightly-llm-eval.yml`);
synthetic personal-style records (patients with masked SSNs, bank accounts,
bookings, payments); integrity of quality-gate history; availability of the demo.

## 2. Trust boundaries

| ID | Boundary | Crossed by |
|---|---|---|
| TB1 | Internet / browser to API | All HTTP calls; `ObservabilityMiddleware`, then `CORSMiddleware`, then `UnhandledErrorMiddleware`, then `ProductionSafetyMiddleware`, then `StrictJsonBodyMiddleware`, then the routes (outermost first, confirmed from `app.user_middleware`) |
| TB2 | Anonymous to authenticated identity | Bearer JWT only (`decode_access_token` via `get_current_user` / `get_current_domain_user`), in every runtime |
| TB3 | Role to role and owner to owner (authorization) | `require_roles`, per-router role and `owner_user_id` checks |
| TB4 | API to database | SQLAlchemy ORM via `get_db`; `DATABASE_URL` from env |
| TB5 | API to third-party LLM providers | `httpx` calls in `ai_provider.py`; prompts built from user text and RAG chunks |
| TB6 | Browser storage | JWT in `localStorage` key `qa_auth_token` (`frontend/src/api.ts`) |
| TB7 | Source / CI / deploy pipeline | GitHub Actions (production migrations only in the dispatch-only `migrate-production.yml`, environment `production-db`, secret `PRODUCTION_DATABASE_URL`), Vercel build (no migrations), Render (`render.yaml`) |

## 3. STRIDE per boundary

Status words: **Mitigated** (control in code and a test), **Partial** (control
exists but with a stated hole), **Open** (no control), **Accepted** (a decision,
with the reason).

### TB1 Internet to API

| STRIDE | Threat | Control and evidence | Status |
|---|---|---|---|
| S | Cross-origin site calls the API with the user's credentials | Exact origin list, `allow_credentials=False`, no wildcard regex (`backend/app/main.py`); `test_cors_does_not_trust_arbitrary_vercel_subdomains` | Mitigated |
| T | Anonymous caller writes or mutates shared state | Protected mode denies `PUT/PATCH/DELETE` and any POST not in `PUBLIC_READ_ONLY_POST_PATHS`; `test_production_blocks_booking_and_payment_mutations`, `test_production_blocks_persistent_ai_and_qa_operations`, `test_public_post_allowlist_only_contains_documented_post_routes` | Mitigated (protected mode) |
| T | Caller switches on an intentional defect in the public demo | `X-Simulate-Defect` stripped in protected mode; `test_production_disables_intentional_defect_injection` | Mitigated (protected mode) |
| R | Requests cannot be traced | `ObservabilityMiddleware` is the outermost middleware, so every answer, including the 403/404/429 answers of `ProductionSafetyMiddleware` and a 500, carries `X-Request-ID`, writes one JSON log line (method, path, status, duration) and counts in `RuntimeMetrics`. A client-supplied ID is kept only if it is 1 to 64 plain characters (`resolve_request_id`); `test_one_log_line_per_request`, `test_invalid_client_request_id_is_replaced`, `test_unhandled_exception_returns_json_500_with_cors_and_request_id` | Mitigated |
| I | Sensitive records read through the public demo | `_SENSITIVE_GET_PATTERNS` matches by path prefix and returns 404 for bookings, payments, healthcare, fintech, ecommerce orders, telecom subscribers, incidents, requirements and runtime metrics (GET and HEAD, with or without a token). The ancillary catalog is the one named exception; `test_sensitive_record_reads_are_not_public`, `test_head_requests_do_not_probe_sensitive_records`, `test_read_policy_covers_every_id_form`, `test_read_policy_covers_every_sensitive_read_in_the_inventory`, `test_ancillary_catalog_stays_public` | Mitigated (protected mode) |
| I | Stack traces or paths leak on failure | `api/index.py` returns a generic 503 with `no-store` when start-up fails; `UnhandledErrorMiddleware` (`backend/app/core/errors.py`) returns a fixed JSON 500; `test_bootstrap_failure_response_is_generic_and_non_cacheable`, `test_unhandled_exception_returns_json_500_with_cors_and_request_id` | Mitigated |
| I | Validation errors repeat the caller's input | The app's own handler (`_request_validation_error`, `backend/app/core/errors.py`) answers a 422 with the field, a message and an error type, and leaves out the submitted `input`; `test_login_422_never_repeats_the_password`, `test_new_line_422_never_repeats_the_identifier`, `test_oversized_password_gets_422_without_echoing_it`. The FHIR checks also name only the field and the rule. Some business-rule messages still name a value the same caller sent, such as an account ID, a product SKU or a seat choice, never a password. | Mitigated |
| I | API schema is public | `/docs`, `/redoc`, `/openapi.json` are enabled (FastAPI defaults) and routed in `vercel.json`. Accepted for a portfolio demo; inventory test keeps every route classified (`test_openapi_routes_are_fully_classified_in_security_inventory`) | Accepted |
| D | Flooding the API | `/ai/*` (every method, 20 per minute) and `POST /qa/*` (30 per minute) are counted per client IP in the PostgreSQL table `rate_limit_counters`, so the budget holds across instances (`backend/app/core/rate_limit.py`); `test_rl4_two_instances_share_one_count`, `test_rl1_ai_budget_is_shared_across_methods_and_paths`, `test_rl2_thirty_qa_posts_pass_the_thirty_first_is_429`, `test_rl5_spoofed_x_forwarded_for_entries_cannot_reset_a_budget`. If the database is unavailable the same limits apply per instance (`test_rl6_missing_table_falls_back_and_never_500s`). Every public POST also has 30 requests per 60 s per `client.host` and path in each process (`_rate_limited`; `test_public_post_rate_limit_returns_429_and_retry_after`); for six paths that is the only app limit (F6). An edge rule of 100 requests per 60 s per IP on the API paths is recorded in [`VERCEL_FIREWALL.md`](VERCEL_FIREWALL.md); it is a platform setting that this repository cannot test. The app has no general request-body size cap (AI text inputs and healthcare bodies have their own). | Partial |
| D | Malformed input causes server errors | A JSON body with NaN, an infinite number or half of a surrogate pair is refused with a 422 before a route reads it (`StrictJsonBodyMiddleware`; `test_every_route_with_a_body_refuses_the_value`), a value the database refuses becomes a 422 (`test_database_value_error_returns_422_and_logs_warning`), and so does the last calendar date in a flight search (`test_last_calendar_date_is_a_client_error`). The healthcare routes also check patient and practitioner IDs for a NUL character, times for a UTC date outside the years 1 to 9999, and an observation code for a null display text, and answer a 422 that names the field (`tests/api/test_healthcare_malformed_values.py`). These tests cover the known kinds of bad value, not every possible one; the `API Fuzz` workflow looks for others and reports them, by default without blocking. | Mitigated |
| E | Caller sets their own role through headers | Identity and role come only from the signed token: `get_current_domain_user` requires a bearer token in every runtime, and protected mode also strips `X-User-Role` / `X-User-Id`; `test_domain_user_outside_production_requires_bearer_token`, `test_domain_user_in_production_requires_bearer_token`, `test_production_domain_identity_cannot_be_forged_with_headers` | Mitigated |
| T | Anonymous caller writes or reads sensitive data off Vercel (Docker, Render, local) | Every write and sensitive read has an auth dependency (roadmap P1-6); `test_p1_6_anonymous_gets_401_off_vercel` asserts an exact 401 on all 43 such routes and `test_authz_matrix` asserts every denial, with no known gaps left | Mitigated |

### TB2 Anonymous to authenticated

| STRIDE | Threat | Control and evidence | Status |
|---|---|---|---|
| S | Forged or tampered token | `decode_access_token` checks, in this order: HMAC-SHA256 signature with `hmac.compare_digest`; header `alg` equal to `HS256` (any other value is 401, and the key and algorithm are never chosen by the token); `exp` present and not passed; `iat` present and not in the future; `nbf`, when present, passed; `iss` and `aud`. `test_decode_rejects_tampered_payload`, `test_header_must_declare_hs256`, `test_decode_rejects_signed_token_without_exp_claim`, `test_wrong_or_partial_issuer_audience_is_rejected`, `test_tampered_jwt_token_rejection`. A token without `iss` and `aud` is refused, and no setting changes that (`test_no_setting_accepts_a_token_without_issuer_and_audience`). | Mitigated |
| S | Weak or default signing key | `_jwt_secret` uses `is_production_runtime()`, the same fail-closed check as the middleware. In protected mode the app refuses to start unless the key has 32+ characters and is neither a documented placeholder nor a known old value; `test_jwt_secret_production_validation`, `test_jwt_secret_check_runs_on_misconfigured_vercel`, `test_jwt_secret_rejects_weak_or_placeholder_values_in_production` | Mitigated |
| S | Guessing demo passwords | `/auth/login` is not in the public POST allowlist, and the route itself also answers 403 when `is_production_runtime()` is true (`routers/auth.py`), so it is 403 in every protected mode; `test_demo_login_is_turned_off_with_403`. Locally the passwords are fixed demo strings kept as plain text in `DEMO_USERS`, compared in constant time (`test_login_compares_passwords_in_constant_time`, `test_unknown_email_still_runs_one_constant_time_compare`), with no attempt limit or lockout. | Mitigated (protected mode); by design locally |
| S | Local identity spoofing | Removed (roadmap P1-6): a caller without a token gets 401 in every runtime, and headers never choose the identity (`get_current_domain_user`; `test_domain_user_outside_production_requires_bearer_token`). The UI gets a passenger token from `/auth/demo-session`; staff actions need `/auth/login`, which works only locally and in CI. | Mitigated |
| R | No record of who logged in | Each login attempt that reaches the route writes one line with its result and request ID (`routers/auth.py`; `test_each_login_attempt_writes_one_line`). It names no account on purpose, so it shows a burst of failures but not whose login failed (F9). | Partly |
| I | Credentials disclosed | `/auth/demo-users` returns role, name and email of the synthetic personas only, never passwords; `test_demo_users_endpoint_never_exposes_credentials`. It is 404 in protected mode (`is_production_runtime()`; `test_routes_follow_the_shared_production_check`). | Mitigated |
| D | Token minting flood | `/auth/demo-session` has the per-process limit only (see TB1 D, F6). | Partial |
| E | Long-lived stolen token | 8 h expiry by default (`DEFAULT_TOKEN_EXPIRY_SECONDS`, `create_access_token`); `JWT_EXPIRY_SECONDS` can set 60 s to 24 h; `test_default_expiry_is_eight_hours`, `test_invalid_or_out_of_range_expiry_falls_back_to_default`. No server-side revocation; `logout()` only clears the browser copy (F5). | Partial |

### TB3 Authorization (role and owner)

| STRIDE | Threat | Control and evidence | Status |
|---|---|---|---|
| E | Passenger overrides the quality gate | `require_roles(["release_manager","admin"])` on `POST /quality-gate/override`; `test_rbac_passenger_cannot_override_quality_gate` | Mitigated |
| E | Passenger (or the UI's demo session) runs a staff operation | `require_roles` on every staff route (roadmap P1-6): `qa_engineer` for telecom reset, orchestrator, stress test, test runner, requirements analysis and engineering plan, observations ingest, the 4 AI admin routes and SWIFT transfers; `qa_engineer` or `release_manager` for quality-gate evaluate and incident resolve; `admin` for product create. A passenger gets 403 (`test_authz_matrix`); the UI then offers a "Sign in as QA engineer" form instead of running the action. | Mitigated |
| E | Admin bypass is implicit | `require_roles` always lets `admin` through even when not listed; `test_require_roles_always_allows_admin` pins this. | Accepted (documented) |
| I | Passenger reads another user's booking or payment | One shared owner check (`assert_owner_or_role`, `backend/app/core/ownership.py`), which answers 404 for a missing record and for someone else's; `test_idor_passenger_cannot_inspect_other_passenger_booking`, `test_passenger_cannot_create_or_read_payment_for_another_users_booking`, `test_non_owner_denial_matches_missing_booking` | Mitigated |
| I | Raw SSN or phone returned by the patient API | `create_patient` removes `ssn_raw` before storing or answering and masks phone numbers; `_patient_resource` returns masked values only; `test_raw_ssn_is_never_returned_by_create_or_read`, `test_patient_record_holds_masked_phone_and_ssn_only`, `test_patient_copy_masks_every_phone_contact_point`. The opt-in training defect `PHI_EXPOSURE_UNMASKED_SSN` still echoes the caller's own value on purpose, outside protected mode only. | Mitigated |
| I | Patient list shows other owners' records | `list_patients`, `list_observations` and `list_appointments` (`routers/healthcare.py`) filter by owner in the query; only `admin` and the clinician roles see all; `test_user_with_no_patients_gets_empty_lists`, `test_observations_without_patient_id_are_scoped_to_the_callers_patients` | Mitigated |
| E | Access checks fail open on errors | Domain routers turn a database error into a 503 and never fall back to an unscoped in-memory list (`_db_unavailable`); `test_database_error_answers_503_not_another_users_data`, `test_database_read_failure_answers_503`, `test_patient_list_outage_fails_closed_without_leaking_other_patients`. Airline routes answer a retryable 503 on an outage and return no data (`test_database_outage_is_a_retryable_503`). | Mitigated |
| E | Role defaults favour access | `get_patient` and `get_account` (fintech) still read `X-User-Role` for a `passenger` token (defaults `practitioner_assigned` / `account_owner`), but only to deny (`unauthorized`, `guest`, ...); it never grants access, and the owner check always runs after it. | Mitigated |

### TB4 API to database

| STRIDE | Threat | Control and evidence | Status |
|---|---|---|---|
| T | SQL injection | SQLAlchemy ORM queries and bound parameters throughout the routers. The ZAP API scan (`dast-zap.yml`, [`DAST.md`](DAST.md)) sends SQL probes over HTTP. `test_sql_injection_defense` sends such text to four lookups that reach the database (flight origin, flight destination, booking reference, quality-gate policy) and checks that it arrives as a bound parameter and is not part of the SQL statement. It does not cover every query. | Mitigated |
| T | Schema changes from request-serving code | The app runs no DDL at start-up in any environment (`lifespan`, `backend/app/main.py`); `test_deployed_startup_skips_runtime_schema_ddl`. Builds do not migrate; production migrations run only in `migrate-production.yml` (manual dispatch, green-SHA check, `vercel_migrate.py --apply`). | Mitigated |
| I | DB error text leaks values | The `DataError` handler returns a fixed 422 and logs only the error class; other failures return fixed 409, 500 or 503 bodies (`backend/app/core/errors.py`); `test_database_value_error_returns_422_and_logs_warning`. The engine sets `hide_parameters`, so SQL parameters stay out of logged errors (`backend/app/db/database.py`). Server logs of unhandled errors do keep the traceback and the driver's message. | Mitigated |
| I | Sensitive fields stored unmasked | The patient table keeps the SSN and phone in masked form only (`create_patient`; `test_patient_record_holds_masked_phone_and_ssn_only`), and checkout masks the shipping phone (`test_checkout_stores_shipping_phone_masked`). Name, birth date and email are stored as sent; `DELETE /healthcare/patients/{patient_id}/personal-data` blanks them (`test_owner_erases_their_patients_personal_data`). | Mitigated for SSN and phone |
| D | Stalled database hangs requests | Connect timeout, readiness statement timeout, and per-transaction statement and idle timeouts (`db_connect_timeout_seconds`, `health_db_statement_timeout_ms`, `db_statement_timeout_ms`, `db_idle_in_transaction_timeout_ms` in `config.py`); `test_business_requests_set_a_statement_timeout` | Mitigated |

### TB5 API to LLM providers

| STRIDE | Threat | Control and evidence | Status |
|---|---|---|---|
| T | Prompt injection via question or RAG chunk | Pattern guardrail in `ai-engine/llm_guardrails.py`; tests in `tests/security/test_owasp_llm_top10.py` and `tests/security/test_prompt_injection_suite.py`. It is a first layer: wording outside the known patterns passes. The model has no tools and the system prompt holds no secrets. Owned by [`security/OWASP_LLM_TOP10.md`](security/OWASP_LLM_TOP10.md). | Partial (see owner doc) |
| I | Provider key exposed to clients | `/qa/ai/providers/status` returns only `configured: bool` (`routers/qa/runtime.py`). | Mitigated |
| I | Provider key in a URL or an error | `GeminiProvider` and the Gemini embedding client send the key in the `x-goog-api-key` header (`ai_provider.py`); `test_gemini_key_travels_in_header_not_url`. Provider failures become a fixed 502 or 503 without key, URL, prompt or upstream body (`_provider_unavailable`, `routers/ai.py`); `test_provider_timeout_never_leaks_key_or_upstream_error`, `test_failure_logs_never_contain_prompt_or_key` | Mitigated |
| D | Unbounded prompt cost | Length caps on every AI text and list input, groundedness included (`routers/ai.py`; `test_llm10_every_ai_text_and_list_input_is_capped`); each provider call has connect and read timeouts, at most 2 retries and a 30 s total deadline (`CALL_DEADLINE_S`; `test_default_provider_policy_has_a_total_deadline`); shared `/ai/*` budget (TB1 D) | Mitigated |

### TB6 Browser storage

| STRIDE | Threat | Control and evidence | Status |
|---|---|---|---|
| I | XSS steals the bearer token | Token kept in `localStorage` (readable by any script on the origin). React renders text; no `dangerouslySetInnerHTML` / `innerHTML` in `frontend/src`. `vercel.json` enforces a full policy, with `script-src 'self'` plus the hash of the one inline theme script, on every path except `/docs` and `/redoc`, which keep only `frame-ancestors 'none'` because Swagger UI and ReDoc load CDN and inline scripts. One directive is looser than planned: the enforced `connect-src` is `'self' https:`, and the strict `'self'` is report-only. Fonts are self-hosted, so `index.html` loads no third-party CSS. Evidence: `tests/unit/test_vercel_security_headers.py`, `tests/ui/csp_enforced.spec.ts`. | Accepted for the demo (F7) |
| T | Clickjacking of API responses | `X-Frame-Options: DENY`, `nosniff`, `Referrer-Policy: no-referrer`, `Permissions-Policy` on API responses (`_secure_headers`); `test_security_headers_are_set_on_public_responses`. `vercel.json` also sets HSTS, `X-Frame-Options: DENY`, `nosniff`, `Referrer-Policy` and `Permissions-Policy` on every path served by Vercel, and CSP `frame-ancestors 'none'`. Unknown non-API paths get a real 404 (`dist/404.html`), not a soft 200 from an SPA catch-all. | Mitigated |

### TB7 Source, CI and deploy

| STRIDE | Threat | Control and evidence | Status |
|---|---|---|---|
| T | Compromised third-party action | Actions pinned to full SHAs with version comments (`qa-engine/action_pins.py`, `tests/unit/test_action_pins.py`); Gitleaks binary checked by SHA-256 in `ci.yml` | Mitigated |
| T | Malicious dependency | `pip-audit`, `npm audit --audit-level=high`, Bandit (`ci.yml` job `security`), SBOM and Grype (`supply-chain.yml`, which fails on a Critical or High that has a fix; `test_grype_gate_fails_on_fixable_high`), CodeQL. The Python scanners are pinned in `backend/requirements-security.txt` (`test_ci_security_tools_are_pinned_not_upgraded`). A finding with no fix available is reported, not blocked. | Mitigated |
| I | Secret committed to git | Gitleaks with `--redact` on full history (`ci.yml`); `.gitleaksignore` exists. Render keys use `sync: false` / `generateValue` (`render.yaml`). | Mitigated |
| I | Secrets reach untrusted code | `workflow_dispatch` runs of `ci.yml` get throwaway DB credentials, not repository secrets (comment and expressions in `ci.yml`); no workflow uses a `pull_request_target` trigger. The production and monitoring database jobs name the environments `production-db` and `db-health`; branch rules on those environments are a GitHub setting this repository cannot show. | Mitigated |
| E | Over-privileged workflow token | Every workflow sets top-level `permissions`. `ci.yml` is `contents: read` for all jobs (`test_ci_has_read_only_top_level_permissions`). Jobs that need more ask for it by name. Every checkout drops the job token, except in the three jobs that push a branch (`qa-engine/action_pins.py`; `test_repository_workflows_are_pinned`). Four workflows can write repository contents by design (`publish-test-evidence.yml`, `qa-value-metrics.yml`, `visual-baselines.yml`, `branch-cleanup.yml`). | Mitigated |
| E | Unreviewed merge to main | Since Dec 17 2026 the `Protect main branch` ruleset requires 14 checks, including CodeQL (`Analyze (python)`, `Analyze (javascript-typescript)`) and actionlint (`workflow-lint`), plus resolved review threads. API fuzz is not required: its workflow runs only when API paths change. | Mitigated (GitHub setting, read Dec 17 2026; not testable from the repo) |

## 4. Known gaps (honest list)

The F numbers stay the same from version to version, so other documents can cite
them. "Protected mode" is defined in section 1.

### Open or partly open

**F5. No server-side token revocation.** A token stays valid until its `exp` (8 h by
default, 24 h at most), also after logout. In protected mode the only token the app
issues is for one synthetic passenger. Real accounts would need revocation.

**F6. Part of the rate limiting is per process.** `/ai/*` and `POST /qa/*` use shared
counters. Six public POST paths have only the per-process limit:
`/auth/demo-session`, `/healthcare/dosage/calculate`, `/fintech/kyc/verify`,
`/fintech/fraud/evaluate`, `/fintech/exchange/calculate` and
`/ecommerce/cart/validate`. Accepted: they are cheap, call no paid service and store
nothing. GET routes outside `/ai/*` have no app limit. The shared counter is a fixed
window, so a client can reach twice the limit across a window edge
([`VERCEL_FIREWALL.md`](VERCEL_FIREWALL.md)). Revisit if one of these paths starts to
write data or call a paid service.

**F7. The bearer token is kept in `localStorage`, and the CSP allows connections to any https host.**
Accepted for this demo, as a decision: in protected mode the token belongs to one
shared synthetic passenger, it cannot write, sensitive reads are 404 even with it, and
an enforced `script-src` limits which scripts can run. Revisit before any real account
exists: then use an `HttpOnly`, `Secure`, `SameSite` cookie with CSRF protection. Of the
CSP, only the strict `connect-src 'self'` is still report-only: the enforced value also
allows `https:` until a deployment with Web Analytics has been watched
([`SECURITY_HEADERS.md`](SECURITY_HEADERS.md)).

**F9. Limited authentication event log.** Blocked requests and login attempts are logged
with a request ID. The login line holds the result, never the account or the password.
Role refusals have no log event of their own, and nothing raises a security alert.

**F14. The prompt-injection guardrail is pattern based.** The kinds of text that it
is known to miss are listed in [`security/OWASP_LLM_TOP10.md`](security/OWASP_LLM_TOP10.md).

### Fixed since the first version of this document (`7f3ad30`, 2026-12-14)

| # | Was | Control now | Test |
|---|---|---|---|
| F1 | The patient API returned the raw SSN | `create_patient` drops `ssn_raw`; `_patient_resource` returns masked values | `test_raw_ssn_is_never_returned_by_create_or_read` |
| F2 | The patient list fell back to every in-memory patient | Owner filter in the query; database errors answer 503 | `test_user_with_no_patients_gets_empty_lists`, `test_database_error_answers_503_not_another_users_data` |
| F3 | A raw phone number was stored as `phone_masked` | `HIPAAMasker.mask_phone` before the write | `test_patient_record_holds_masked_phone_and_ssn_only` |
| F4 | The JWT secret check ignored `VERCEL_ENV` | `_jwt_secret` calls `is_production_runtime()` | `test_jwt_secret_check_runs_on_misconfigured_vercel` |
| F8 | Access checks were skipped after a database error | Domain routers answer 503 | `test_database_read_failure_answers_503`, `test_patient_list_outage_fails_closed_without_leaking_other_patients` |
| F10 | The Gemini key was in the URL | `x-goog-api-key` header | `test_gemini_key_travels_in_header_not_url` |
| F11 | Some `ci.yml` jobs had no explicit `permissions` | Top-level `contents: read` | `test_ci_has_read_only_top_level_permissions` |
| F12 | A 422 answer repeated the submitted input | `_request_validation_error` sends field, message and type only | `test_login_422_never_repeats_the_password` |
| F13 | A few malformed healthcare values answered 500 or 503 | The healthcare routes check them first and answer a 422 that names the field | `tests/api/test_healthcare_malformed_values.py` |

## 5. OWASP Top 10 and API Security Top 10 coverage

A self-assessment by reading code and tests, not a certification. **Covered** = a
control in code and a test or scan that exercises it. **Partly** = the control or its
test has a gap, named in the row. **Not covered** = no control or no test.

### OWASP Top 10:2025

List: <https://top10.owasp.org/2025/0x00_2025-Introduction/> (read 2026-12-25).

| Risk | Control | Test or scan | Result |
|---|---|---|---|
| A01 Broken Access Control | `ProductionSafetyMiddleware`, `assert_owner_or_role`, `require_roles` | `test_authz_matrix`, `test_read_policy_covers_every_id_form`, `test_non_owner_cannot_read_booking_by_id` | Covered |
| A02 Security Misconfiguration | Fail-closed `is_production_runtime`, `validate_settings`, headers in `vercel.json` | `tests/unit/test_production_detection_fail_closed.py`, `tests/unit/test_vercel_security_headers.py` | Partly: the enforced `connect-src` still allows any https host (F7) |
| A03 Software Supply Chain Failures | SHA-pinned actions, pinned requirements, SBOM, Grype, `pip-audit`, `npm audit` | `test_repository_workflows_are_pinned`, `test_every_requirement_is_pinned_exactly`, `test_grype_gate_fails_on_fixable_high` | Covered; findings with no fix are reported only |
| A04 Cryptographic Failures | HS256 with a 32+ character secret, HSTS, masked SSN and phone | `test_jwt_secret_production_validation`, `test_static_security_headers_present_for_all_routes`, `tests/security/test_jwt_hardening.py` | Partly: demo passwords are plain text in code (login is off in protected mode) |
| A05 Injection | ORM bound values, React text rendering, JSON-only API | ZAP API scan, `test_xss_payload_handling_in_booking`, `test_sql_injection_defense` | Covered; the SQL test covers four lookups, not every query (TB4) |
| A06 Insecure Design | This document, server-side booking and payment state rules | `tests/api/test_booking_payment_state_rules.py` | Partly: no gate forces a threat-model update with a design change |
| A07 Authentication Failures | Signature, `alg`, `exp`, `iss`, `aud` checks; login off in protected mode | `tests/security/test_jwt_hardening.py`, `tests/security/test_login_password_hygiene.py`, `test_demo_login_is_turned_off_with_403` | Partly: no revocation (F5), no login attempt limit outside protected mode |
| A08 Software or Data Integrity Failures | Signed tokens, action pins, checksum of the Gitleaks binary, evidence check workflow | `test_repository_workflows_are_pinned`, `test_token_signature_is_hmac_sha256_over_header_and_payload` | Covered |
| A09 Security Logging and Alerting Failures | One JSON line per request, optional Sentry, alerts for failed scheduled checks | `test_one_log_line_per_request`, `tests/unit/test_scheduled_workflow_alerts.py` | Partly: login lines name no account, role refusals have no log event, no security alert (F9) |
| A10 Mishandling of Exceptional Conditions | JSON 500/409/503 handlers, fail-closed database errors | `tests/api/test_global_error_handler.py`, `tests/api/test_bad_json_values.py`, `tests/api/test_healthcare_malformed_values.py`, `tests/resilience/test_domain_db_faults.py` | Covered |

### OWASP API Security Top 10:2023

List: <https://owasp.org/www-project-api-security/> (read 2026-12-25).

| Risk | Control | Test or scan | Result |
|---|---|---|---|
| API1 Broken Object Level Authorization | `assert_owner_or_role` answers 404 to non-owners; sensitive reads are 404 in protected mode | `test_authz_matrix`, `tests/security/test_booking_payment_ownership.py`, `test_non_owner_cannot_read_or_move_money_from_an_account` | Covered |
| API2 Broken Authentication | `decode_access_token` | `tests/security/test_jwt_hardening.py` | Partly: F5 |
| API3 Broken Object Property Level Authorization | Response models, SSN and phone masking, owner-only list fields | `tests/api/test_healthcare_ownership_privacy.py`, `tests/api/test_stored_phone_masking.py` | Covered |
| API4 Unrestricted Resource Consumption | Shared limits, input caps, page limits, provider deadline | `tests/api/test_rate_limits_api.py`, `tests/database/test_rate_limit_store.py`, `test_llm10_every_ai_text_and_list_input_is_capped` | Partly: F6, no general body-size cap |
| API5 Broken Function Level Authorization | POST allowlist, `require_roles` | `test_authz_matrix`, `test_production_blocks_persistent_ai_and_qa_operations` | Covered |
| API6 Unrestricted Access to Sensitive Business Flows | Booking, payment and other writes are off in protected mode | `test_production_blocks_booking_and_payment_mutations` | Partly: no bot control if writes are turned on |
| API7 Server Side Request Forgery | No endpoint fetches a caller-supplied URL; AI provider hosts are fixed in code | None | Not covered by a test; no such feature today |
| API8 Security Misconfiguration | Exact CORS origins, security headers, generic errors | `test_cors_does_not_trust_arbitrary_vercel_subdomains`, `test_security_headers_are_set_on_public_responses` | Partly: the enforced `connect-src` still allows any https host (F7) |
| API9 Improper Inventory Management | [`SECURITY_ENDPOINT_INVENTORY.md`](SECURITY_ENDPOINT_INVENTORY.md) | `test_openapi_routes_are_fully_classified_in_security_inventory`, `test_policy_table_matches_security_inventory` | Covered |
| API10 Unsafe Consumption of APIs | Provider timeouts, bounded retries, answer parsing, answer redaction | `tests/resilience/test_ai_provider_faults.py`, `test_malformed_response_raises_without_retry`, `test_llm02_model_output_is_filtered_even_if_the_model_emits_a_secret` | Covered |

LLM risks have their own map: [`security/OWASP_LLM_TOP10.md`](security/OWASP_LLM_TOP10.md).

## 6. Assumptions

- A public deployment is in protected mode. On Vercel this rests on the platform's
  `VERCEL`/`VERCEL_ENV` values; on Render on `ENVIRONMENT=production`
  (`render.yaml`) and the `RENDER` marker; the backend image sets
  `ENVIRONMENT=production` (`docker/backend.Dockerfile`). A host that sets no known
  marker, with `ENVIRONMENT` missing, would run in local mode, so set
  `ENVIRONMENT=production` on any new host.
- TLS termination and edge rate limiting are provided by Vercel / Render and are not
  testable from this repository.
- All data is synthetic; findings are rated as if it were real, because the
  project demonstrates production patterns.

## 7. Keeping this current

Re-verify when `auth.py`, `production_safety.py`, `rate_limit.py`, `main.py`
middleware, a router's auth dependency, or a workflow's `permissions` changes. Update
the "Verified against" date at the top. `tests/unit/test_docs_links.py` fails when a
test named in backticks in this document no longer exists.
