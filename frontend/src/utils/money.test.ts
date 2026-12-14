import { describe, expect, it } from "vitest";
import { formatMoney } from "./money";

describe("formatMoney", () => {
  it("uses each currency's own symbol", () => {
    expect(formatMoney(1000, "USD", "en-US")).toBe("$1,000.00");
    expect(formatMoney(1000, "EUR", "en-US")).toBe("€1,000.00");
    expect(formatMoney(1000, "GBP", "en-US")).toBe("£1,000.00");
    expect(formatMoney(1000, "eur", "en-US")).toBe("€1,000.00");
  });

  it("falls back to the code for an unknown currency and a dash for no amount", () => {
    expect(formatMoney(5, "NOT-A-CODE", "en-US")).toBe("5.00 NOT-A-CODE");
    expect(formatMoney(undefined, "USD")).toBe("—");
    expect(formatMoney(Number.NaN, "USD")).toBe("—");
  });

  it("defaults to USD when the currency is missing", () => {
    expect(formatMoney(2, undefined, "en-US")).toBe("$2.00");
  });
});
