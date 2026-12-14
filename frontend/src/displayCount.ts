export type LoadState = "loading" | "ok" | "error";

/**
 * Text for a number that comes from the API. Never falls back to a
 * hard-coded figure: while loading it shows an ellipsis, and when the
 * request failed (or the field is missing) it says "unavailable".
 */
export function displayCount(value: number | null | undefined, state: LoadState): string {
  if (typeof value === "number" && Number.isFinite(value)) return String(value);
  return state === "loading" ? "\u2026" : "unavailable";
}
