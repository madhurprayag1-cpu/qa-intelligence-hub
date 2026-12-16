/** State and content of the "Start here" panel (StartHerePanel.tsx), shared with the app shell. */
import { useCallback, useState } from "react";

export const INTRO_DISMISSED_KEY = "qa_hub_intro_dismissed";
export const REPO_URL = "https://github.com/madhurprayag1-cpu/qa-intelligence-hub";
export const AUTHOR_NAME = "Madhur Prayag";
/** id of the header button that opens the panel again; focus returns there on Dismiss. */
export const START_HERE_BUTTON_ID = "start-here-open";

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
    text: "The Airline demo: search a route such as ATH → SKG, then book and pay with a 3DS check.",
    action: "Open flight search",
  },
  {
    id: "manage",
    title: "Track a booking",
    text: "Look up a booking by its reference and see its status.",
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
    text: "QA Architecture & Quality Gates: how the test layers, AI checks and release gate fit together.",
    action: "Open QA overview",
  },
  {
    id: "qa-tests",
    title: "Stored CI results",
    text: "Test Explorer lists the stored results of the CI test runs.",
    action: "Open Test Explorer",
  },
];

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
 * stays closed after Dismiss (remembered in localStorage), and the header's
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
    // The focused Dismiss button disappears with the panel: keep focus nearby.
    document.getElementById(START_HERE_BUTTON_ID)?.focus();
  }, []);

  const reopen = useCallback(() => {
    setOpen(true);
    writeDismissed(false);
    setFocusRequest((n) => n + 1);
  }, []);

  return { open, dismiss, reopen, focusRequest };
}
