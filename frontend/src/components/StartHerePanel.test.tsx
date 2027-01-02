/// <reference types="node" />
import { readFileSync } from "node:fs";
import { act, fireEvent, render, renderHook, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { StartHerePanel } from "./StartHerePanel";
import {
  AUTHOR_NAME,
  INTRO_DISMISSED_KEY,
  MAIN_CONTENT_ID,
  REPO_URL,
  TOUR_STEPS,
  focusOpenedPanel,
  useStartHere,
} from "./startHere";
import type { TourStepId } from "./startHere";

/** The panel wired to its hook, with the page content and a footer button, as the app shell uses it. */
function Harness({ onTourStep = () => {} }: { onTourStep?: (step: TourStepId) => void }) {
  const { open, dismiss, reopen, focusRequest } = useStartHere();
  return (
    <>
      <main id={MAIN_CONTENT_ID} tabIndex={-1}>
        <StartHerePanel open={open} onDismiss={dismiss} onTourStep={onTourStep} focusRequest={focusRequest} />
      </main>
      <button type="button" onClick={reopen} data-testid="start-here-open">
        Start here
      </button>
    </>
  );
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("StartHerePanel", () => {
  it("shows on a first visit and explains what the site is and who built it", () => {
    render(<Harness />);

    const panel = screen.getByRole("region", { name: "Start here" });
    expect(panel).toHaveTextContent("QA Intelligence Hub is a QA portfolio");
    expect(panel).toHaveTextContent("QA portfolio project (Quality Engineering)");
    expect(panel).toHaveTextContent("five demo domains");
    expect(panel).toHaveTextContent(`Built by ${AUTHOR_NAME}`);
    expect(AUTHOR_NAME).toBe("Madhur Prayag");
  });

  it("links to the GitHub repository in a new tab", () => {
    render(<Harness />);

    const link = screen.getByRole("link", { name: /GitHub repository/ });
    expect(link).toHaveAttribute("href", REPO_URL);
    expect(REPO_URL).toBe("https://github.com/madhurprayag1-cpu/qa-intelligence-hub");
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
  });

  it("has a 4 to 6 step tour whose buttons navigate to each area", async () => {
    const onTourStep = vi.fn<(step: TourStepId) => void>();
    const user = userEvent.setup();
    render(<Harness onTourStep={onTourStep} />);

    const tour = screen.getByRole("list", { name: "Quick tour" });
    expect(TOUR_STEPS.length).toBeGreaterThanOrEqual(4);
    expect(TOUR_STEPS.length).toBeLessThanOrEqual(6);
    expect(tour.querySelectorAll("li")).toHaveLength(TOUR_STEPS.length);

    for (const step of TOUR_STEPS) {
      await user.click(screen.getByRole("button", { name: step.action }));
    }
    expect(onTourStep.mock.calls.map(([id]) => id)).toEqual(TOUR_STEPS.map((step) => step.id));
    expect(screen.getByRole("button", { name: "Open QA overview" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Open Test Explorer" })).toBeInTheDocument();
  });

  it("promises only what works in the read-only public demo", () => {
    render(<Harness />);

    const tour = screen.getByTestId("intro-tour");
    expect(tour).not.toHaveTextContent(/book and pay/i);
    expect(screen.getByTestId("intro-tour-step-flights")).toHaveTextContent("compare flights, seats and prices");
    expect(screen.getByTestId("intro-tour-step-manage")).toHaveTextContent("hidden in the public demo");
    expect(screen.getByTestId("intro-tour-step-qa-overview")).toHaveTextContent("rule-based QA assistants (no LLM)");
  });

  it("marks the tour stop the user is on", () => {
    render(<StartHerePanel open onDismiss={() => {}} onTourStep={() => {}} currentStep="manage" />);

    expect(screen.getByRole("button", { name: "Open booking tracker" })).toHaveAttribute("aria-current", "step");
    expect(screen.getByRole("button", { name: "Open flight search" })).not.toHaveAttribute("aria-current");
  });

  it("hides when dismissed and stays hidden on the next visit", () => {
    const originalFocus = Object.getOwnPropertyDescriptor(HTMLElement.prototype, "focus")?.value as (
      this: HTMLElement, options?: FocusOptions,
    ) => void;
    const focus = vi.spyOn(HTMLElement.prototype, "focus").mockImplementation(function (this: HTMLElement, options) {
      originalFocus.call(this, options);
      if (this.id === MAIN_CONTENT_ID) {
        // Reproduce the mobile browser's focus-induced jump, and ensure
        // the call happens only after React has removed the clicked button.
        expect(screen.queryByTestId("intro-panel")).not.toBeInTheDocument();
        vi.stubGlobal("scrollY", 400);
      }
    });
    const scroll = vi.spyOn(window, "scrollTo").mockImplementation((...args: unknown[]) => {
      const options = args[0];
      if (options && typeof options === "object" && "top" in options && typeof options.top === "number") {
        vi.stubGlobal("scrollY", options.top);
      }
    });
    let nextFrame: FrameRequestCallback | undefined;
    const frame = vi.spyOn(window, "requestAnimationFrame").mockImplementation((callback) => {
      nextFrame = callback;
      return 1;
    });
    const cancel = vi.spyOn(window, "cancelAnimationFrame").mockImplementation(() => {
      nextFrame = undefined;
    });

    try {
      // Top stays at the top; an already-scrolled visitor also keeps their
      // position rather than being yanked to the top on dismissal.
      for (const top of [0, 120]) {
        window.localStorage.removeItem(INTRO_DISMISSED_KEY);
        vi.stubGlobal("scrollY", top);
        focus.mockClear();
        scroll.mockClear();
        frame.mockClear();
        const { unmount } = render(<Harness />);
        expect(scroll).not.toHaveBeenCalled();
        fireEvent.click(screen.getByRole("button", { name: "Dismiss the start here panel" }));

        expect(screen.queryByTestId("intro-panel")).not.toBeInTheDocument();
        expect(window.localStorage.getItem(INTRO_DISMISSED_KEY)).toBe("1");
        expect(screen.getByRole("main")).toHaveFocus();
        expect(focus).toHaveBeenCalledWith({ preventScroll: true });
        expect(window.scrollY).toBe(top);
        expect(scroll).toHaveBeenLastCalledWith({ left: window.scrollX, top, behavior: "instant" });
        expect(frame).toHaveBeenCalledTimes(1);

        // Reproduce a deferred browser jump during the next animation frame.
        vi.stubGlobal("scrollY", 300);
        const callback = nextFrame;
        expect(callback).toBeDefined();
        act(() => callback?.(0));
        expect(window.scrollY).toBe(top);
        expect(scroll).toHaveBeenCalledTimes(2);

        unmount();
        const nextVisit = render(<Harness />);
        expect(screen.queryByTestId("intro-panel")).not.toBeInTheDocument();
        expect(scroll).toHaveBeenCalledTimes(2);
        nextVisit.unmount();
      }

      // A new user action cancels the deferred correction rather than
      // overriding their own scroll. The next visit is still dismissed.
      window.localStorage.removeItem(INTRO_DISMISSED_KEY);
      vi.stubGlobal("scrollY", 0);
      const visit = render(<Harness />);
      fireEvent.click(screen.getByRole("button", { name: "Dismiss the start here panel" }));
      scroll.mockClear();
      fireEvent.wheel(document.body);
      expect(cancel).toHaveBeenCalledWith(1);
      expect(nextFrame).toBeUndefined();
      expect(scroll).not.toHaveBeenCalled();
      visit.unmount();
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("reopens from the footer button and moves focus to the panel", async () => {
    window.localStorage.setItem(INTRO_DISMISSED_KEY, "1");
    const user = userEvent.setup();
    render(<Harness />);
    expect(screen.queryByTestId("intro-panel")).not.toBeInTheDocument();

    await user.click(screen.getByTestId("start-here-open"));

    expect(screen.getByRole("region", { name: "Start here" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Start here" })).toHaveFocus();
    expect(window.localStorage.getItem(INTRO_DISMISSED_KEY)).toBeNull();
  });

  it("still shows under browser automation, which existing e2e specs rely on", () => {
    Object.defineProperty(window.navigator, "webdriver", { value: true, configurable: true });
    try {
      const { result } = renderHook(() => useStartHere());

      expect(result.current.open).toBe(true);
    } finally {
      Reflect.deleteProperty(window.navigator, "webdriver");
    }
  });

  it("still dismisses and reopens for this visit when storage is blocked", () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    vi.spyOn(Storage.prototype, "removeItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    const { result } = renderHook(() => useStartHere());
    expect(result.current.open).toBe(true);

    act(() => result.current.dismiss());
    expect(result.current.open).toBe(false);

    act(() => result.current.reopen());
    expect(result.current.open).toBe(true);
  });
});

describe("focusOpenedPanel", () => {
  function heading(text: string) {
    const element = document.createElement("h2");
    element.textContent = text;
    return element;
  }

  function openPanel(...children: Node[]) {
    const panel = document.createElement("div");
    panel.append(...children);
    document.body.append(panel);
    return panel;
  }

  afterEach(() => {
    document.body.replaceChildren();
  });

  it("waits for a view that is still loading and skips the hidden previous one", async () => {
    const oldView = document.createElement("div");
    oldView.style.setProperty("display", "none", "important");
    oldView.append(heading("Old view"));
    const panel = openPanel(oldView);
    focusOpenedPanel(panel);
    expect(document.body).toHaveFocus();

    const newView = document.createElement("section");
    newView.append(heading("New view"));
    panel.append(newView);

    await vi.waitFor(() => expect(screen.getByText("New view")).toHaveFocus());
  });

  it("does not take the focus once the user has pressed a key", async () => {
    const panel = openPanel();
    const user = userEvent.setup();
    focusOpenedPanel(panel);
    await user.keyboard("{Tab}");

    panel.append(heading("Late view"));
    // Mutation observers run in a microtask; let it pass.
    await Promise.resolve();

    expect(screen.getByText("Late view")).not.toHaveFocus();
  });
});

// Read from disk: Vitest turns CSS imports (even ?raw) into empty modules.
// A helper, not a literal new URL(...): Vite rewrites literal asset URLs.
const fromHere = (rel: string) => decodeURIComponent(new URL(rel, import.meta.url).pathname);
const indexCss = readFileSync(fromHere("../index.css"), "utf8");
const cssRule = (selector: string): string => {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const match = new RegExp(`(?:^|\\n)${escaped}\\s*\\{([^}]*)\\}`).exec(indexCss);
  return match?.[1] ?? "";
};

/*
 * The panel sits above every element the visual baselines snapshot
 * (tests/ui/visual/key_journeys_visual.spec.ts). The safety notice adds a
 * sixth direct text block to the panel. At 14px x 1.6 = 22.4px per line,
 * the number of wrapped lines affects the fractional y offset below it.
 * A changed offset can cause one-pixel box and anti-aliasing differences.
 * These checks guard the intended text structure and whole-pixel tour rows;
 * snapshots must be reviewed when the panel's content intentionally changes.
 */
describe("StartHerePanel height keeps the visual baselines' sub-pixel offset", () => {
  it("gives the tour rows whole-pixel line-heights", () => {
    expect(cssRule(".intro-tour-title")).toMatch(/line-height:\s*22px;/);
    expect(cssRule(".intro-tour-text")).toMatch(/line-height:\s*20px;/);
    expect(cssRule(".intro-tour-btn")).toMatch(/line-height:\s*16px;/);
  });

  it("keeps exactly six text blocks on the panel's 22.4px line-height (including the safety notice)", () => {
    render(<Harness />);
    const panel = screen.getByTestId("intro-panel");
    const inheriting = Array.from(panel.children).filter((el) => el.tagName === "P" || el.tagName === "H3");
    expect(inheriting.map((el) => el.getAttribute("data-testid") ?? el.tagName)).toEqual([
      "intro-panel-about",
      "intro-panel-safety-notice",
      "intro-panel-author",
      "H3",
      "intro-tour-hint",
      "P",
    ]);
    // None of them overrides the panel's line-height.
    for (const selector of [".intro-panel-text", ".intro-panel-subtitle", ".intro-tour-hint"]) {
      expect(cssRule(selector)).not.toMatch(/line-height/);
    }
    expect(cssRule(".intro-panel")).toMatch(/font-size:\s*14px;[\s\S]*line-height:\s*1\.6;/);
  });
});
