/// <reference types="vite/client" />

// Typed build-time variables, so reading them is not an untyped `any`.
interface ImportMetaEnv {
  /** API origin for local runs; unset in production (same-origin rewrite). */
  readonly VITE_API_BASE_URL?: string;
  /** Sentry DSN; unset or empty keeps frontend error monitoring off (src/sentry.ts). */
  readonly VITE_SENTRY_DSN?: string;
  /** Optional Sentry environment name; defaults to the Vite MODE. */
  readonly VITE_SENTRY_ENVIRONMENT?: string;
}
