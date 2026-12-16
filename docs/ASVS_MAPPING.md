# OWASP ASVS 4.0.3 Mapping

**Target:** ASVS 4.0.3 Level 1, plus selected Level 2 items that this codebase
already addresses or clearly misses.
**Verified against:** commit `7f3ad30` (2026-12-14); access-control rows (4.1.2, 4.1.3) re-checked for roadmap P1-6 on 2026-12-15. Evidence is a file, a test, or
both; tests live under `tests/security/` unless a path says otherwise.
**Companion:** [`THREAT_MODEL.md`](THREAT_MODEL.md) (STRIDE per trust boundary and
the numbered gaps F1 to F11 referenced below).

**Status:** **Met** = control in code and proven by a test or config;
**Partial** = control exists with a stated hole; **Not met** = no control or the
code does the opposite; **N/A** = feature does not exist in this app.
"Protected mode" means `is_production_runtime()` is true
(`backend/app/core/production_safety.py`).

This is a self-assessment by reading code and running tests, not a certification.

## V1 Architecture (selected L2)

| ID | Lvl | Requirement (short) | Status | Evidence |
|---|---|---|---|---|
| 1.1.2 | L2 | Threat modelling for design changes | Partial | `docs/THREAT_MODEL.md` (this change); no process yet requires an update per change |
| 1.4.1 | L2 | Access control enforced at trusted points | Met | Server-side FastAPI dependencies (`core/auth.py`) and `ProductionSafetyMiddleware` |
| 1.4.4 | L2 | Single, vetted access-control mechanism | Partial | `require_roles` exists, but domain routers each hand-code role and owner checks with different defaults (`routers/healthcare.py`, `routers/fintech.py`) |
| 1.6.2 | L2 | Key material protected / not in code | Met | `JWT_SECRET` and provider keys from env (`core/config.py`, `render.yaml` `sync: false`); Gitleaks in `ci.yml` |
| 1.14.6 | L2 | No unsupported/insecure client tech | Met | React SPA only |

## V2 Authentication

| ID | Lvl | Requirement (short) | Status | Evidence |
|---|---|---|---|---|
| 2.1.1 | L1 | Passwords at least 12 characters | Not met | Short fixed demo passwords (under 12 characters) in `DEMO_USERS` (`core/auth.py`). Mitigation: `/auth/login` returns 503 when `ENVIRONMENT` is production (`routers/auth.py`) and 403 from the POST allowlist in protected mode (`tests/security/test_booking_owner_isolation.py::test_production_environment_safeguards`) |
| 2.1.2 to 2.1.12 | L1 | Password policy, change, breach check, paste, show | N/A | No user registration or password change; only fixed synthetic personas |
| 2.2.1 | L1 | Anti-automation on authentication | Partial | `/auth/demo-session` rate-limited per process (`test_public_post_rate_limit_returns_429_and_retry_after`); local `/auth/login` has no lockout (F6) |
| 2.2.2 | L1 | No weak authenticators (SMS/email) | N/A | Not used |
| 2.2.3 | L1 | Notify on credential changes | N/A | No credential changes |
| 2.3.1 | L1 | System-generated initial passwords | N/A | No account provisioning |
| 2.4.1 | L2 | Passwords stored with salted adaptive hash | Not met | Plain-text comparison `user_record["password"] != payload.password` (`routers/auth.py`); synthetic only |
| 2.5.1 to 2.5.6 | L1 | Credential recovery | N/A | No recovery flow |
| 2.7.x / 2.8.x | L1 | Out-of-band / OTP | N/A | Not used |
| 2.10.4 | L2 | Service secrets not in source | Met | Env-only secrets; Gitleaks (`ci.yml` job `security`) |

## V3 Session management

| ID | Lvl | Requirement (short) | Status | Evidence |
|---|---|---|---|---|
| 3.1.1 | L1 | Session token never in URL | Met | `Authorization: Bearer` header only (`HTTPBearer` in `core/auth.py`; `authenticatedHeaders` in `frontend/src/api.ts`) |
| 3.2.1 | L1 | New token on authentication | Met | `create_access_token` per login / demo session; `test_auth_login_success_and_jwt_issuance`, `test_auth_demo_session_issuance_and_booking_authorization` |
| 3.2.2 | L1 | Token has 64+ bits of entropy | Met | HMAC-SHA256 signature over a 32+ char secret in production (`_jwt_secret`; `test_jwt_secret_production_validation`) |
| 3.2.3 | L1 | Token stored only in secured cookie or sessionStorage | Not met | Stored in `localStorage` (`frontend/src/api.ts`, key `qa_auth_token`) (F7) |
| 3.3.1 | L1 | Logout and expiry invalidate the session | Partial | Expiry enforced (`test_token_is_valid_exactly_at_exp_and_rejected_one_second_later`); `logout()` only deletes the browser copy, no server revocation (F5) |
| 3.3.2 | L1 | Re-authentication within 30 days | Met | 24 h expiry (`TOKEN_EXPIRY_SECONDS`; `test_token_payload_is_compact_json_with_24h_expiry`) |
| 3.4.1 to 3.4.5 | L1 | Cookie attributes | N/A | No cookies; CORS `allow_credentials=False` (`main.py`) |
| 3.5.3 | L2 | Stateless tokens signed and checked against tampering | Met | Fixed HS256, `hmac.compare_digest`, `exp` required (`decode_access_token`); `test_decode_rejects_tampered_payload`, `test_tampered_jwt_token_rejection` |
| 3.7.1 | L1 | Re-auth before sensitive actions | N/A | No sensitive account actions exist |
| (note) | | Secret strength check only on `ENVIRONMENT` | Partial | `_jwt_secret` ignores `VERCEL_ENV` (F4) |

## V4 Access control

| ID | Lvl | Requirement (short) | Status | Evidence |
|---|---|---|---|---|
| 4.1.1 | L1 | Enforced on trusted server side | Met | Dependencies `get_current_user`, `require_roles`, `get_current_domain_user` |
| 4.1.2 | L1 | Users cannot change attributes used by access control | Met | Identity and role come only from the signed bearer token in every runtime (roadmap P1-6); `get_current_domain_user` requires a token and `X-User-Role`/`X-User-Id` never create or change an identity (`test_domain_user_outside_production_requires_bearer_token`, `test_domain_user_in_production_requires_bearer_token`, `test_production_domain_identity_cannot_be_forged_with_headers`). Two read routes (`GET /fintech/accounts/{id}`, `GET /healthcare/patients/{id}`) still read `X-User-Role` for a passenger, but only to deny; the owner check always applies |
| 4.1.3 | L1 | Least privilege | Partial | Every write and sensitive read needs a token (401 without; `test_p1_6_anonymous_gets_401_off_vercel` over all 45 P1-6 routes, `test_authz_matrix`). Staff roles: `qa_engineer` for resets, domain switch, orchestrator, stress test, test runner, requirements analysis, observations ingest, 4 AI admin routes and SWIFT transfers; `qa_engineer` or `release_manager` for quality-gate evaluate and incident resolve; `admin` for product create. Partial because `require_roles` always admits `admin` (`test_require_roles_always_allows_admin`) and the demo accounts share known passwords (local/CI only) |
| 4.1.5 | L1 | Access control fails securely, including on exceptions | Not met | `except Exception: pass` before owner checks; `get_patient` skips the owner check when the DB lookup fails; list endpoints fall back to unscoped in-memory stores (F2, F8) |
| 4.2.1 | L1 | Protection against IDOR | Partial | Met for bookings and payments (`test_idor_passenger_cannot_inspect_other_passenger_booking`, `tests/security/test_booking_owner_isolation.py`). Not met for `GET /healthcare/patients` fallback (F2). Healthcare reads are 404 in protected mode (`test_sensitive_record_reads_are_not_public`) |
| 4.2.2 | L1 | CSRF protection | Met | Bearer token in header, no cookies, `allow_credentials=False` (`main.py`) |
| 4.3.1 | L1 | Admin interfaces use MFA | N/A | No admin UI; `admin` role exists only as a synthetic persona |
| 4.3.2 | L1 | Directory browsing disabled | Met | No static file mount in FastAPI; Vercel serves the built SPA (`vercel.json`) |

## V5 Validation, sanitisation and encoding

| ID | Lvl | Requirement (short) | Status | Evidence |
|---|---|---|---|---|
| 5.1.3 | L1 | Input validated against an allowlist / schema | Partial | Pydantic models on most routes (`routers/ai.py`, `routers/auth.py`, schemas). Healthcare `create_patient`, `record_observation`, `schedule_appointment` take `Dict[str, Any]` and validate after copying, keeping unknown fields such as `ssn_raw` (F1) |
| 5.1.4 | L1 | Structured data strongly typed | Partial | Same as 5.1.3 |
| 5.2.x | L1 | Sanitise untrusted HTML / templates | N/A | API returns JSON; no server-side templates |
| 5.3.1 / 5.3.3 | L1 | Context-aware output encoding, XSS | Met | React escapes text; no `dangerouslySetInnerHTML`/`innerHTML` in `frontend/src`; `test_xss_payload_handling_in_booking`; `test_llm05_*` in `test_owasp_llm_top10.py` |
| 5.3.4 | L1 | Parameterised queries | Met | SQLAlchemy ORM; `test_sql_injection_defense` |
| 5.3.8 | L1 | No OS command injection | Met | No `shell=True`, `eval`, `exec` (per `docs/security/OWASP_LLM_TOP10.md` LLM05/06 and `test_llm06_*`) |
| 5.5.x | L1 | Safe deserialisation | Met | JSON only via Pydantic / `json.loads`; no pickle/YAML loading of request data found in routers |

## V7 Error handling and logging

| ID | Lvl | Requirement (short) | Status | Evidence |
|---|---|---|---|---|
| 7.1.1 | L1 | No credentials or payment details in logs | Met | `errors.py` logs only the DB error class; `ObservabilityMiddleware` logs method, path, duration, not headers or bodies |
| 7.1.2 | L1 | No other sensitive data in logs | Partial | `ObservabilityMiddleware` logs `str(exc)` of unhandled errors, which may contain values |
| 7.2.1 | L2 | Authentication decisions logged | Not met | No auth event logging (F9) |
| 7.4.1 | L1 | Generic message on unexpected errors | Partial | Generic 503 on bootstrap failure (`test_bootstrap_failure_response_is_generic_and_non_cacheable`), fixed DB 422; but provider errors return `str(e)` in `AIResponse.text` (`core/ai_provider.py`) |

## V8 Data protection

| ID | Lvl | Requirement (short) | Status | Evidence |
|---|---|---|---|---|
| 8.2.1 | L1 | Anti-caching headers on sensitive data | Not met | No `Cache-Control` on API responses except `/health/ready` and bootstrap failure; sensitive reads are 404 in protected mode, which limits impact |
| 8.2.2 | L1 | No sensitive data in browser storage | Partial | Only the JWT (identity claims, no secrets) is stored in `localStorage` |
| 8.2.3 | L1 | Client storage cleared after session ends | Met | `logout()` removes `qa_auth_token` (`frontend/src/api.ts`) |
| 8.3.1 | L1 | Sensitive data in body or headers, not URL | Partial | App API: met. Outbound Gemini call puts the API key in the query string (`core/ai_provider.py`) (F10) |
| 8.3.4 | L1 | Sensitive data identified and handled by policy | Not met | `GET /healthcare/patients/{id}` and `POST /healthcare/patients` return the full SSN in `ssn_raw` without any defect flag (F1); raw phone stored in `phone_masked` (F3). No test asserts `ssn_raw` is absent |
| 8.3.5 | L2 | Access to sensitive data audited | Not met | No audit log of record reads |

## V9 Communications

| ID | Lvl | Requirement (short) | Status | Evidence |
|---|---|---|---|---|
| 9.1.1 | L1 | TLS for all client connections | Met (platform) | Vercel and Render terminate HTTPS; not configured or testable in this repo |
| 9.1.2 / 9.1.3 | L1 | Strong TLS config | Met (platform) | Same; not verifiable from repo |
| 9.2.1 | L2 | Outbound TLS with verified certificates | Met | `httpx` to `https://` provider URLs with default verification (`core/ai_provider.py`) |

## V10 Malicious code / integrity

| ID | Lvl | Requirement (short) | Status | Evidence |
|---|---|---|---|---|
| 10.3.2 | L1 | Integrity protection of code and dependencies | Partial | Actions pinned by SHA (`qa-engine/action_pins.py`, `tests/unit/test_action_pins.py`); Gitleaks verified by SHA-256 (`ci.yml`); `npm ci` with lockfile. Scanners installed unpinned with `--upgrade` (gap S16) |
| 10.3.3 | L1 | Protection against subdomain takeover | Partial | CORS no longer trusts `*.vercel.app` (`test_cors_does_not_trust_arbitrary_vercel_subdomains`); DNS not in repo |

## V11 Business logic

| ID | Lvl | Requirement (short) | Status | Evidence |
|---|---|---|---|---|
| 11.1.1 | L1 | Steps processed in order | Met | Booking state transitions checked, e.g. `tests/api/test_cancellation.py::test_cancel_already_cancelled_booking_fails` |
| 11.1.2 / 11.1.4 | L1 | Anti-automation and limits | Partial | Per-process 30/min limit on public POSTs only (`production_safety.py`) (F6) |
| 11.1.5 | L1 | Business-logic limits enforced | Met | Concurrency/double-booking checks (`core/concurrency.py`, healthcare appointment conflict check); public demo blocks writes |

## V12 Files and resources

| ID | Lvl | Requirement (short) | Status | Evidence |
|---|---|---|---|---|
| 12.1.x to 12.6.1 | L1 | Uploads, file execution, SSRF | N/A | No upload or URL-fetch endpoints. Outbound calls go only to fixed provider hosts |

## V13 API and web service

| ID | Lvl | Requirement (short) | Status | Evidence |
|---|---|---|---|---|
| 13.1.3 | L1 | No secrets or tokens in API URLs | Met | Bearer header; provider-key status returns booleans only (`routers/qa/runtime.py` `/qa/ai/providers/status`) |
| 13.2.1 | L1 | Only valid HTTP methods enabled | Met | Protected mode denies `PUT/PATCH/DELETE` and non-allowlisted POSTs (`test_production_blocks_*`) |
| 13.2.2 | L1 | JSON schema validation before processing | Partial | See 5.1.3 |
| 13.2.3 | L1 | CSRF for cookie-based REST | N/A | No cookies |

## V14 Configuration

| ID | Lvl | Requirement (short) | Status | Evidence |
|---|---|---|---|---|
| 14.1.x | L2 | Secure, repeatable build | Partial | SHA-pinned actions, SBOM and Grype (`supply-chain.yml`); `ci.yml` jobs other than `security` have no explicit `permissions` (F11) |
| 14.2.1 | L1 | Components up to date / scanned | Met | `pip-audit`, `npm audit --audit-level=high`, Bandit (`ci.yml`), CodeQL (`codeql.yml`) |
| 14.2.2 | L1 | Unneeded features removed | Partial | Defect injection stripped in protected mode (`test_production_disables_intentional_defect_injection`); `/docs`, `/redoc`, `/openapi.json` stay public (intentional for the demo) |
| 14.2.3 | L1 | SRI for third-party assets | Met | No third-party assets: fonts are self-hosted in `frontend/public/fonts` and the CSP `font-src` is `'self'` |
| 14.3.2 | L1 | Debug mode off in production | Met | FastAPI `debug` not enabled (`main.py`) |
| 14.4.1 | L1 | Correct Content-Type on responses | Met | FastAPI JSON responses |
| 14.4.3 | L1 | Content-Security-Policy | Partial | `vercel.json` enforces `script-src 'self'` (plus the inline theme script's hash), `object-src 'none'`, `base-uri 'self'` and `frame-ancestors 'none'` on every path except `/docs` and `/redoc` (Swagger UI/ReDoc need CDN and inline scripts; they keep `frame-ancestors 'none'`). `default-src`, `style-src`, `font-src`, `img-src`, `connect-src` and `form-action` are still report-only. API responses from `_secure_headers` set no CSP. `tests/unit/test_vercel_security_headers.py` (F7) |
| 14.4.4 | L1 | `X-Content-Type-Options: nosniff` | Met | `_secure_headers` on every API response; `test_security_headers_are_set_on_public_responses` |
| 14.4.5 | L1 | HSTS | Met | `Strict-Transport-Security: max-age=63072000; includeSubDomains` on every path in `vercel.json`; `test_static_security_headers_present_for_all_routes` |
| 14.4.6 | L1 | Referrer-Policy | Met | `no-referrer` (`_secure_headers`) |
| 14.4.7 | L1 | Framing protection | Met | `X-Frame-Options: DENY` on API responses (`_secure_headers`) and on every path in `vercel.json`, plus CSP `frame-ancestors 'none'`; `tests/unit/test_vercel_security_headers.py` |
| 14.5.1 | L1 | Only allowed HTTP methods | Met | See 13.2.1 |
| 14.5.3 | L1 | CORS origin allowlist | Met | Exact `cors_origins` list, no regex (`main.py`, `config.py`); `test_cors_does_not_trust_arbitrary_vercel_subdomains` |

## Summary

Level 1 items that are **Not met** today: 2.1.1 (mitigated by disabling login in
production), 3.2.3, 4.1.5, 8.2.1, 8.3.4. 14.4.3 (CSP) is partly met:
`script-src` is enforced, the other directives are report-only. The most
important is **8.3.4 / 4.2.1: the patient API returns the full SSN (`ssn_raw`)**
and the patient list can return other owners' records (THREAT_MODEL F1, F2). These
routes are unreachable in protected mode but run in local and CI.

How to re-check: `python -m pytest tests/security -q`
proves the Met rows that cite tests; the Not met rows have no test yet.
