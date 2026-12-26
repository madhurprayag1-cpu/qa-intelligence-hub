# Observability setup (owner steps)

These optional tools are built in and **off by default**. Nothing is sent
anywhere until you add the settings below. Gap items: M7 (error tracking) and
S27 (usage analytics).

| Tool | Turned on by | Where it runs |
| --- | --- | --- |
| Sentry error tracking | `SENTRY_DSN` | Backend (FastAPI, `backend/app/main.py`) |
| Sentry error tracking (optional) | `VITE_SENTRY_DSN` | Frontend (`frontend/src/sentry.ts`) |
| Vercel Web Analytics | `VITE_ENABLE_WEB_ANALYTICS=true` + Analytics enabled in Vercel | Frontend (`frontend/src/WebAnalytics.tsx`) |

## 1. Sentry (backend error tracking)

1. Create a free Sentry account and a new project of type **Python > FastAPI**.
2. Copy the project's **DSN** (Settings > Client Keys).
3. In Vercel: Project > Settings > Environment Variables, add:

   | Name | Value | Environments |
   | --- | --- | --- |
   | `SENTRY_DSN` | the DSN from step 2 | **Production only** |
   | `SENTRY_TRACES_SAMPLE_RATE` (optional) | `0` to `1`, e.g. `0.05` | Production only |

   Leave `SENTRY_DSN` out of Preview and Development, so test traffic does not
   use your Sentry quota.
4. Wait for the normal 8 PM deploy (or redeploy). Nothing else changes.

What the code does:

- No `SENTRY_DSN` (or blank) -> Sentry is never started.
- `environment` comes from `VERCEL_ENV`, then `ENVIRONMENT`, else `development`.
  `release` is the Git commit SHA (`VERCEL_GIT_COMMIT_SHA`) when Vercel sets it.
- `SENTRY_TRACES_SAMPLE_RATE` defaults to `0` (errors only, no performance
  traces). Invalid values fall back to `0`; values are clamped to 0..1.

To turn it off: delete `SENTRY_DSN` in Vercel and redeploy.

## Frontend Sentry (optional)

The backend `SENTRY_DSN` does not turn on the frontend. The frontend has its
own build-time setting.

1. In Sentry, create a second project of type **React**
   (or reuse one) and copy its **DSN**.
2. In Vercel: Project > Settings > Environment Variables, add:

   | Name | Value | Environments |
   | --- | --- | --- |
   | `VITE_SENTRY_DSN` | the DSN from step 1 | **Production only** |
   | `VITE_SENTRY_ENVIRONMENT` (optional) | e.g. `production` | Production only |

3. The value is read at **build** time, so it takes effect on the next
   production build (the normal 8 PM deploy, or a redeploy).

What the code does:

- `VITE_SENTRY_DSN` unset or blank -> Sentry is never started and its code is
  never downloaded (it is a lazy chunk).
- `environment` is `VITE_SENTRY_ENVIRONMENT`, else the Vite mode.
- Errors caught by the app's error boundary are sent. Errors caught while the
  Sentry chunk is still loading are queued (at most 10) and sent once it loads.
- 5% of page loads send performance traces. No session replay.

Content-Security-Policy: add the Sentry ingest host (the host in the DSN) to
`connect-src` in both CSP headers of `vercel.json` before you set the DSN.
Today the enforced header still allows any https host, so without that step
events are sent but show up as report-only violations. Once the enforced
`connect-src` is strict, a missing host means that no event arrives. See
[SECURITY_HEADERS.md](SECURITY_HEADERS.md).

To turn it off: delete `VITE_SENTRY_DSN` in Vercel and redeploy.

## 2. Vercel Web Analytics (frontend page views)

1. In Vercel: Project > **Analytics** tab > **Enable** Web Analytics.
2. Project > Settings > Environment Variables, add
   `VITE_ENABLE_WEB_ANALYTICS` = `true` for **Production** only.
3. Wait for the normal 8 PM deploy. The value is read at **build** time, so a
   redeploy is needed for any change.

What the code does:

- Flag unset or anything other than exactly `true` -> the analytics component
  renders nothing and its code is never downloaded (it is a lazy chunk).
- With the flag on, `@vercel/analytics` loads `/_vercel/insights/script.js`
  from the same origin, which the Content-Security-Policy in `vercel.json`
  allows (`script-src 'self'`).

To turn it off: set the variable to `false` (or delete it) and redeploy.

## Privacy

No personal data is sent.

- Sentry: `send_default_pii=False`, request bodies are never captured
  (`max_request_body_size="never"`), stack-frame local variables are not sent,
  and a `before_send` hook removes request bodies, cookies, `Authorization` /
  `Proxy-Authorization` / `Cookie` / `Set-Cookie` / `X-Api-Key` headers and URL
  query strings (also from breadcrumb URLs) before an event leaves the server.
- Frontend Sentry: no user info (so no IP inference), cookies, headers, request
  bodies or URL query parameters are collected, and a `beforeSend` hook also
  removes cookies, headers and the user's IP and email. No session replay.
- Vercel Web Analytics: cookie-free, no cross-site tracking; it records page
  views with an anonymised, daily-rotating visitor hash (Vercel's own design).

## Checking it works

- Sentry: after the deploy, open the Sentry project; real unhandled errors
  appear under **Issues**. Do not add a test-only crash route to production.
- Web Analytics: open the site, then the Vercel **Analytics** tab; page views
  appear within a few minutes. In the browser's Network tab you will see a
  request to `/_vercel/insights/script.js`.
