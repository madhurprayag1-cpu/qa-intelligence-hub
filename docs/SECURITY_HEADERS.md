# Edge configuration: headers, 404s and function duration

What `vercel.json` sets at the edge, and why. Tests:
`tests/unit/test_vercel_security_headers.py`, `tests/unit/test_vercel_routing.py`,
`tests/unit/test_vercel_build_command.py`.

## Security headers (roadmap P2-10)

Every path gets HSTS, `X-Content-Type-Options: nosniff`, `Referrer-Policy`,
`X-Frame-Options: DENY`, `Permissions-Policy` and a report-only CSP.

The enforced `Content-Security-Policy` depends on the path:

| Paths | Enforced CSP | Why |
|---|---|---|
| Everything except `/docs` and `/redoc` | `script-src 'self' 'sha256-…'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'` | The app loads only same-origin scripts: the Vite bundle under `/assets/`, its lazy chunks, and Vercel Web Analytics from `/_vercel/insights/script.js` when it is turned on. The one inline script (the theme bootstrap in `frontend/index.html`) is allowed by its SHA-256 hash. No `eval`, no inline event handlers. |
| `/docs`, `/redoc` | `frame-ancestors 'none'` | FastAPI's Swagger UI and ReDoc load scripts from `cdn.jsdelivr.net` and run an inline script; enforcing `script-src` would break them. |

The rest of the policy (`default-src`, `style-src`, `font-src`, `img-src`,
`connect-src`, `form-action`) stays in `Content-Security-Policy-Report-Only`:
the app still sets inline `style` attributes, which `style-src 'self'` would
block. Move a directive to the enforced header only after nothing violates it.

When the inline script in `frontend/index.html` changes, its hash must change
in both CSP headers; the header test recomputes it and fails until it does.

Known effect: the Vercel Toolbar that Vercel injects into preview deployments
loads from `vercel.live`, so the enforced `script-src` blocks it. The app
itself is not affected. `vercel.json` headers apply to every environment, so
allowing `https://vercel.live` in `script-src` would allow it in production
too; it is left out on purpose.

## Unknown paths are a real 404 (gap review S29)

The app chooses its sections by query string (`/?domain=…&tab=…`), never by
path. So the only rewrite to `index.html` is `/`. Vercel checks static files
first, then the rewrites; a path that matches neither gets
`frontend/public/404.html` (copied to `frontend/dist/404.html` by the build)
with HTTP status 404.

- API prefixes (`/health`, `/flights…`, `/qa/…`, `/api/…`, and the others in
  `rewrites`) still go to the Python function, so an unknown API route answers
  FastAPI's JSON `{"detail": "Not Found"}` with 404.
- A dev or preview server (Vite) still falls back to `index.html`; there the
  app shows `NotFoundView` for any path other than `/` and `/index.html`
  (`APP_PATHS` in `frontend/src/navigation.ts`).
- The post-deploy smoke check `unknown-path-404` in `.qa/deploy-smoke.json`
  reports production answering an unknown path with 200. It is non-blocking
  (a warning) until the nightly promotion ships this change, then it becomes
  blocking (see [POST_DEPLOY_SMOKE.md](POST_DEPLOY_SMOKE.md)).

To add a real page at a new path, add the path to `APP_PATHS` and a rewrite
from it to `/index.html`; `test_app_paths_in_frontend_match_vercel` keeps the
two lists in step.

## Function duration (roadmap P2-4)

`functions["api/index.py"].maxDuration` is 60 seconds, within the Vercel
Hobby limit (60 s without Fluid compute; the project stays on the free plan). The slowest legitimate request
is `POST /ai/rag/query`: one AI provider call with a hard deadline of 30 s,
retries included (`CALL_DEADLINE_S` in `backend/app/core/ai_provider.py`),
plus database work bounded by the 15 s statement timeout
(`DB_STATEMENT_TIMEOUT_MS`), plus a cold start. 60 s covers that with about
15 s to spare. Without the setting the platform default applies: 10 s
without Fluid compute (too short for a slow provider call) or 300 s with it
(a hung request holds an instance for five minutes).

`POST /qa/orchestrator/run` runs the whole test suite in a subprocess and
cannot finish within any Hobby limit; it is not a serverless route (turn it
off on Vercel with `QA_ORCHESTRATOR_RUN_ENABLED=false`).
