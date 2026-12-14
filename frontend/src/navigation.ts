import { useCallback, useEffect, useState } from "react";

export type SUTDomain = "airline" | "healthcare" | "fintech" | "ecommerce" | "telecom";
/** "flights" is also the workflow tab of the non-airline domains. */
export type MainTab = "flights" | "manage" | "qa-platform";

export interface NavState {
  domain: SUTDomain;
  tab: MainTab;
}

const DOMAINS: readonly SUTDomain[] = ["airline", "healthcare", "fintech", "ecommerce", "telecom"];
const TABS: readonly MainTab[] = ["flights", "manage", "qa-platform"];

/** The landing view; its values are left out of the URL so "/" stays "/". */
export const DEFAULT_NAV: NavState = { domain: "airline", tab: "flights" };

/** Reads ?domain=…&tab=… from a query string; unknown values fall back to the defaults. */
export function parseNav(search: string): NavState {
  const params = new URLSearchParams(search);
  const domain = params.get("domain");
  const tab = params.get("tab");
  return {
    domain: DOMAINS.includes(domain as SUTDomain) ? (domain as SUTDomain) : DEFAULT_NAV.domain,
    tab: TABS.includes(tab as MainTab) ? (tab as MainTab) : DEFAULT_NAV.tab,
  };
}

/** Writes the navigation state into a query string, keeping any other parameters. */
export function navToSearch(nav: NavState, currentSearch = ""): string {
  const params = new URLSearchParams(currentSearch);
  if (nav.domain === DEFAULT_NAV.domain) params.delete("domain");
  else params.set("domain", nav.domain);
  if (nav.tab === DEFAULT_NAV.tab) params.delete("tab");
  else params.set("tab", nav.tab);
  const query = params.toString();
  return query ? `?${query}` : "";
}

/**
 * Domain and main tab, kept in the URL query string so Back, Forward and
 * refresh return to the same place. Each change adds one history entry.
 */
export function useUrlNavigation() {
  const [nav, setNav] = useState<NavState>(() => parseNav(window.location.search));

  useEffect(() => {
    const onPopState = () => setNav(parseNav(window.location.search));
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, []);

  // The URL always mirrors the state, so it tells whether this is a real change.
  const navigate = useCallback((next: NavState) => {
    const { pathname, search, hash } = window.location;
    const nextSearch = navToSearch(next, search);
    if (nextSearch === search) return;
    window.history.pushState(window.history.state, "", `${pathname}${nextSearch}${hash}`);
    setNav(next);
  }, []);

  return { nav, navigate };
}
