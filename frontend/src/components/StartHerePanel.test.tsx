import { act, render, renderHook, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { StartHerePanel } from "./StartHerePanel";
import { AUTHOR_NAME, INTRO_DISMISSED_KEY, REPO_URL, START_HERE_BUTTON_ID, TOUR_STEPS, useStartHere } from "./startHere";
import type { TourStepId } from "./startHere";

/** The panel wired to its hook, with a header button, as the app shell uses it. */
function Harness({ onTourStep = () => {} }: { onTourStep?: (step: TourStepId) => void }) {
  const { open, dismiss, reopen, focusRequest } = useStartHere();
  return (
    <>
      <button type="button" id={START_HERE_BUTTON_ID} onClick={reopen} data-testid="start-here-open">
        Start here
      </button>
      <StartHerePanel open={open} onDismiss={dismiss} onTourStep={onTourStep} focusRequest={focusRequest} />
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
    expect(panel).toHaveTextContent("portfolio Quality Engineering project");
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

  it("marks the tour stop the user is on", () => {
    render(<StartHerePanel open onDismiss={() => {}} onTourStep={() => {}} currentStep="manage" />);

    expect(screen.getByRole("button", { name: "Open booking tracker" })).toHaveAttribute("aria-current", "step");
    expect(screen.getByRole("button", { name: "Open flight search" })).not.toHaveAttribute("aria-current");
  });

  it("hides when dismissed and stays hidden on the next visit", async () => {
    const user = userEvent.setup();
    const { unmount } = render(<Harness />);

    await user.click(screen.getByRole("button", { name: "Dismiss the start here panel" }));

    expect(screen.queryByTestId("intro-panel")).not.toBeInTheDocument();
    expect(window.localStorage.getItem(INTRO_DISMISSED_KEY)).toBe("1");
    // Focus does not get lost with the panel: it moves to the header button.
    expect(screen.getByTestId("start-here-open")).toHaveFocus();

    unmount();
    render(<Harness />);
    expect(screen.queryByTestId("intro-panel")).not.toBeInTheDocument();
  });

  it("reopens from the header button and moves focus to the panel", async () => {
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
