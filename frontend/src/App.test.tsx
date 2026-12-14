import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { App } from "./App";
import type { Airport, Flight, HealthStatus } from "./types";
import { jsonResponse, stubFetch } from "./test/fetchMock";

const AIRPORTS: Airport[] = [
  { id: 1, code: "ATH", name: "Athens International", city: "Athens", country: "GR", timezone: "Europe/Athens", active: true },
  { id: 2, code: "SKG", name: "Thessaloniki Macedonia", city: "Thessaloniki", country: "GR", timezone: "Europe/Athens", active: true },
];

const HEALTHY: HealthStatus = { status: "healthy", service: "qa-intelligence-hub", version: "1.0.0" };

type Route = { match: (url: string) => boolean; respond: () => Response };

/**
 * Stubs the backend for App's mount-time requests. Anything not routed answers
 * 503, which every App loader already tolerates, so tests stay hermetic.
 */
function stubBackend(routes: Route[] = []) {
  const defaults: Route[] = [
    { match: (url) => url.endsWith("/health"), respond: () => jsonResponse(HEALTHY) },
    { match: (url) => url.endsWith("/airports"), respond: () => jsonResponse(AIRPORTS) },
    {
      match: (url) => url.endsWith("/auth/demo-session"),
      respond: () => jsonResponse({ access_token: "demo-token", user: { id: 1, email: "demo@example.com", name: "Demo", role: "demo" } }),
    },
  ];
  return stubFetch((url) => {
    const route = [...routes, ...defaults].find((candidate) => candidate.match(url));
    return route ? route.respond() : jsonResponse({ detail: "unavailable in unit tests" }, 503);
  });
}

describe("App", () => {
  it("shows the backend health reported by the API", async () => {
    stubBackend();

    render(<App />);

    expect(await screen.findByText("Backend: HEALTHY")).toBeInTheDocument();
    expect(screen.queryByTestId("readonly-demo-banner")).not.toBeInTheDocument();
  });

  it("shows a connecting state when the health check fails", async () => {
    stubBackend([{ match: (url) => url.endsWith("/health"), respond: () => jsonResponse({}, 503) }]);

    render(<App />);

    // Airports load after the health request, so once they render the health result has settled.
    await within(screen.getByTestId("origin-select")).findAllByRole("option");
    expect(screen.getByTestId("health-status-pill")).toHaveTextContent("Connecting...");
  });

  it("fills the route selectors with the airports from the API", async () => {
    stubBackend();

    render(<App />);

    const origin = screen.getByTestId("origin-select");
    const options = await within(origin).findAllByRole("option");
    expect(options.map((option) => option.textContent)).toEqual([
      "ATH - Athens (Athens International)",
      "SKG - Thessaloniki (Thessaloniki Macedonia)",
    ]);
    expect(origin).toHaveValue("ATH");
    expect(screen.getByTestId("destination-select")).toHaveValue("SKG");
  });

  it("shows the read-only banner when the backend runs as the public demo", async () => {
    stubBackend([
      {
        match: (url) => url.endsWith("/health"),
        respond: () => jsonResponse({ ...HEALTHY, public_demo_read_only: true }),
      },
    ]);

    render(<App />);

    expect(await screen.findByTestId("readonly-demo-banner")).toHaveTextContent("Read-only public demo");
  });

  it("shows an error banner when airports cannot be loaded", async () => {
    stubBackend([{ match: (url) => url.endsWith("/airports"), respond: () => jsonResponse({}, 500) }]);

    render(<App />);

    const banner = await screen.findByTestId("error-banner");
    expect(banner).toHaveAttribute("role", "alert");
    expect(banner).toHaveTextContent("Failed to load airports");
  });

  it("toggles the theme and remembers the choice", async () => {
    stubColorScheme(false);
    stubBackend();
    const user = userEvent.setup();

    render(<App />);

    const toggle = screen.getByTestId("theme-toggle-btn");
    expect(toggle).toHaveAccessibleName("Switch to light mode");
    expect(document.documentElement).toHaveAttribute("data-theme", "dark");

    await user.click(toggle);

    expect(toggle).toHaveAccessibleName("Switch to dark mode");
    expect(document.documentElement).toHaveAttribute("data-theme", "light");
    expect(window.localStorage.getItem("qa_hub_theme")).toBe("light");
  });

  it("starts in the saved theme", () => {
    window.localStorage.setItem("qa_hub_theme", "light");
    stubBackend();

    render(<App />);

    expect(screen.getByTestId("theme-toggle-btn")).toHaveAccessibleName("Switch to dark mode");
    expect(document.documentElement).toHaveAttribute("data-theme", "light");
  });

  it("switches the system-under-test domain from the domain tabs", async () => {
    stubBackend();
    const user = userEvent.setup();

    render(<App />);

    const domainTabs = screen.getByRole("tablist", { name: "Domain Selection" });
    const airline = within(domainTabs).getByTestId("domain-select-airline");
    const healthcare = within(domainTabs).getByTestId("domain-select-healthcare");
    expect(airline).toHaveAttribute("aria-selected", "true");
    expect(screen.getByTestId("tab-flights")).toBeInTheDocument();

    await user.click(healthcare);

    expect(healthcare).toHaveAttribute("aria-selected", "true");
    expect(airline).toHaveAttribute("aria-selected", "false");
    expect(screen.queryByTestId("tab-flights")).not.toBeInTheDocument();
    expect(screen.getByTestId("tab-domain-workflow")).toHaveTextContent("Clinical Patient & RX Workflow");
    expect(await screen.findByTestId("healthcare-view")).toBeInTheDocument();
  });

  it("rejects a booking lookup that is neither a reference nor an ID", async () => {
    const fetchMock = stubBackend();
    const user = userEvent.setup();

    render(<App />);
    await user.click(screen.getByTestId("tab-manage"));
    await user.type(screen.getByTestId("lookup-input"), "not-a-booking");
    await user.click(screen.getByTestId("lookup-btn"));

    expect(await screen.findByTestId("error-banner")).toHaveTextContent(
      "Enter a valid booking reference (QAH-XXXX) or numeric ID",
    );
    expect(fetchMock.mock.calls.some(([url]) => String(url).includes("/bookings/"))).toBe(false);
  });

  it("shows the backend error when a booking reference is not found", async () => {
    stubBackend([
      {
        match: (url) => url.includes("/bookings/reference/"),
        respond: () => jsonResponse({ detail: "Booking QAH-ZZZZ not found" }, 404),
      },
    ]);
    const user = userEvent.setup();

    render(<App />);
    await user.click(screen.getByTestId("tab-manage"));
    await user.type(screen.getByTestId("lookup-input"), "QAH-ZZZZ");
    await user.click(screen.getByTestId("lookup-btn"));

    expect(await screen.findByTestId("error-banner")).toHaveTextContent("Booking QAH-ZZZZ not found");
    expect(screen.queryByTestId("lookup-result")).not.toBeInTheDocument();
  });
  it("shows 'unavailable' instead of hard-coded numbers when QA data fails to load", async () => {
    // Catalog summary, defects and AI provider info are not routed, so they answer 503.
    stubBackend();
    const user = userEvent.setup();

    render(<App />);
    await user.click(screen.getByTestId("tab-qa-platform"));

    expect(await screen.findByTestId("stat-total-capabilities")).toHaveTextContent("unavailable");
    expect(screen.getByTestId("stat-engineered-defects")).toHaveTextContent("unavailable");
    expect(screen.getByTestId("stat-ai-provider")).toHaveTextContent("unavailable");
    expect(screen.getByTestId("qa-subtab-tests")).toHaveTextContent("Test Explorer (unavailable)");
    expect(screen.getByTestId("qa-subtab-catalog")).toHaveTextContent("(unavailable)");
    expect(screen.getByTestId("qa-subtab-defects")).toHaveTextContent("(unavailable)");
    expect(screen.queryByText("492")).not.toBeInTheDocument();
  });

  it("shows the capability and defect counts the API returns", async () => {
    stubBackend([
      {
        match: (url) => url.endsWith("/qa/catalog/summary"),
        respond: () =>
          jsonResponse({ total_capabilities: 123, by_domain: {}, by_layer: {}, by_priority: {}, active_domain: "airline" }),
      },
      {
        match: (url) => url.endsWith("/defects"),
        respond: () => jsonResponse([]),
      },
    ]);
    const user = userEvent.setup();

    render(<App />);
    await user.click(screen.getByTestId("tab-qa-platform"));

    await waitFor(() => expect(screen.getByTestId("stat-total-capabilities")).toHaveTextContent("123"));
    // An empty defect list is a real answer: 0, not a made-up fallback.
    await waitFor(() => expect(screen.getByTestId("stat-engineered-defects")).toHaveTextContent("0"));
  });

  it("labels the test runner as a simulated demo", async () => {
    stubBackend();
    const user = userEvent.setup();

    render(<App />);
    await user.click(screen.getByTestId("tab-qa-platform"));
    await user.click(screen.getByTestId("qa-subtab-runner"));

    expect(await screen.findByTestId("test-runner-simulated-badge")).toHaveTextContent("Simulated demo");
    expect(screen.queryByText("Live In-Process Execution")).not.toBeInTheDocument();
  });

  it("shows the start here panel on the home page", () => {
    stubBackend();

    render(<App />);

    expect(screen.getByTestId("intro-panel")).toBeInTheDocument();
  });
});

/** Stubs window.matchMedia so "(prefers-color-scheme: light)" answers `light`. */
function stubColorScheme(light: boolean) {
  const listeners = new Set<(event: MediaQueryListEvent) => void>();
  const query = {
    matches: light,
    media: "(prefers-color-scheme: light)",
    addEventListener: (_type: string, listener: (event: MediaQueryListEvent) => void) => listeners.add(listener),
    removeEventListener: (_type: string, listener: (event: MediaQueryListEvent) => void) => listeners.delete(listener),
  };
  vi.stubGlobal("matchMedia", vi.fn(() => query));
  return {
    change(nextLight: boolean) {
      query.matches = nextLight;
      listeners.forEach((listener) => listener({ matches: nextLight } as MediaQueryListEvent));
    },
  };
}

describe("App theme follows the OS setting", () => {
  it("starts in the OS colour scheme when the user never picked one", () => {
    stubColorScheme(true);
    stubBackend();

    render(<App />);

    expect(document.documentElement).toHaveAttribute("data-theme", "light");
    expect(screen.getByTestId("theme-toggle-btn")).toHaveAccessibleName("Switch to dark mode");
    // Following the OS is not a choice: nothing is saved until the toggle is used.
    expect(window.localStorage.getItem("qa_hub_theme")).toBeNull();
  });

  it("switches live when the OS colour scheme changes", async () => {
    const scheme = stubColorScheme(false);
    stubBackend();

    render(<App />);
    expect(document.documentElement).toHaveAttribute("data-theme", "dark");

    act(() => scheme.change(true));

    await waitFor(() => expect(document.documentElement).toHaveAttribute("data-theme", "light"));
  });

  it("keeps the saved toggle choice over the OS setting", async () => {
    window.localStorage.setItem("qa_hub_theme", "dark");
    const scheme = stubColorScheme(true);
    stubBackend();

    render(<App />);
    expect(document.documentElement).toHaveAttribute("data-theme", "dark");

    act(() => scheme.change(true));
    expect(document.documentElement).toHaveAttribute("data-theme", "dark");
  });

  it("saves the choice only when the toggle is used", async () => {
    stubColorScheme(true);
    stubBackend();
    const user = userEvent.setup();

    render(<App />);
    await user.click(screen.getByTestId("theme-toggle-btn"));

    expect(document.documentElement).toHaveAttribute("data-theme", "dark");
    expect(window.localStorage.getItem("qa_hub_theme")).toBe("dark");
  });
});

describe("App accessibility", () => {
  it("has exactly one level-1 heading", () => {
    stubBackend();

    render(<App />);

    const headings = screen.getAllByRole("heading", { level: 1 });
    expect(headings).toHaveLength(1);
    expect(headings[0]).toHaveTextContent("QA Intelligence Hub");
  });

  it("hides decorative emoji from tab names", () => {
    stubBackend();

    render(<App />);

    expect(screen.getByRole("tab", { name: "Airline (NDC)" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("tab", { name: "Flight Booking & 3DS" })).toHaveAttribute("aria-selected", "true");
  });

  it("links each main tab to the tab panel and uses a roving tabindex", async () => {
    stubBackend();
    const user = userEvent.setup();

    render(<App />);

    const tablist = screen.getByRole("tablist", { name: "Main Navigation" });
    const tabs = within(tablist).getAllByRole("tab");
    expect(tabs.map((tab) => tab.getAttribute("data-testid"))).toEqual(["tab-flights", "tab-manage", "tab-qa-platform"]);
    expect(tabs.map((tab) => tab.tabIndex)).toEqual([0, -1, -1]);
    tabs.forEach((tab) => expect(tab).toHaveAttribute("aria-controls", "main-tabpanel"));
    expect(document.getElementById("main-tabpanel")).toHaveAttribute("role", "tabpanel");
    expect(document.getElementById("main-tabpanel")).toHaveAttribute("aria-labelledby", "main-tab-flights");

    await user.click(screen.getByTestId("tab-manage"));

    expect(tabs.map((tab) => tab.tabIndex)).toEqual([-1, 0, -1]);
    expect(screen.getByTestId("tab-manage")).toHaveAttribute("aria-selected", "true");
    expect(document.getElementById("main-tabpanel")).toHaveAttribute("aria-labelledby", "main-tab-manage");
  });

  it("moves focus between main tabs with arrow keys, Home and End, and selects with Enter", async () => {
    stubBackend();
    const user = userEvent.setup();

    render(<App />);

    const flights = screen.getByTestId("tab-flights");
    const manage = screen.getByTestId("tab-manage");
    const qa = screen.getByTestId("tab-qa-platform");

    act(() => flights.focus());
    await user.keyboard("{ArrowRight}");
    expect(manage).toHaveFocus();
    // Moving focus does not select (manual activation).
    expect(flights).toHaveAttribute("aria-selected", "true");

    await user.keyboard("{ArrowRight}");
    expect(qa).toHaveFocus();
    await user.keyboard("{ArrowRight}");
    expect(flights).toHaveFocus();
    await user.keyboard("{ArrowLeft}");
    expect(qa).toHaveFocus();
    await user.keyboard("{Home}");
    expect(flights).toHaveFocus();
    await user.keyboard("{End}");
    expect(qa).toHaveFocus();

    await user.keyboard("{Enter}");
    expect(qa).toHaveAttribute("aria-selected", "true");
    expect(qa.tabIndex).toBe(0);
  });

  it("moves focus between domain tabs with arrow keys and selects with Space", async () => {
    stubBackend();
    const user = userEvent.setup();

    render(<App />);

    const airline = screen.getByTestId("domain-select-airline");
    const healthcare = screen.getByTestId("domain-select-healthcare");
    const telecom = screen.getByTestId("domain-select-telecom");
    expect(airline.tabIndex).toBe(0);
    expect(healthcare.tabIndex).toBe(-1);

    act(() => airline.focus());
    await user.keyboard("{ArrowLeft}");
    expect(telecom).toHaveFocus();
    await user.keyboard("{ArrowRight}");
    expect(airline).toHaveFocus();
    await user.keyboard("{ArrowRight}");
    expect(healthcare).toHaveFocus();
    expect(airline).toHaveAttribute("aria-selected", "true");

    await user.keyboard(" ");

    expect(healthcare).toHaveAttribute("aria-selected", "true");
    expect(healthcare.tabIndex).toBe(0);
    expect(airline.tabIndex).toBe(-1);
    expect(document.getElementById("domain-tabpanel")).toHaveAttribute("aria-labelledby", "domain-tab-healthcare");
  });

  it("ignores other keys on a tab list", async () => {
    stubBackend();
    const user = userEvent.setup();

    render(<App />);

    const flights = screen.getByTestId("tab-flights");
    act(() => flights.focus());
    await user.keyboard("{ArrowDown}");
    expect(flights).toHaveFocus();
  });
});

describe("App plain-language help and formatting", () => {
  const FLIGHT: Flight = {
    flight_id: 7,
    flight_number: "QA701",
    airline: "QA Air",
    origin: "ATH",
    destination: "SKG",
    departure_time: new Date(2026, 11, 15, 7, 45).toISOString(),
    arrival_time: new Date(2026, 11, 15, 8, 40).toISOString(),
    duration_minutes: 55,
    available_seats: 120,
    base_price: 1234.5,
  };

  it("explains SUT and links to the source code", () => {
    stubBackend();

    render(<App />);

    expect(screen.getByTestId("domain-selector-help")).toHaveTextContent("System under test");
    expect(screen.getByTitle("System under test")).toHaveTextContent("SUT");
    const link = screen.getByTestId("footer-github-link");
    expect(link).toHaveAttribute("href", "https://github.com/madhurprayag1-cpu/qa-intelligence-hub");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
    const glossary = screen.getByTestId("footer-glossary");
    expect(glossary).toHaveTextContent("HERMETIC");
    expect(glossary).toHaveTextContent("pain.001.001.09");
  });

  it("formats fares by currency and times on one clock, and warns against real personal data", async () => {
    stubBackend([{ match: (url) => url.includes("/search/flights"), respond: () => jsonResponse([FLIGHT]) }]);
    const user = userEvent.setup();

    render(<App />);

    const card = await screen.findByTestId("flight-card-7");
    expect(card).toHaveTextContent("€1,234.50");
    expect(card).toHaveTextContent("Dep: 07:45");

    await user.click(within(card).getByTestId("select-flight-7"));

    const notice = screen.getByTestId("synthetic-data-notice");
    expect(notice).toHaveTextContent("Synthetic data only");
    expect(notice).toHaveTextContent("don't enter real personal details");
    expect(screen.getByTestId("passenger-name-input")).toHaveAccessibleDescription(/Synthetic data only/);
    expect(screen.getByTestId("passenger-email-input")).toHaveAttribute("aria-describedby", "synthetic-data-notice");
  });
});
