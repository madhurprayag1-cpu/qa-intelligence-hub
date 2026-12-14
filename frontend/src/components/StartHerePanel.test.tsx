import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { INTRO_DISMISSED_KEY, REPO_URL, StartHerePanel } from "./StartHerePanel";

describe("StartHerePanel", () => {
  it("explains what the site is and links to the GitHub repository", () => {
    render(<StartHerePanel />);

    const panel = screen.getByRole("region", { name: "Start here" });
    expect(panel).toHaveTextContent("portfolio Quality Engineering project");
    expect(panel).toHaveTextContent("five demo domains");
    expect(panel).toHaveTextContent("QA Architecture & Quality Gates");
    const link = screen.getByTestId("intro-panel-repo-link");
    expect(link).toHaveAttribute("href", REPO_URL);
    expect(link).toHaveAttribute("rel", "noreferrer");
  });

  it("hides when dismissed and stays hidden on the next visit", async () => {
    const user = userEvent.setup();
    const { unmount } = render(<StartHerePanel />);

    await user.click(screen.getByRole("button", { name: "Dismiss the start here panel" }));

    expect(screen.queryByTestId("intro-panel")).not.toBeInTheDocument();
    expect(window.localStorage.getItem(INTRO_DISMISSED_KEY)).toBe("1");

    unmount();
    render(<StartHerePanel />);
    expect(screen.queryByTestId("intro-panel")).not.toBeInTheDocument();
  });

  it("still dismisses for this visit when storage is blocked", async () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    const user = userEvent.setup();
    render(<StartHerePanel />);

    await user.click(screen.getByTestId("intro-panel-dismiss"));

    expect(screen.queryByTestId("intro-panel")).not.toBeInTheDocument();
  });
});
