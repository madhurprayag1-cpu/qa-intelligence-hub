import { fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";
import * as sentry from "../sentry";
import { ErrorBoundary } from "./ErrorBoundary";

let shouldThrow = true;

function Flaky() {
  if (shouldThrow) throw new Error("render exploded");
  return <p>View content</p>;
}

function Sibling() {
  const [count, setCount] = useState(0);
  return (
    <button type="button" onClick={() => setCount((c) => c + 1)}>
      clicked {count}
    </button>
  );
}

describe("ErrorBoundary", () => {
  it("shows a fallback for a crashing view, keeps siblings working, and recovers on Try again", () => {
    shouldThrow = true;
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => {});

    render(
      <>
        <ErrorBoundary name="FinTech">
          <Flaky />
        </ErrorBoundary>
        <Sibling />
      </>,
    );

    expect(screen.getByTestId("view-error-boundary")).toHaveTextContent("The FinTech view hit an unexpected error.");
    expect(consoleError).toHaveBeenCalled();
    fireEvent.click(screen.getByText("clicked 0"));
    expect(screen.getByText("clicked 1")).toBeInTheDocument();

    shouldThrow = false;
    fireEvent.click(screen.getByTestId("view-error-boundary-retry"));

    expect(screen.getByText("View content")).toBeInTheDocument();
    expect(screen.queryByTestId("view-error-boundary")).not.toBeInTheDocument();
  });

  it("renders children unchanged when nothing throws", () => {
    shouldThrow = false;
    render(
      <ErrorBoundary name="Telecom">
        <Flaky />
      </ErrorBoundary>,
    );

    expect(screen.getByText("View content")).toBeInTheDocument();
  });

  it("passes a caught render error to the Sentry reporter (a no-op while Sentry is off)", () => {
    shouldThrow = true;
    vi.spyOn(console, "error").mockImplementation(() => {});
    const report = vi.spyOn(sentry, "reportRenderError");

    render(
      <ErrorBoundary name="Airline">
        <Flaky />
      </ErrorBoundary>,
    );

    expect(report).toHaveBeenCalledWith(expect.objectContaining({ message: "render exploded" }), expect.any(String));
  });
});
