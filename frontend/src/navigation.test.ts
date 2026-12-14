import { describe, expect, it } from "vitest";
import { DEFAULT_NAV, navToSearch, parseNav } from "./navigation";

describe("navigation URL state", () => {
  it("lands on the airline booking tab when the URL has no state", () => {
    expect(parseNav("")).toEqual(DEFAULT_NAV);
    expect(DEFAULT_NAV).toEqual({ domain: "airline", tab: "flights" });
  });

  it("reads the domain and tab from the query string", () => {
    expect(parseNav("?domain=fintech&tab=qa-platform")).toEqual({ domain: "fintech", tab: "qa-platform" });
    expect(parseNav("?tab=manage")).toEqual({ domain: "airline", tab: "manage" });
  });

  it("falls back to the defaults for unknown values", () => {
    expect(parseNav("?domain=banking&tab=admin")).toEqual(DEFAULT_NAV);
  });

  it("leaves default values out of the URL so the landing page stays at /", () => {
    expect(navToSearch(DEFAULT_NAV)).toBe("");
    expect(navToSearch({ domain: "airline", tab: "manage" })).toBe("?tab=manage");
    expect(navToSearch({ domain: "telecom", tab: "flights" })).toBe("?domain=telecom");
    expect(navToSearch({ domain: "telecom", tab: "qa-platform" })).toBe("?domain=telecom&tab=qa-platform");
  });

  it("keeps other query parameters", () => {
    expect(navToSearch({ domain: "healthcare", tab: "flights" }, "?utm=demo&tab=manage")).toBe(
      "?utm=demo&domain=healthcare",
    );
  });

  it("round-trips every state through the URL", () => {
    for (const domain of ["airline", "healthcare", "fintech", "ecommerce", "telecom"] as const) {
      for (const tab of ["flights", "manage", "qa-platform"] as const) {
        expect(parseNav(navToSearch({ domain, tab }))).toEqual({ domain, tab });
      }
    }
  });
});
