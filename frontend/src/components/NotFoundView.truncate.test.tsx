import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { NotFoundView } from "./NotFoundView";

const MAX_PATH_LENGTH = 80;

function shownPath(): string {
  return screen.getByTestId("not-found-path").textContent ?? "";
}

describe("NotFoundView path truncation", () => {
  it("AC1: cuts a path longer than 80 characters to 79 characters plus an ellipsis", () => {
    const longPath = "/" + "a".repeat(120);
    render(<NotFoundView pathname={longPath} />);
    const shown = shownPath();
    expect(shown).toHaveLength(MAX_PATH_LENGTH);
    expect(shown.endsWith("…")).toBe(true);
    expect(shown).toBe(longPath.slice(0, MAX_PATH_LENGTH - 1) + "…");
  });

  it("AC1: cuts a path of 81 characters (one over the limit)", () => {
    const path = "/" + "b".repeat(80);
    expect(path).toHaveLength(81);
    render(<NotFoundView pathname={path} />);
    const shown = shownPath();
    expect(shown).toHaveLength(MAX_PATH_LENGTH);
    expect(shown).toBe(path.slice(0, MAX_PATH_LENGTH - 1) + "…");
  });

  it("AC2: shows a path of exactly 80 characters unchanged", () => {
    const path = "/" + "c".repeat(79);
    expect(path).toHaveLength(MAX_PATH_LENGTH);
    render(<NotFoundView pathname={path} />);
    expect(shownPath()).toBe(path);
  });

  it("AC3: shows a single slash for an empty path", () => {
    render(<NotFoundView pathname="" />);
    expect(shownPath()).toBe("/");
  });

  it("AC4: shows a script tag as plain text and creates no script element", () => {
    const path = "/<script>alert(1)</script>";
    const { container } = render(<NotFoundView pathname={path} />);
    expect(shownPath()).toBe(path);
    expect(container.querySelector("script")).toBeNull();
    expect(document.querySelector("script")).toBeNull();
  });
});
