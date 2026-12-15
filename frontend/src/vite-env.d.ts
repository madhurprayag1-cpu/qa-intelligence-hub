/// <reference types="vite/client" />

// Typed build-time variables, so reading them is not an untyped `any`.
interface ImportMetaEnv {
  /** API origin for local runs; unset in production (same-origin rewrite). */
  readonly VITE_API_BASE_URL?: string;
}
