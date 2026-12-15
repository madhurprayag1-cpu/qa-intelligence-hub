import { lazy, Suspense } from 'react'

// Vercel Web Analytics (gap item S27). Off unless the build sets
// VITE_ENABLE_WEB_ANALYTICS=true (docs/OBSERVABILITY_SETUP.md). The package is
// loaded lazily, so a build with analytics off never downloads it and the main
// bundle does not grow. Its script is same-origin (/_vercel/insights/*), which
// the existing CSP (script-src 'self', connect-src 'self') already allows.
const VercelAnalytics = lazy(() =>
  import('@vercel/analytics/react').then((module) => ({ default: module.Analytics })),
)

export function WebAnalytics({
  enabled = import.meta.env.VITE_ENABLE_WEB_ANALYTICS === 'true',
}: {
  enabled?: boolean
}) {
  if (!enabled) return null
  return (
    <Suspense fallback={null}>
      <VercelAnalytics />
    </Suspense>
  )
}
