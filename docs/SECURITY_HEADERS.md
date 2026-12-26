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
| Everything except `/docs` and `/redoc` | `default-src 'self'; script-src 'self' 'sha256-…'; style-src 'self'; font-src 'self'; img-src 'self' data:; connect-src 'self' https:; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'` | The app loads only same-origin files: the Vite bundle under `/assets/`, its lazy chunks, the fonts under `/fonts/`, and Vercel Web Analytics from `/_vercel/insights/script.js` when it is turned on. The one inline script (the theme bootstrap in `frontend/index.html`) is allowed by its SHA-256 hash. No `eval`, no inline event handlers. |
| `/docs`, `/redoc` | `frame-ancestors 'none'` | FastAPI's Swagger UI and ReDoc load scripts from `cdn.jsdelivr.net` and run an inline script; enforcing `script-src` would break them. |

**Inline styles.** Many components use React's `style` prop, and `style-src
'self'` does not block it: React sets those values from script
(`element.style`), which CSP allows. Only a `style` attribute written in HTML
markup, or a `<style>` element, is blocked. The app has neither.

**Connections are the one looser part.** The enforced `connect-src` is `'self'
https:`; the `Content-Security-Policy-Report-Only` header has the strict
`connect-src 'self'`, so a request to another https host is reported in the
browser console but not blocked. Every request the app itself makes in
production goes to the same origin (unless the build sets `VITE_API_BASE_URL`).
Two optional tools are the reason to wait:

- Vercel Web Analytics: Vercel's
  [quickstart](https://vercel.com/docs/analytics/quickstart) (page dated
  2026-12-16) puts its routes on the site itself, but the script comes from
  Vercel at run time and cannot be run in a local check.
- Browser Sentry (`VITE_SENTRY_DSN`, off unless set) sends events to its own
  host. Before `connect-src` is made strict, that host must be in both headers
  if Sentry is on, or its events are lost without a sign in the app.

To finish: open a deployment that has analytics on, check that the browser
console shows no `connect-src` report, then replace `https:` with the Sentry
host (or with nothing) in the enforced header. The report-only header has no
use after that and can go.

`tests/ui/csp_enforced.spec.ts` builds the production bundle, serves it with
the headers of `vercel.json` and opens every main view, the evidence dialog and
the 404 page in a browser. It fails on any violation, reported or enforced.

When the inline script in `frontend/index.html` changes, its hash must change
in both CSP headers; the header test recomputes it and fails until it does.

Known effect: the Vercel Toolbar that Vercel injects into preview deployments
loads from `vercel.live`, so the enforced `script-src` blocks it. The app
itself is not affected. `vercel.json` headers apply to every environment, so
allowing `https://vercel.live` in `script-src` would allow it in production
too; it is left out on purpose.

## Cache headers

| Paths | `Cache-Control` | Why |
|---|---|---|
| `/assets/*` | `public, max-age=0, must-revalidate` | A browser asks the server before it reuses a stored copy. This is also [Vercel's default](https://vercel.com/docs/caching/cache-control-headers) (page dated 2026-11-08); the rule makes it explicit and testable. |
| `/fonts/*` | `public, max-age=604800` (7 days) | The font names have no hash. After a font file changes, a returning visitor can see the old one for up to a week. |
| Everything else | no rule here | `index.html` must be checked on every visit, so that a deploy shows at once. |

Files under `/assets/` have a content hash in their name, so a longer time looks
safe, but a header rule goes by path and not by status. A tab that is open
during a deploy can ask for a file that is gone; with a long time the browser
would keep that 404, and after a rollback the page would stay broken although
the file is back. Set a longer time only when a missing file gets its own
`Cache-Control: no-store`. For a font such a stored 404 only means the fallback
font for up to a week.

The post-deploy smoke check `font-cache-header` compares the header of one font
with this value; it warns and does not fail the run.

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
  fails the smoke when production answers an unknown path with 200
  (blocking; see [POST_DEPLOY_SMOKE.md](POST_DEPLOY_SMOKE.md)).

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
