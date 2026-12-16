import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { App } from "./App";
import { jsonResponse, stubFetch } from "./test/fetchMock";

// Gap review S29: a path that is not the app's shows a not-found view, not the app.
afterEach(() => {
  window.history.replaceState(null, "", "/");
});

describe("App at an unknown path", () => {
  it("shows the not-found view and makes no API request", () => {
    const fetchMock = stubFetch(() => jsonResponse({ detail: "unexpected" }, 503));
    window.history.replaceState(null, "", "/smoke-check/deep-link?domain=fintech");

    render(<App />);

    expect(screen.getByTestId("not-found-view")).toBeInTheDocument();
    expect(screen.getByTestId("not-found-path")).toHaveTextContent("/smoke-check/deep-link");
    expect(screen.queryByTestId("domain-selector")).not.toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("shows the app at /index.html", async () => {
    stubFetch(() => jsonResponse({ detail: "unavailable in unit tests" }, 503));
    window.history.replaceState(null, "", "/index.html");

    render(<App />);

    expect(await screen.findByTestId("domain-selector")).toBeInTheDocument();
    expect(screen.queryByTestId("not-found-view")).not.toBeInTheDocument();
  });
});
