import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App.tsx'
import { WebAnalytics } from './WebAnalytics.tsx'
import { initSentry } from './sentry.ts'

// Off unless VITE_SENTRY_DSN is set. Starts loading before the first render but
// does not delay it; render errors caught meanwhile are queued (src/sentry.ts).
void initSentry()

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
    <WebAnalytics />
  </StrictMode>,
)
