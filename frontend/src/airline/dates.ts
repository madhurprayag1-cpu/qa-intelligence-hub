/** A local calendar date (YYYY-MM-DD) `offsetDays` from today. */
export function formatLocalDateOffset(offsetDays: number): string {
  const date = new Date();
  date.setHours(12, 0, 0, 0);
  date.setDate(date.getDate() + offsetDays);
  return toLocalIsoDate(date);
}

/** A local calendar date (YYYY-MM-DD) `years` from today. */
export function formatLocalDateYearsAhead(years: number): string {
  const date = new Date();
  date.setHours(12, 0, 0, 0);
  date.setFullYear(date.getFullYear() + years);
  return toLocalIsoDate(date);
}

function toLocalIsoDate(date: Date): string {
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

// The airline demo prices every fare and add-on in euros.
export const AIRLINE_CURRENCY = "EUR";
