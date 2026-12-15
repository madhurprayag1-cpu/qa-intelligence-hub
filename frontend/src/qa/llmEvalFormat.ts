import { MISSING_VALUE } from "../format";

/** Scores and rates as written in the eval file (at most 3 decimals), never re-scaled. */
export function formatScore(value: number | null | undefined): string {
  if (value === null || value === undefined) return MISSING_VALUE;
  return String(Math.round(value * 1000) / 1000);
}

/** Estimated USD cost with four decimals (runs cost fractions of a cent). */
export function formatCost(value: number | null | undefined): string {
  return value === null || value === undefined ? MISSING_VALUE : `$${value.toFixed(4)}`;
}
