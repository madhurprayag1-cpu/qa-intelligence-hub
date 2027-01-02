import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { TestTrendArrow } from "./TestTrendArrow";

const base = { label: "x", runs_requested: 10, other: 0 };

describe("TestTrendArrow", () => {
  it("shows no arrow when no pass or fail is retained", () => {
    const { container } = render(<TestTrendArrow trend={null} testId="CAP-1" onOpen={() => {}} />);
    expect(container).toBeEmptyDOMElement();
  });

  it.each([
    ["up", { ...base, direction: "UP" as const, passed: 7, failed: 0, runs_recorded: 7, label: "All recorded runs passed: 7 passed, 0 failed, 0 other of 7 recorded" }, "↑", "Passing 7/7"],
    ["down", { ...base, direction: "DOWN" as const, passed: 0, failed: 10, runs_recorded: 10, label: "All recorded runs failed: 0 passed, 10 failed, 0 other of 10 recorded" }, "↓", "Failing 10/10"],
    ["mixed", { ...base, direction: "RIGHT" as const, passed: 5, failed: 5, runs_recorded: 10, label: "Mixed results across recorded runs: 5 passed, 5 failed, 0 other of 10 recorded" }, "→", "Mixed 5/10"],
  ])("shows the %s direction as text, a count and an accessible name", (_name, trend, glyph, text) => {
    render(<TestTrendArrow trend={trend} testId="CAP-1" onOpen={() => {}} />);
    const button = screen.getByTestId("test-trend-CAP-1");
    expect(button).toHaveTextContent(glyph);
    expect(button).toHaveTextContent(text);
    expect(button).toHaveAccessibleName(`${text}. ${trend.label}. Open history.`);
    expect(button.getAttribute("aria-label")?.startsWith(text)).toBe(true); // label in name
  });

  it("opens history by click and keyboard without reaching the row", async () => {
    const onOpen = vi.fn();
    const onRow = vi.fn();
    render(
      <TestTrendArrow trend={{ ...base, direction: "UP", passed: 3, failed: 0, runs_recorded: 3 }} testId="CAP-1" onOpen={onOpen} />
    );
    document.body.addEventListener("click", onRow);
    const button = screen.getByRole("button");
    fireEvent.click(button);
    button.focus();
    await userEvent.keyboard("{Enter}");
    expect(onOpen).toHaveBeenCalledTimes(2);
    expect(onOpen).toHaveBeenCalledWith(button);
    expect(onRow).not.toHaveBeenCalled();
    document.body.removeEventListener("click", onRow);
  });
});
