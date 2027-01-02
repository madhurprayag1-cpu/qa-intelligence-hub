/** State of the About page (AboutPage.tsx). It lives in the URL as ?page=about, so it can be shared. */
import { useCallback, useEffect, useState } from "react";

export const ABOUT_PARAM = "page";
export const ABOUT_VALUE = "about";

/** Where a button on the About page goes. "flow" is the "See the full flow" page in the QA section. */
export type AboutTarget = "flights" | "manage" | "domains" | "qa-overview" | "qa-tests" | "flow";

function readOpen(): boolean {
  return new URLSearchParams(window.location.search).get(ABOUT_PARAM) === ABOUT_VALUE;
}

function withAboutParam(search: string, open: boolean): string {
  const params = new URLSearchParams(search);
  if (open) params.set(ABOUT_PARAM, ABOUT_VALUE);
  else params.delete(ABOUT_PARAM);
  const query = params.toString();
  return query ? `?${query}` : "";
}

/** Open/closed state of the About page, kept in the URL so Back and Forward work. */
export function useAboutPage() {
  const [open, setOpen] = useState<boolean>(readOpen);

  useEffect(() => {
    const onPopState = () => setOpen(readOpen());
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, []);

  const show = useCallback(() => {
    const { pathname, search, hash } = window.location;
    window.history.pushState(window.history.state, "", `${pathname}${withAboutParam(search, true)}${hash}`);
    setOpen(true);
  }, []);

  /**
   * Leaves the page. The About entry stays in the history, so Back returns to
   * it: a new entry without ?page=about is added in front of whatever follows.
   */
  const hide = useCallback(() => {
    if (readOpen()) {
      const { pathname, search, hash } = window.location;
      window.history.pushState(window.history.state, "", `${pathname}${withAboutParam(search, false)}${hash}`);
    }
    setOpen(false);
  }, []);

  return { open, show, hide };
}
