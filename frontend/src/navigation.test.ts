import { describe, expect, it } from "vitest";
import { recordNativeSyntheticEqual } from "./test/syntheticComparison";
import { APP_PATHS, DEFAULT_NAV, QA_SUB_TABS, isAppPath, navToSearch, parseNav, parseQaSubTab, qaSubTabToSearch } from "./navigation";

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

describe("QA sub-tab URL state", () => {
  it("opens the overview when the URL names no sub-tab, an unknown one, or another main tab", () => {
    expect(parseQaSubTab("?tab=qa-platform")).toBe("overview");
    expect(parseQaSubTab("?tab=qa-platform&subtab=admin")).toBe("overview");
    expect(parseQaSubTab("?tab=manage&subtab=gate")).toBe("overview");
  });

  it("reads the sub-tab on the QA platform tab", () => {
    expect(parseQaSubTab("?tab=qa-platform&subtab=engineering")).toBe("engineering");
    expect(parseQaSubTab("?tab=qa-platform&subtab=flow")).toBe("flow");
    expect(parseQaSubTab("?domain=fintech&tab=qa-platform&subtab=self-heal")).toBe("self-heal");
  });

  it("leaves the overview out of the URL and keeps other parameters", () => {
    expect(qaSubTabToSearch("overview", "?tab=qa-platform&subtab=gate")).toBe("?tab=qa-platform");
    expect(qaSubTabToSearch("gate", "?tab=qa-platform")).toBe("?tab=qa-platform&subtab=gate");
    expect(qaSubTabToSearch("runs", "?utm=demo&tab=qa-platform&subtab=gate")).toBe("?utm=demo&tab=qa-platform&subtab=runs");
  });

  it("drops the sub-tab when another main tab opens, so the landing page stays at /", () => {
    expect(navToSearch(DEFAULT_NAV, "?tab=qa-platform&subtab=gate")).toBe("");
    expect(navToSearch({ domain: "telecom", tab: "manage" }, "?tab=qa-platform&subtab=gate")).toBe("?tab=manage&domain=telecom");
    expect(navToSearch({ domain: "airline", tab: "qa-platform" }, "?tab=qa-platform&subtab=gate")).toBe(
      "?tab=qa-platform&subtab=gate",
    );
  });

  it("round-trips every sub-tab through the URL", () => {
    for (const subTab of QA_SUB_TABS) {
      expect(parseQaSubTab(qaSubTabToSearch(subTab, "?tab=qa-platform"))).toBe(subTab);
    }
  });
});

describe("app paths (gap review S29)", () => {
  it("serves the app only at the root and index.html", (ctx) => {
    expect(APP_PATHS).toEqual(["/", "/index.html"]);
    recordNativeSyntheticEqual(ctx, isAppPath("/"), true);
    recordNativeSyntheticEqual(ctx, isAppPath("/index.html"), true);
  });

  it("treats every other path as not found", (ctx) => {
    for (const path of ["/smoke-check/deep-link", "/qa-platform", "/index.htm", "//", "/airline/", ""]) {
      recordNativeSyntheticEqual(ctx, isAppPath(path), false);
    }
  });
});
