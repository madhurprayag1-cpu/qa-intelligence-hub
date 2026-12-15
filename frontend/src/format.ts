/**
 * One place for how the UI shows dates, times and money.
 *
 * - A fixed locale keeps every screen in the same format, whatever the
 *   browser's language: "14 Dec 2026, 09:05" and "€1,234.50".
 * - Times are shown on a 24-hour clock in the viewer's own time zone.
 * - Money is formatted by its ISO 4217 currency code, so a euro amount shows
 *   "€" and a US dollar amount shows "US$", never a fixed symbol.
 */

export const DISPLAY_LOCALE = "en-GB";

/** Shown when a value is missing or cannot be read. */
export const MISSING_VALUE = "—";

const TIME_PARTS: Intl.DateTimeFormatOptions = { hour: "2-digit", minute: "2-digit", hourCycle: "h23" };
const DATE_PARTS: Intl.DateTimeFormatOptions = { day: "numeric", month: "short", year: "numeric" };

const dateTimeFormatters = new Map<string, Intl.DateTimeFormat>();

function dateTimeFormatter(options: Intl.DateTimeFormatOptions): Intl.DateTimeFormat {
  const key = JSON.stringify(options);
  let formatter = dateTimeFormatters.get(key);
  if (!formatter) {
    formatter = new Intl.DateTimeFormat(DISPLAY_LOCALE, options);
    dateTimeFormatters.set(key, formatter);
  }
  return formatter;
}

function toDate(value: string | number | Date | null | undefined): Date | null {
  if (value === null || value === undefined || value === "") return null;
  const date = value instanceof Date ? value : new Date(value);
  return Number.isNaN(date.getTime()) ? null : date;
}

/** Date and time, e.g. "14 Dec 2026, 09:05" (add seconds with withSeconds). */
export function formatDateTime(
  value: string | number | Date | null | undefined,
  { withSeconds = false }: { withSeconds?: boolean } = {},
): string {
  const date = toDate(value);
  if (!date) return MISSING_VALUE;
  return dateTimeFormatter({ ...DATE_PARTS, ...TIME_PARTS, ...(withSeconds ? { second: "2-digit" } : {}) }).format(date);
}

/** Time of day only, same clock as formatDateTime, e.g. "09:05". */
export function formatTime(
  value: string | number | Date | null | undefined,
  { withSeconds = false }: { withSeconds?: boolean } = {},
): string {
  const date = toDate(value);
  if (!date) return MISSING_VALUE;
  return dateTimeFormatter({ ...TIME_PARTS, ...(withSeconds ? { second: "2-digit" } : {}) }).format(date);
}

const moneyFormatters = new Map<string, Intl.NumberFormat>();

/**
 * Money by currency code, e.g. formatMoney(1234.5, "EUR") -> "€1,234.50".
 * A malformed currency code (not three letters) falls back to "1,234.50 EU"
 * instead of throwing.
 */
export function formatMoney(amount: number | string | null | undefined, currency: string = "EUR"): string {
  if (amount === null || amount === undefined || amount === "") return MISSING_VALUE;
  const value = typeof amount === "number" ? amount : Number(amount);
  if (!Number.isFinite(value)) return MISSING_VALUE;
  const code = (currency || "EUR").trim().toUpperCase();
  let formatter = moneyFormatters.get(code);
  if (!formatter) {
    try {
      formatter = new Intl.NumberFormat(DISPLAY_LOCALE, { style: "currency", currency: code });
    } catch {
      const plain = new Intl.NumberFormat(DISPLAY_LOCALE, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
      return `${plain.format(value)} ${code}`;
    }
    moneyFormatters.set(code, formatter);
  }
  return formatter.format(value);
}

/**
 * A test's duration from milliseconds: "850 ms" under a second, "1.25 s" above.
 * The evidence API sends `duration_ms`, not a formatted string.
 */
export function formatDurationMs(ms: number | null | undefined): string {
  if (ms === null || ms === undefined || !Number.isFinite(ms) || ms < 0) return MISSING_VALUE;
  if (ms < 1000) return `${Math.round(ms)} ms`;
  return `${(ms / 1000).toFixed(2)} s`;
}
