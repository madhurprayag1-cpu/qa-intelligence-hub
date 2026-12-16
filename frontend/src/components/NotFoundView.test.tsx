import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { NotFoundView } from "./NotFoundView";

describe("NotFoundView", () => {
  it("names the missing path and links back to the home page", () => {
    render(<NotFoundView pathname="/no-such-page" />);
    expect(screen.getByRole("heading", { level: 1, name: "Page not found" })).toBeInTheDocument();
    expect(screen.getByTestId("not-found-path")).toHaveTextContent("/no-such-page");
    expect(screen.getByRole("link", { name: "Go to the home page" })).toHaveAttribute("href", "/");
  });

  it("is a labelled main landmark", () => {
    render(<NotFoundView pathname="/x" />);
    expect(screen.getByRole("main", { name: "Page not found" })).toBeInTheDocument();
  });
});
