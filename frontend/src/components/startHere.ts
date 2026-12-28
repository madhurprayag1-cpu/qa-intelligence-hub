/** State and content of the "Start here" panel (StartHerePanel.tsx), shared with the app shell. */
import { useCallback, useState } from "react";

export const INTRO_DISMISSED_KEY = "qa_hub_intro_dismissed";
export const REPO_URL = "https://github.com/madhurprayag1-cpu/qa-intelligence-hub";
export const AUTHOR_NAME = "Madhur Prayag";
/** id of the header button that opens the panel again; focus returns there on Dismiss. */
export const MAIN_CONTENT_ID = "main-content";

/** One stop of the short tour; the app shell decides where each stop navigates. */
export type TourStepId = "flights" | "manage" | "domains" | "qa-overview" | "qa-tests";

export interface TourStep {
  id: TourStepId;
  title: string;
  text: string;
  /** Visible button text; unique, so each button has its own accessible name. */
  action: string;
}

export const TOUR_STEPS: readonly TourStep[] = [
  {
    id: "flights",
    title: "Search flights",
    text: "The Airline demo: search a route such as ATH → SKG and compare flights, seats and prices.",
    action: "Open flight search",
  },
  {
    id: "manage",
    title: "Booking tracker",
    text: "See how a booking is tracked by its reference. Saved bookings are hidden in the public demo.",
    action: "Open booking tracker",
  },
  {
    id: "domains",
    title: "Try another domain",
    text: "Healthcare, FinTech, E-Commerce and Telecom demos. The Domain SUT bar switches between all five.",
    action: "Open Healthcare demo",
  },
  {
    id: "qa-overview",
    title: "QA platform",
    text: "QA Architecture & Quality Gates: how the test layers, rule-based QA assistants (no LLM) and release gate fit together.",
    action: "Open QA overview",
  },
  {
    id: "qa-tests",
    title: "Stored CI results",
    text: "Test Explorer lists the stored results of the CI test runs.",
    action: "Open Test Explorer",
  },
];

/** False while the element, or a parent inside `root`, is hidden with display: none. */
function isShown(element: HTMLElement, root: HTMLElement): boolean {
  for (let node: HTMLElement | null = element; node && node !== root; node = node.parentElement) {
    if (window.getComputedStyle(node).display === "none") return false;
  }
  return true;
}

/**
 * Scrolls the opened panel into view and focuses its first heading, so a tour
 * click shows (and announces) where it went. A view loads its code on first
 * use, so this waits for the heading; it gives up as soon as the user does
 * something else. Returns the cleanup.
 */
export function focusOpenedPanel(panel: HTMLElement): () => void {
  const tryFocus = (): boolean => {
    const headings = Array.from(panel.querySelectorAll<HTMLElement>("h2, h3"));
    // React keeps the previous view in the page, hidden, while the next one loads.
    const heading = headings.find((candidate) => isShown(candidate, panel));
    if (!heading) return false;
    if (!heading.hasAttribute("tabindex")) heading.tabIndex = -1;
    heading.focus({ preventScroll: true });
    // jsdom has no scrollIntoView.
    if (typeof heading.scrollIntoView === "function") heading.scrollIntoView({ block: "start" });
    return true;
  };
  if (tryFocus()) return () => {};

  const observer = new MutationObserver(() => {
    if (tryFocus()) stop();
  });
  function stop() {
    observer.disconnect();
    document.removeEventListener("pointerdown", stop);
    document.removeEventListener("keydown", stop);
  }
  observer.observe(panel, { childList: true, subtree: true, attributes: true, attributeFilter: ["style"] });
  document.addEventListener("pointerdown", stop);
  document.addEventListener("keydown", stop);
  return stop;
}

function readDismissed(): boolean {
  try {
    return window.localStorage.getItem(INTRO_DISMISSED_KEY) === "1";
  } catch {
    return false;
  }
}

function writeDismissed(dismissed: boolean): void {
  try {
    if (dismissed) window.localStorage.setItem(INTRO_DISMISSED_KEY, "1");
    else window.localStorage.removeItem(INTRO_DISMISSED_KEY);
  } catch {
    // Storage can be blocked; the choice still holds for this visit.
  }
}

/**
 * Open/closed state of the Start here panel. It is open on a first visit,
 * stays closed after Dismiss (remembered in localStorage), and the footer's
 * "Start here" button opens it again.
 *
 * It also shows under browser automation: existing end-to-end specs
 * (tests/ui/mobile_layout.spec.ts) expect it on "/" and dismiss it themselves.
 */
export function useStartHere() {
  const [open, setOpen] = useState<boolean>(() => !readDismissed());
  // Bumped on each reopen so the panel moves keyboard focus to its heading.
  const [focusRequest, setFocusRequest] = useState(0);

  const dismiss = useCallback(() => {
    setOpen(false);
    writeDismissed(true);
    // The focused Dismiss button disappears with the panel: keep focus nearby, not down in the footer.
    document.getElementById(MAIN_CONTENT_ID)?.focus({ preventScroll: true });
  }, []);

  const reopen = useCallback(() => {
    setOpen(true);
    writeDismissed(false);
    setFocusRequest((n) => n + 1);
  }, []);

  return { open, dismiss, reopen, focusRequest };
}
