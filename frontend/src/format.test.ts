import { describe, expect, it } from "vitest";
import { MISSING_VALUE, formatDateTime, formatDurationMs, formatMoney, formatTime } from "./format";

describe("formatMoney", () => {
  it("uses the symbol of the currency code, not a fixed one", () => {
    expect(formatMoney(1234.5, "EUR")).toBe("€1,234.50");
    expect(formatMoney(1234.5, "USD")).toBe("US$1,234.50");
    expect(formatMoney(10, "GBP")).toBe("£10.00");
  });

  it("defaults to euros and accepts lower-case codes", () => {
    expect(formatMoney(5)).toBe("€5.00");
    expect(formatMoney(5, "eur")).toBe("€5.00");
  });

  it("formats decimal strings from the API", () => {
    expect(formatMoney("99.9", "EUR")).toBe("€99.90");
  });

  it("shows a dash instead of NaN for missing or unreadable amounts", () => {
    expect(formatMoney(undefined)).toBe(MISSING_VALUE);
    expect(formatMoney(null)).toBe(MISSING_VALUE);
    expect(formatMoney("")).toBe(MISSING_VALUE);
    expect(formatMoney("abc")).toBe(MISSING_VALUE);
  });

  it("falls back to the plain number and code for a malformed currency code", () => {
    expect(formatMoney(1234.5, "EU")).toBe("1,234.50 EU");
  });
});

describe("formatDateTime / formatTime", () => {
  // Built in local time, so the expected text does not depend on the machine's time zone.
  const morning = new Date(2026, 11, 14, 9, 5, 7);
  const evening = new Date(2026, 11, 14, 21, 30, 0);

  it("shows one date-and-time format with a 24-hour clock", () => {
    expect(formatDateTime(morning)).toBe("14 Dec 2026, 09:05");
    expect(formatDateTime(evening)).toBe("14 Dec 2026, 21:30");
    expect(formatDateTime(morning, { withSeconds: true })).toBe("14 Dec 2026, 09:05:07");
  });

  it("shows the time of day on the same clock", () => {
    expect(formatTime(morning)).toBe("09:05");
    expect(formatTime(evening)).toBe("21:30");
    expect(formatTime(morning, { withSeconds: true })).toBe("09:05:07");
  });

  it("accepts ISO strings and epoch milliseconds", () => {
    expect(formatTime(morning.toISOString())).toBe("09:05");
    expect(formatDateTime(morning.getTime())).toBe("14 Dec 2026, 09:05");
  });

  it("shows a dash for missing or invalid dates", () => {
    expect(formatDateTime(undefined)).toBe(MISSING_VALUE);
    expect(formatDateTime("")).toBe(MISSING_VALUE);
    expect(formatDateTime("not-a-date")).toBe(MISSING_VALUE);
    expect(formatTime(null)).toBe(MISSING_VALUE);
  });
});

describe("formatDurationMs", () => {
  it("shows milliseconds under a second and seconds above", () => {
    expect(formatDurationMs(5)).toBe("5 ms");
    expect(formatDurationMs(849.6)).toBe("850 ms");
    expect(formatDurationMs(1250)).toBe("1.25 s");
  });

  it("shows a dash for a missing or unreadable duration", () => {
    expect(formatDurationMs(undefined)).toBe(MISSING_VALUE);
    expect(formatDurationMs(null)).toBe(MISSING_VALUE);
    expect(formatDurationMs(Number.NaN)).toBe(MISSING_VALUE);
    expect(formatDurationMs(-1)).toBe(MISSING_VALUE);
  });
});
