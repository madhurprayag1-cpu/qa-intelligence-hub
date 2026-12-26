# OWASP ASVS 4.0.3 Mapping

**This mapping uses ASVS 4.0.3. The current version is 5.0.0 (30 May 2025).**
Requirement identifiers can change between versions, so an ID below must not be read as
a 5.0.0 ID: write it as `v4.0.3-<ID>` when you quote it. A mapping to 5.0.0 has not been done.
Source: <https://asvs.owasp.org/> (read 2026-12-25).

**Target:** ASVS 4.0.3 Level 1, plus selected Level 2 items that this codebase
already addresses or clearly misses.
**Verified against:** the code in the same commit as this file, last checked on
2026-12-25. Evidence is a file, a test, or both; a bare `test_...` name is a test function somewhere under `tests/`.
**Companion:** [`THREAT_MODEL.md`](THREAT_MODEL.md) (STRIDE per trust boundary and
the numbered gaps F1 to F14 referenced below).

**Status:** **Met** = control in code and proven by a test or config;
**Partial** = control exists with a stated hole; **Not met** = no control or the
code does the opposite; **N/A** = feature does not exist in this app.
"Protected mode" means `is_production_runtime()` is true
(`backend/app/core/production_safety.py`).

This is a self-assessment by reading code and running tests, not a certification.

## V1 Architecture (selected L2)

| ID | Lvl | Requirement (short) | Status | Evidence |
|---|---|---|---|---|
| 1.1.2 | L2 | Threat modelling for design changes | Partial | `docs/THREAT_MODEL.md`; nothing forces an update with each design change |
| 1.4.1 | L2 | Access control enforced at trusted points | Met | Server-side FastAPI dependencies (`core/auth.py`) and `ProductionSafetyMiddleware` |
| 1.4.4 | L2 | Single, vetted access-control mechanism | Partial | Shared helpers: `require_roles` (`core/auth.py`) and `assert_owner_or_role` (`core/ownership.py`), used by every domain router. Partial because the privileged-role sets differ per router and `get_patient` and `get_account` add their own deny check on `X-User-Role` |
| 1.6.2 | L2 | Key material protected / not in code | Met | `JWT_SECRET` and provider keys from env (`core/config.py`, `render.yaml` `sync: false`); Gitleaks in `ci.yml` |
| 1.14.6 | L2 | No unsupported/insecure client tech | Met | React SPA only |

## V2 Authentication

| ID | Lvl | Requirement (short) | Status | Evidence |
|---|---|---|---|---|
| 2.1.1 | L1 | Passwords at least 12 characters | Not met | Short fixed demo passwords (some under 12 characters) in `DEMO_USERS` (`core/auth.py`). Mitigation: `/auth/login` answers 403 in protected mode, from the POST allowlist and again in the route (`routers/auth.py`) (`tests/security/test_booking_owner_isolation.py::test_production_environment_safeguards`, `test_demo_login_is_turned_off_with_403`) |
| 2.1.2 to 2.1.12 | L1 | Password policy, change, breach check, paste, show | N/A | No user registration or password change; only fixed synthetic personas |
| 2.2.1 | L1 | Anti-automation on authentication | Partial | `/auth/demo-session` is rate-limited per process (`test_public_post_rate_limit_returns_429_and_retry_after`, F6); local `/auth/login` has no attempt limit or lockout |
| 2.2.2 | L1 | No weak authenticators (SMS/email) | N/A | Not used |
| 2.2.3 | L1 | Notify on credential changes | N/A | No credential changes |
| 2.3.1 | L1 | System-generated initial passwords | N/A | No account provisioning |
| 2.4.1 | L2 | Passwords stored with salted adaptive hash | Not met | Demo passwords are plain text in `DEMO_USERS`; the comparison is constant time (`hmac.compare_digest` in `routers/auth.py`; `test_login_compares_passwords_in_constant_time`); synthetic only |
| 2.5.1 to 2.5.6 | L1 | Credential recovery | N/A | No recovery flow |
| 2.7.x / 2.8.x | L1 | Out-of-band / OTP | N/A | Not used |
| 2.10.4 | L2 | Service secrets not in source | Met | Env-only secrets; Gitleaks (`ci.yml` job `security`) |

## V3 Session management

| ID | Lvl | Requirement (short) | Status | Evidence |
|---|---|---|---|---|
| 3.1.1 | L1 | Session token never in URL | Met | `Authorization: Bearer` header only (`HTTPBearer` in `core/auth.py`; `authenticatedHeaders` in `frontend/src/api.ts`) |
| 3.2.1 | L1 | New token on authentication | Met | `create_access_token` per login / demo session; `test_auth_login_success_and_jwt_issuance`, `test_auth_demo_session_issuance_and_booking_authorization` |
| 3.2.2 | L1 | Token has 64+ bits of entropy | Met | HMAC-SHA256 signature over a 32+ char secret in protected mode (`_jwt_secret`; `test_jwt_secret_production_validation`) |
| 3.2.3 | L1 | Token stored only in secured cookie or sessionStorage | Not met | Stored in `localStorage` (`frontend/src/api.ts`, key `qa_auth_token`). Accepted for the demo, with the reason and when to revisit, in F7 |
| 3.3.1 | L1 | Logout and expiry invalidate the session | Partial | Expiry enforced (`test_token_is_valid_exactly_at_exp_and_rejected_one_second_later`); `logout()` only deletes the browser copy, no server revocation (F5) |
| 3.3.2 | L1 | Re-authentication within 30 days | Met | 8 h expiry by default, 24 h at most (`DEFAULT_TOKEN_EXPIRY_SECONDS`, `MAX_TOKEN_EXPIRY_SECONDS`; `test_default_expiry_is_eight_hours`, `test_expiry_bounds_are_inclusive`) |
| 3.4.1 to 3.4.5 | L1 | Cookie attributes | N/A | No cookies; CORS `allow_credentials=False` (`main.py`) |
| 3.5.3 | L2 | Stateless tokens signed and checked against tampering | Met | Signature (`hmac.compare_digest`), header `alg` must be `HS256`, `exp`, `iat`, `nbf` when present, `iss` and `aud` checked (`decode_access_token`); `test_decode_rejects_tampered_payload`, `test_header_must_declare_hs256`, `test_wrong_or_partial_issuer_audience_is_rejected`, `test_tampered_jwt_token_rejection`. |
| 3.7.1 | L1 | Re-auth before sensitive actions | N/A | No sensitive account actions exist |
| (note) | | Secret strength check at start-up | Met | `_jwt_secret` uses `is_production_runtime()`, so it also runs on Vercel and other hosts without `ENVIRONMENT` (`test_jwt_secret_check_runs_on_misconfigured_vercel`) |

## V4 Access control

| ID | Lvl | Requirement (short) | Status | Evidence |
|---|---|---|---|---|
| 4.1.1 | L1 | Enforced on trusted server side | Met | Dependencies `get_current_user`, `require_roles`, `get_current_domain_user` |
| 4.1.2 | L1 | Users cannot change attributes used by access control | Met | Identity and role come only from the signed bearer token in every runtime (roadmap P1-6); `get_current_domain_user` requires a token and `X-User-Role`/`X-User-Id` never create or change an identity (`test_domain_user_outside_production_requires_bearer_token`, `test_domain_user_in_production_requires_bearer_token`, `test_production_domain_identity_cannot_be_forged_with_headers`). Two read routes (`GET /fintech/accounts/{id}`, `GET /healthcare/patients/{id}`) still read `X-User-Role` for a passenger, but only to deny; the owner check always applies |
| 4.1.3 | L1 | Least privilege | Partial | Every write and sensitive read needs a token (401 without; `test_p1_6_anonymous_gets_401_off_vercel` over all 43 P1-6 routes, `test_authz_matrix`). Staff roles: `qa_engineer` for telecom reset, orchestrator, stress test, test runner, requirements analysis and engineering plan, observations ingest, 4 AI admin routes and SWIFT transfers; `qa_engineer` or `release_manager` for quality-gate evaluate and incident resolve; `admin` for product create. Partial because `require_roles` always admits `admin` (`test_require_roles_always_allows_admin`) and the demo accounts share known passwords (local/CI only) |
| 4.1.5 | L1 | Access control fails securely, including on exceptions | Met | Domain routers answer 503 on a database error and have no unscoped fallback (`test_database_error_answers_503_not_another_users_data`, `test_database_read_failure_answers_503`, `test_patient_list_outage_fails_closed_without_leaking_other_patients`); an unknown runtime gets the protected policy (`tests/unit/test_production_detection_fail_closed.py`) |
| 4.2.1 | L1 | Protection against IDOR | Met | Owner check answers 404 (`assert_owner_or_role`): `test_idor_passenger_cannot_inspect_other_passenger_booking`, `tests/security/test_booking_payment_ownership.py`, `test_non_owner_cannot_read_another_patients_observations`, `test_non_owner_cannot_read_or_move_money_from_an_account`, `test_authz_matrix`. In protected mode these reads are 404 for everyone, in every ID form (`test_read_policy_covers_every_id_form`) |
| 4.2.2 | L1 | CSRF protection | Met | Bearer token in header, no cookies, `allow_credentials=False` (`main.py`) |
| 4.3.1 | L1 | Admin interfaces use MFA | N/A | No admin UI; `admin` role exists only as a synthetic persona |
| 4.3.2 | L1 | Directory browsing disabled | Met | No static file mount in FastAPI; Vercel serves the built SPA (`vercel.json`) |

## V5 Validation, sanitisation and encoding

| ID | Lvl | Requirement (short) | Status | Evidence |
|---|---|---|---|---|
| 5.1.3 | L1 | Input validated against an allowlist / schema | Partial | Every JSON body has a Pydantic model with length caps on most text (`routers/`, `schemas/`), healthcare included (`HealthcarePatientInput`). Partial because the healthcare input models allow unknown FHIR fields (`extra="allow"` in `schemas/healthcare.py`), which are echoed to the sender but not written to the database |
| 5.1.4 | L1 | Structured data strongly typed | Partial | Same as 5.1.3 |
| 5.2.x | L1 | Sanitise untrusted HTML / templates | N/A | API returns JSON; no server-side templates |
| 5.3.1 / 5.3.3 | L1 | Context-aware output encoding, XSS | Met | React escapes text; no `dangerouslySetInnerHTML`/`innerHTML` in `frontend/src`; `test_xss_payload_handling_in_booking`; `test_llm05_*` in `test_owasp_llm_top10.py` |
| 5.3.4 | L1 | Parameterised queries | Met | SQLAlchemy ORM and bound parameters; the ZAP API scan sends SQL probes (`docs/DAST.md`). `test_sql_injection_defense` shows for four lookups that such text reaches the database only as a bound parameter |
| 5.3.8 | L1 | No OS command injection | Met | No `shell=True`, `eval`, `exec` (per `docs/security/OWASP_LLM_TOP10.md`, LLM10:2026 and LLM03:2026, and `test_llm05_*`, `test_llm06_*`) |
| 5.5.x | L1 | Safe deserialisation | Met | JSON only via Pydantic / `json.loads`; no pickle/YAML loading of request data found in routers |

## V7 Error handling and logging

| ID | Lvl | Requirement (short) | Status | Evidence |
|---|---|---|---|---|
| 7.1.1 | L1 | No credentials or payment details in logs | Met | `errors.py` logs only the DB error class; `ObservabilityMiddleware` logs method, path, duration, not headers or bodies |
| 7.1.2 | L1 | No other sensitive data in logs | Partial | Request logs hold the path without the query string and the error class (`core/observability.py`); the engine hides SQL parameters (`hide_parameters`, `db/database.py`). Unhandled errors are still logged with their traceback and message (`_log_unhandled`, `core/errors.py`), which may contain values |
| 7.2.1 | L2 | Authentication decisions logged | Partial | Each login attempt that reaches the route writes one line with its result and request ID, no account and no password (`routers/auth.py`; `test_each_login_attempt_writes_one_line`); refused tokens show only as a 401 in the request line (F9) |
| 7.4.1 | L1 | Generic message on unexpected errors | Met | Fixed JSON 500 (`test_unhandled_exception_returns_json_500_with_cors_and_request_id`), generic 503 on bootstrap failure (`test_bootstrap_failure_response_is_generic_and_non_cacheable`), fixed 502/503 for AI provider failures (`test_provider_timeout_never_leaks_key_or_upstream_error`). FastAPI's validation errors (422) leave out the submitted input (`test_login_422_never_repeats_the_password`) |

## V8 Data protection

| ID | Lvl | Requirement (short) | Status | Evidence |
|---|---|---|---|---|
| 8.2.1 | L1 | Anti-caching headers on sensitive data | Not met | `Cache-Control: no-store` is set only on `/health/ready`, the JSON 500 and 503 of the error handlers and the bootstrap failure, not on record reads; sensitive reads are 404 in protected mode, which limits impact |
| 8.2.2 | L1 | No sensitive data in browser storage | Partial | Only the JWT (identity claims, no secrets) is stored in `localStorage` |
| 8.2.3 | L1 | Client storage cleared after session ends | Met | `logout()` removes `qa_auth_token` (`frontend/src/api.ts`) |
| 8.3.1 | L1 | Sensitive data in body or headers, not URL | Met | Bearer token in a header; the Gemini key goes in the `x-goog-api-key` header (`core/ai_provider.py`; `test_gemini_key_travels_in_header_not_url`) |
| 8.3.4 | L1 | Sensitive data identified and handled by policy | Met | SSN and phone are masked before storage and in every answer (`HIPAAMasker`; `test_raw_ssn_is_never_returned_by_create_or_read`, `test_patient_record_holds_masked_phone_and_ssn_only`); birth date and email are limited to the full record or the owner in lists (`test_patient_list_sends_no_email_and_hides_birth_date_from_non_owner_clinicians`). The opt-in training defect `PHI_EXPOSURE_UNMASKED_SSN` is the documented exception and is off in protected mode |
| 8.3.5 | L2 | Access to sensitive data audited | Not met | No audit log of record reads (the request log has the path, not the user) |

## V9 Communications

| ID | Lvl | Requirement (short) | Status | Evidence |
|---|---|---|---|---|
| 9.1.1 | L1 | TLS for all client connections | Met (platform) | Vercel and Render terminate HTTPS; not configured or testable in this repo |
| 9.1.2 / 9.1.3 | L1 | Strong TLS config | Met (platform) | Same; not verifiable from repo |
| 9.2.1 | L2 | Outbound TLS with verified certificates | Met | `httpx` to `https://` provider URLs with default verification (`core/ai_provider.py`) |

## V10 Malicious code / integrity

| ID | Lvl | Requirement (short) | Status | Evidence |
|---|---|---|---|---|
| 10.3.2 | L1 | Integrity protection of code and dependencies | Met | Actions pinned by SHA (`qa-engine/action_pins.py`, `tests/unit/test_action_pins.py`); Gitleaks verified by SHA-256 (`ci.yml`); `npm ci` with lockfile; Python requirements and scanners pinned to exact versions (`test_every_requirement_is_pinned_exactly`, `test_ci_security_tools_are_pinned_not_upgraded`). Python packages are pinned by version, not by hash |
| 10.3.3 | L1 | Protection against subdomain takeover | Partial | CORS no longer trusts `*.vercel.app` (`test_cors_does_not_trust_arbitrary_vercel_subdomains`); DNS not in repo |

## V11 Business logic

| ID | Lvl | Requirement (short) | Status | Evidence |
|---|---|---|---|---|
| 11.1.1 | L1 | Steps processed in order | Met | Booking state transitions checked, e.g. `tests/api/test_cancellation.py::test_cancel_already_cancelled_booking_fails`; booking, payment and cancellation close at departure (`test_booking_closes_at_departure`) |
| 11.1.2 / 11.1.4 | L1 | Anti-automation and limits | Partial | `/ai/*` 20/min and `POST /qa/*` 30/min per client IP, counted in PostgreSQL across instances (`core/rate_limit.py`; `tests/api/test_rate_limits_api.py`, `test_rl4_two_instances_share_one_count`); the other six public POST paths have a per-process 30/min limit (F6) |
| 11.1.5 | L1 | Business-logic limits enforced | Met | Concurrency/double-booking checks (`core/concurrency.py`, healthcare appointment conflict check); refunds of an order stay within its total (`test_refunds_of_one_order_add_up_to_at_most_its_total`); transfers count against a daily limit (`test_parallel_transfers_share_one_daily_allowance`); public demo blocks writes |

## V12 Files and resources

| ID | Lvl | Requirement (short) | Status | Evidence |
|---|---|---|---|---|
| 12.1.x to 12.6.1 | L1 | Uploads, file execution, SSRF | N/A | No upload or URL-fetch endpoints. Outbound calls go only to fixed provider hosts |

## V13 API and web service

| ID | Lvl | Requirement (short) | Status | Evidence |
|---|---|---|---|---|
| 13.1.3 | L1 | No secrets or tokens in API URLs | Met | Bearer header; provider-key status returns booleans only (`routers/qa/runtime.py` `/qa/ai/providers/status`) |
| 13.2.1 | L1 | Only valid HTTP methods enabled | Met | Protected mode denies `PUT/PATCH/DELETE` and non-allowlisted POSTs (`test_production_blocks_*`) |
| 13.2.2 | L1 | JSON schema validation before processing | Met | Pydantic models on every JSON body (`tests/api/test_healthcare_typed_bodies_ids_defects.py`); see 5.1.3 for the open models |
| 13.2.3 | L1 | CSRF for cookie-based REST | N/A | No cookies |

## V14 Configuration

| ID | Lvl | Requirement (short) | Status | Evidence |
|---|---|---|---|---|
| 14.1.x | L2 | Secure, repeatable build | Met | SHA-pinned actions, pinned requirements, SBOM and Grype (`supply-chain.yml`); `contents: read` at the top of `ci.yml` (`test_ci_has_read_only_top_level_permissions`) |
| 14.2.1 | L1 | Components up to date / scanned | Met | `pip-audit`, `npm audit --audit-level=high`, Bandit (`ci.yml`), CodeQL (`codeql.yml`) |
| 14.2.2 | L1 | Unneeded features removed | Partial | Defect injection stripped in protected mode (`test_production_disables_intentional_defect_injection`); `/docs`, `/redoc`, `/openapi.json` stay public (intentional for the demo) |
| 14.2.3 | L1 | SRI for third-party assets | Met | No third-party assets: fonts are self-hosted in `frontend/public/fonts` and the CSP `font-src` is `'self'` |
| 14.3.2 | L1 | Debug mode off in production | Met | FastAPI `debug` not enabled (`main.py`) |
| 14.4.1 | L1 | Correct Content-Type on responses | Met | FastAPI JSON responses |
| 14.4.3 | L1 | Content-Security-Policy | Partial | `vercel.json` enforces a full policy, with `script-src 'self'` plus the inline theme script's hash, on every path except `/docs` and `/redoc` (Swagger UI/ReDoc need CDN and inline scripts; they keep `frame-ancestors 'none'`). Partial because the enforced `connect-src` also allows `https:`; the strict `'self'` is report-only. API responses from `_secure_headers` set no CSP. `tests/unit/test_vercel_security_headers.py` (F7) |
| 14.4.4 | L1 | `X-Content-Type-Options: nosniff` | Met | `_secure_headers` on every API response; `test_security_headers_are_set_on_public_responses` |
| 14.4.5 | L1 | HSTS | Met | `Strict-Transport-Security: max-age=63072000; includeSubDomains` on every path in `vercel.json`; `test_static_security_headers_present_for_all_routes` |
| 14.4.6 | L1 | Referrer-Policy | Met | `no-referrer` on API responses (`_secure_headers`), `strict-origin-when-cross-origin` on every path in `vercel.json` |
| 14.4.7 | L1 | Framing protection | Met | `X-Frame-Options: DENY` on API responses (`_secure_headers`) and on every path in `vercel.json`, plus CSP `frame-ancestors 'none'`; `tests/unit/test_vercel_security_headers.py` |
| 14.5.1 | L1 | Only allowed HTTP methods | Met | See 13.2.1 |
| 14.5.3 | L1 | CORS origin allowlist | Met | Exact `cors_origins` list, no regex (`main.py`, `config.py`); `test_cors_does_not_trust_arbitrary_vercel_subdomains` |

## Summary

Level 1 items that are **Not met** today: 2.1.1 (demo passwords; login is off in
protected mode), 3.2.3 (token in `localStorage`, accepted for the demo, F7) and 8.2.1
(no anti-caching header on record reads). Level 2 items **Not met**: 2.4.1 and
8.3.5. Partial Level 1 items: 2.2.1, 3.3.1, 4.1.3, 5.1.3, 5.1.4, 7.1.2, 8.2.2, 10.3.3,
11.1.2 / 11.1.4, 14.2.2 and 14.4.3.

Changed since the first version (`7f3ad30`): 4.1.5, 4.2.1, 7.4.1, 8.3.1, 8.3.4, 10.3.2,
13.2.2 and 14.1.x are now **Met**.

How to re-check: `python -m pytest tests/security tests/api tests/resilience tests/unit -q`
covers the tests named above; the Not met rows have no test.
