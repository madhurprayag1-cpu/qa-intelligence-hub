const formatters = new Map<string, Intl.NumberFormat>();

/**
 * Formats an amount in the account's own currency (USD -> $1,000.00,
 * EUR -> EUR 1,000.00 style per locale) instead of always printing "$".
 * Unknown or malformed currency codes fall back to "1,000.00 XYZ".
 */
export function formatMoney(amount: number | null | undefined, currency: string | null | undefined, locale?: string): string {
  if (amount === null || amount === undefined || Number.isNaN(amount)) return "—";
  const code = (currency || "USD").trim().toUpperCase();
  const cacheKey = `${locale ?? ""}|${code}`;
  let formatter = formatters.get(cacheKey);
  if (!formatter) {
    try {
      formatter = new Intl.NumberFormat(locale, { style: "currency", currency: code });
    } catch {
      const plain = new Intl.NumberFormat(locale, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
      return `${plain.format(amount)} ${code}`;
    }
    formatters.set(cacheKey, formatter);
  }
  return formatter.format(amount);
}
