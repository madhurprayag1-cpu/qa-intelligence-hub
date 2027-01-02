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

/**
 * The only paths that serve the app. Sections are chosen by query string
 * (?domain=…&tab=…), never by path, so any other path is a page that does not
 * exist. On Vercel such paths get public/404.html with status 404 (gap review
 * S29); a dev or preview server that falls back to index.html shows
 * NotFoundView instead of the app.
 */
export const APP_PATHS: readonly string[] = ["/", "/index.html"];

/** True when `pathname` is one of the app's own paths (APP_PATHS). */
export function isAppPath(pathname: string): boolean {
  return APP_PATHS.includes(pathname);
}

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
  // The QA sub-tab only belongs to the QA platform tab; other tabs drop it so
  // their URLs stay clean (the QA view puts it back when it opens again).
  if (nav.tab !== "qa-platform") params.delete(QA_SUB_TAB_PARAM);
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

/** Sub-tabs of the QA Architecture & Quality Gates section. */
export const QA_SUB_TABS = [
  "overview",
  "tests",
  "runs",
  "defects",
  "ai",
  "gate",
  "runner",
  "self-heal",
  "catalog",
  "value",
  "engineering",
  "flow",
] as const;
export type QaSubTab = (typeof QA_SUB_TABS)[number];

/** The sub-tab the QA section opens on; left out of the URL. */
export const DEFAULT_QA_SUB_TAB: QaSubTab = "overview";
export const QA_SUB_TAB_PARAM = "subtab";

/** Reads ?subtab=… on the QA platform tab; anything else is the default sub-tab. */
export function parseQaSubTab(search: string): QaSubTab {
  if (parseNav(search).tab !== "qa-platform") return DEFAULT_QA_SUB_TAB;
  const value = new URLSearchParams(search).get(QA_SUB_TAB_PARAM);
  return QA_SUB_TABS.includes(value as QaSubTab) ? (value as QaSubTab) : DEFAULT_QA_SUB_TAB;
}

/** Writes the QA sub-tab into a query string, keeping any other parameters. */
export function qaSubTabToSearch(subTab: QaSubTab, currentSearch = ""): string {
  const params = new URLSearchParams(currentSearch);
  if (subTab === DEFAULT_QA_SUB_TAB) params.delete(QA_SUB_TAB_PARAM);
  else params.set(QA_SUB_TAB_PARAM, subTab);
  const query = params.toString();
  return query ? `?${query}` : "";
}

/** The URL's search part for `subTab`, or null when the URL needs no change (or is not on the QA tab). */
function qaSubTabUrlChange(subTab: QaSubTab): string | null {
  const { pathname, search, hash } = window.location;
  if (parseNav(search).tab !== "qa-platform") return null;
  const nextSearch = qaSubTabToSearch(subTab, search);
  return nextSearch === search ? null : `${pathname}${nextSearch}${hash}`;
}

/**
 * The QA section's sub-tab, kept in the URL (?tab=qa-platform&subtab=…) so
 * refresh, Back and Forward return to the same sub-tab. Each change adds one
 * history entry. The last sub-tab is remembered while another main tab is
 * open; `syncToUrl` writes it back when the QA tab opens again.
 */
export function useUrlQaSubTab() {
  const [subTab, setSubTabState] = useState<QaSubTab>(() => parseQaSubTab(window.location.search));

  useEffect(() => {
    const onPopState = () => {
      if (parseNav(window.location.search).tab === "qa-platform") {
        setSubTabState(parseQaSubTab(window.location.search));
      }
    };
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, []);

  const setSubTab = useCallback((next: QaSubTab) => {
    setSubTabState(next);
    const url = qaSubTabUrlChange(next);
    if (url !== null) window.history.pushState(window.history.state, "", url);
  }, []);

  // Replaces (not pushes) the current entry: opening the QA tab already added one.
  const syncToUrl = useCallback((current: QaSubTab) => {
    const url = qaSubTabUrlChange(current);
    if (url !== null) window.history.replaceState(window.history.state, "", url);
  }, []);

  return { subTab, setSubTab, syncToUrl };
}
