import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import type { Airport, Flight, HealthStatus } from "./types";
import { jsonResponse, requestUrl, stubFetch } from "./test/fetchMock";

const AIRPORTS: Airport[] = [
  { id: 1, code: "ATH", name: "Athens International", city: "Athens", country: "GR", timezone: "Europe/Athens", active: true },
  { id: 2, code: "SKG", name: "Thessaloniki Macedonia", city: "Thessaloniki", country: "GR", timezone: "Europe/Athens", active: true },
];

const HEALTHY: HealthStatus = { status: "healthy", service: "qa-intelligence-hub", version: "1.0.0" };

// Domain and tab live in the URL; every test starts on the default landing page.
beforeEach(() => {
  window.history.replaceState(null, "", "/");
});

type Route = { match: (url: string) => boolean; respond: () => Response | Promise<Response> };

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

  it("says the backend is unavailable when the health check fails", async () => {
    stubBackend([{ match: (url) => url.endsWith("/health"), respond: () => jsonResponse({}, 503) }]);

    render(<App />);

    // Airports load after the health request, so once they render the health result has settled.
    await within(await screen.findByTestId("origin-select")).findAllByRole("option");
    expect(screen.getByTestId("health-status-pill")).toHaveTextContent("Backend: UNAVAILABLE");
  });

  it("fills the route selectors with the airports from the API", async () => {
    stubBackend();

    render(<App />);

    const origin = await screen.findByTestId("origin-select");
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

    expect(await screen.findByTestId("readonly-demo-banner")).toHaveTextContent("You're viewing the live demo");
  });

  it("keeps steps that save data switched off until the health check answers (fail-safe)", async () => {
    window.history.replaceState(null, "", "/?domain=healthcare");
    let answerHealth: (response: Response) => void = () => {};
    const healthAnswer = new Promise<Response>((resolve) => {
      answerHealth = resolve;
    });
    stubBackend([{ match: (url) => url.endsWith("/health"), respond: () => healthAnswer }]);

    render(<App />);

    // Before /health answers: read-only, with a banner that says why.
    const pending = await screen.findByTestId("readonly-pending-banner");
    expect(pending).toHaveTextContent("Checking the backend");
    const save = await screen.findByTestId("submit-patient-btn");
    expect(save).toBeDisabled();
    expect(save).toHaveAttribute("title", "Disabled in the read-only public demo");
    expect(screen.queryByTestId("readonly-demo-banner")).not.toBeInTheDocument();

    act(() => answerHealth(jsonResponse({ ...HEALTHY, public_demo_read_only: false })));

    expect(await screen.findByText("Backend: HEALTHY")).toBeInTheDocument();
    await waitFor(() => expect(save).toBeEnabled());
    expect(screen.queryByTestId("readonly-pending-banner")).not.toBeInTheDocument();
    expect(screen.queryByTestId("readonly-demo-banner")).not.toBeInTheDocument();
  });

  it("keeps steps that save data switched off when the health check fails", async () => {
    window.history.replaceState(null, "", "/?domain=healthcare");
    stubBackend([{ match: (url) => url.endsWith("/health"), respond: () => jsonResponse({}, 503) }]);

    render(<App />);

    await waitFor(() =>
      expect(screen.getByTestId("readonly-pending-banner")).toHaveTextContent("The backend health check failed"),
    );
    const save = await screen.findByTestId("submit-patient-btn");
    expect(save).toBeDisabled();
    expect(screen.getByTestId("health-status-pill")).toHaveTextContent("Backend: UNAVAILABLE");
  });

  it("checks the backend again from the Retry button after a failed health check", async () => {
    let healthy = false;
    stubBackend([
      {
        match: (url) => url.endsWith("/health"),
        respond: () => (healthy ? jsonResponse(HEALTHY) : jsonResponse({}, 503)),
      },
    ]);
    const user = userEvent.setup();

    render(<App />);
    const retry = await screen.findByTestId("health-retry-btn");
    healthy = true;
    await user.click(retry);

    expect(await screen.findByText("Backend: HEALTHY")).toBeInTheDocument();
    expect(screen.queryByTestId("readonly-pending-banner")).not.toBeInTheDocument();
  });

  it("switches saving on again when the Retry of a view gets a good health answer", async () => {
    window.history.replaceState(null, "", "/?domain=healthcare");
    let healthy = false;
    stubBackend([
      {
        match: (url) => url.endsWith("/health"),
        respond: () => (healthy ? jsonResponse({ ...HEALTHY, public_demo_read_only: false }) : jsonResponse({}, 503)),
      },
    ]);
    const user = userEvent.setup();

    render(<App />);
    const save = await screen.findByTestId("submit-patient-btn");
    const viewRetry = await screen.findByTestId("healthcare-load-error-retry");
    expect(screen.getByTestId("readonly-pending-banner")).toHaveTextContent("The backend health check failed");
    expect(save).toBeDisabled();

    healthy = true;
    await user.click(viewRetry);

    await waitFor(() => expect(save).toBeEnabled());
    expect(screen.queryByTestId("readonly-pending-banner")).not.toBeInTheDocument();
    expect(screen.getByTestId("health-status-pill")).toHaveTextContent("Backend: HEALTHY");
  });

  it("shows the public demo banner when the Retry of a view finds the read-only demo", async () => {
    window.history.replaceState(null, "", "/?domain=healthcare");
    let healthy = false;
    stubBackend([
      {
        match: (url) => url.endsWith("/health"),
        respond: () => (healthy ? jsonResponse({ ...HEALTHY, public_demo_read_only: true }) : jsonResponse({}, 503)),
      },
    ]);
    const user = userEvent.setup();

    render(<App />);
    const viewRetry = await screen.findByTestId("healthcare-load-error-retry");
    healthy = true;
    await user.click(viewRetry);

    expect(await screen.findByTestId("readonly-demo-banner")).toBeInTheDocument();
    expect(screen.queryByTestId("readonly-pending-banner")).not.toBeInTheDocument();
    // Saving steps run as a browser-only demo there; the defect switches stay off.
    await waitFor(() => expect(screen.getByTestId("submit-patient-btn")).toBeEnabled());
    expect(screen.getByTestId("select-patient-defect")).toBeDisabled();
  });

  // The shell and the open view both ask /health at the start; either one can be the one that fails late.
  it.each([0, 1])("keeps a good health answer when the other check fails after it (good answer: call %i)", async (good) => {
    window.history.replaceState(null, "", "/?domain=healthcare");
    const answers: ((response: Response) => void)[] = [];
    stubBackend([
      {
        match: (url) => url.endsWith("/health"),
        respond: () => new Promise<Response>((resolve) => answers.push(resolve)),
      },
    ]);

    render(<App />);
    const save = await screen.findByTestId("submit-patient-btn");
    await waitFor(() => expect(answers).toHaveLength(2));
    act(() => answers[good]?.(jsonResponse({ ...HEALTHY, public_demo_read_only: false })));
    await waitFor(() => expect(save).toBeEnabled());
    const failed = jsonResponse({}, 503);
    act(() => answers[1 - good]?.(failed));
    // Let the failed check settle before looking again.
    await act(() => new Promise<void>((resolve) => setTimeout(resolve, 0)));

    expect(screen.getByTestId("health-status-pill")).toHaveTextContent("Backend: HEALTHY");
    expect(save).toBeEnabled();
  });

  it("the banner Retry also asks for the AI status again", async () => {
    let up = false;
    stubBackend([
      { match: (url) => url.endsWith("/health"), respond: () => (up ? jsonResponse(HEALTHY) : jsonResponse({}, 503)) },
      {
        match: (url) => url.endsWith("/ai/providers/status"),
        respond: () =>
          up ? jsonResponse({ active_provider: "mock", current_mode: "HERMETIC_MOCK" }) : jsonResponse({}, 503),
      },
    ]);
    const user = userEvent.setup();

    render(<App />);
    await waitFor(() => expect(screen.getByTestId("ai-provider-pill")).toHaveTextContent("AI: UNAVAILABLE"));
    // The backend answered 503, so the page must not say that it could not be reached.
    expect(await screen.findByTestId("readonly-pending-banner")).toHaveTextContent("The backend health check failed");
    up = true;
    await user.click(await screen.findByTestId("health-retry-btn"));

    await waitFor(() => expect(screen.getByTestId("ai-provider-pill")).toHaveTextContent("AI: MOCK (HERMETIC)"));
  });

  it("always renders the AI status, before and after its request settles", async () => {
    let answer: (response: Response) => void = () => {};
    const aiAnswer = new Promise<Response>((resolve) => {
      answer = resolve;
    });
    stubBackend([{ match: (url) => url.endsWith("/ai/providers/status"), respond: () => aiAnswer }]);

    render(<App />);

    expect(screen.getByTestId("ai-provider-pill")).toHaveTextContent("AI: checking...");
    act(() => answer(jsonResponse({}, 503)));
    await waitFor(() => expect(screen.getByTestId("ai-provider-pill")).toHaveTextContent("AI: UNAVAILABLE"));
  });

  it.each([
    ["airline", "Airline booking demo"],
    ["healthcare", "Healthcare records demo"],
    ["fintech", "Banking ledger demo"],
    ["ecommerce", "Online retail demo"],
    ["telecom", "Mobile telecom demo"],
  ])("describes the %s demo in plain words in the header and the tab title", (domain, demo) => {
    window.history.replaceState(null, "", `/?domain=${domain}`);
    stubBackend();

    render(<App />);

    const header = screen.getByRole("banner");
    expect(header).toHaveTextContent(`Quality engineering portfolio · ${demo}`);
    expect(header).not.toHaveTextContent(/AI-Powered|HIPAA|Safe Harbor/i);
    expect(document.title).toBe(`${demo} | QA Intelligence Hub`);
  });

  it("moves focus to the heading of the panel a tour step opens", async () => {
    stubBackend();
    const user = userEvent.setup();

    render(<App />);
    await user.click(screen.getByTestId("intro-tour-go-manage"));
    await waitFor(() => expect(screen.getByRole("heading", { name: "Booking & Payment Tracker" })).toHaveFocus());

    await user.click(screen.getByTestId("intro-tour-go-qa-overview"));
    await waitFor(() =>
      expect(screen.getByRole("heading", { name: "Connected Quality Engineering Platform" })).toHaveFocus(),
    );
  });

  it("shows only the public demo banner once the health check confirms read-only", async () => {
    stubBackend([
      {
        match: (url) => url.endsWith("/health"),
        respond: () => jsonResponse({ ...HEALTHY, public_demo_read_only: true }),
      },
    ]);

    render(<App />);

    await screen.findByTestId("readonly-demo-banner");
    expect(screen.queryByTestId("readonly-pending-banner")).not.toBeInTheDocument();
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
    expect(screen.queryByTestId("tab-domain-workflow")).not.toBeInTheDocument();
    expect(screen.getByTestId("tab-qa-platform")).toBeInTheDocument();
    expect(await screen.findByTestId("healthcare-view")).toBeInTheDocument();
  });

  it("rejects a booking lookup that is neither a reference nor an ID", async () => {
    const fetchMock = stubBackend();
    const user = userEvent.setup();

    render(<App />);
    await user.click(screen.getByTestId("tab-manage"));
    await user.type(await screen.findByTestId("lookup-input"), "not-a-booking");
    await user.click(screen.getByTestId("lookup-btn"));

    expect(await screen.findByTestId("error-banner")).toHaveTextContent(
      "Enter a valid booking reference (QAH-XXXX) or numeric ID",
    );
    expect(fetchMock.mock.calls.some(([url]) => requestUrl(url).includes("/bookings/"))).toBe(false);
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
    await user.type(await screen.findByTestId("lookup-input"), "QAH-ZZZZ");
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

    await waitFor(() => expect(screen.getByTestId("stat-total-capabilities")).toHaveTextContent("unavailable"));
    await waitFor(() => expect(screen.getByTestId("stat-engineered-defects")).toHaveTextContent("unavailable"));
    expect(screen.getByTestId("stat-engineered-defects")).toHaveTextContent("unavailable");
    expect(screen.queryByTestId("stat-ai-provider")).not.toBeInTheDocument();
    expect(screen.getByTestId("qa-subtab-tests")).toHaveTextContent("Test Explorer & History");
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

  it("shows the welcome panel on the home page", () => {
    stubBackend();

    render(<App />);

    expect(screen.getByTestId("intro-panel")).toBeInTheDocument();
  });

  it("keeps the header free of the tour button and the service status, which are in the footer", async () => {
    stubBackend();

    render(<App />);
    const footer = screen.getByRole("contentinfo");
    expect(await within(footer).findByText("Backend: HEALTHY")).toBeInTheDocument();
    expect(within(footer).getByTestId("ai-provider-pill")).toHaveTextContent(/^AI: /);
    expect(within(footer).getByRole("button", { name: "About" })).toBeInTheDocument();

    const header = screen.getByRole("banner");
    expect(within(header).getAllByRole("button")).toEqual([screen.getByTestId("theme-toggle-btn")]);
    expect(header).not.toHaveTextContent(/Backend|AI:|About/);
  });

  it("reopens the welcome panel from the About page after it was dismissed", async () => {
    stubBackend();
    const user = userEvent.setup();

    render(<App />);

    await user.click(screen.getByTestId("intro-panel-dismiss"));
    expect(screen.queryByTestId("intro-panel")).not.toBeInTheDocument();
    expect(screen.getByRole("main")).toHaveFocus();

    await user.click(screen.getByRole("button", { name: "About" }));
    expect(screen.getByTestId("about-page")).toBeInTheDocument();
    await user.click(screen.getByTestId("about-tour"));
    expect(screen.queryByTestId("about-page")).not.toBeInTheDocument();
    expect(screen.getByTestId("intro-panel")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Welcome" })).toHaveFocus();
  });

  it("opens the About page from the footer, links to the full flow and closes on a tab change", async () => {
    stubBackend();
    window.history.replaceState(null, "", "/");
    const user = userEvent.setup();

    render(<App />);
    await user.click(within(screen.getByRole("contentinfo")).getByRole("button", { name: "About" }));

    const about = screen.getByTestId("about-page");
    expect(window.location.search).toBe("?page=about");
    expect(about).toHaveTextContent("demo with sample data");
    expect(about).toHaveTextContent("Demo bookings stay in your own browser");
    expect(within(about).getByTestId("about-go-flow")).toHaveTextContent("See the full flow");
    expect(about).not.toHaveTextContent(/HERMETIC|household/i);

    await user.click(screen.getByTestId("tab-manage"));
    expect(screen.queryByTestId("about-page")).not.toBeInTheDocument();
    expect(window.location.search).not.toContain("page=about");
  });

  it("keeps the tab bar usable on the About page and returns to About with Back", async () => {
    stubBackend();
    window.history.replaceState(null, "", "/");
    const user = userEvent.setup();

    render(<App />);
    await user.click(screen.getByRole("button", { name: "About" }));
    // The header navigation is not inside anything the About page hides.
    expect(screen.getByTestId("tab-manage").closest("[hidden]")?.id ?? null).not.toBe("main-tabpanel");
    expect(screen.getByTestId("about-page")).toBeVisible();

    await user.click(screen.getByTestId("tab-manage"));
    expect(screen.queryByTestId("about-page")).not.toBeInTheDocument();

    // The entry that was in front of the tab change has no About; the one before it is About.
    for (let step = 0; step < 2; step += 1) {
      act(() => {
        window.history.back();
      });
      await waitFor(() => expect(window.location.search).toBe(step === 0 ? "" : "?page=about"));
    }
    await waitFor(() => expect(screen.getByTestId("about-page")).toBeInTheDocument());
  });

  it("does not show the backend and AI status to visitors", () => {
    stubBackend();

    render(<App />);

    expect(screen.getByTestId("health-status-pill").closest("p")).toHaveClass("visually-hidden");
    expect(screen.getByTestId("ai-provider-pill").closest("p")).toHaveAttribute("aria-hidden", "true");
  });

  it("navigates to each area from the welcome tour", async () => {
    stubBackend();
    const user = userEvent.setup();

    render(<App />);
    expect(screen.getByTestId("intro-tour-go-flights")).toHaveAttribute("aria-current", "step");

    await user.click(screen.getByTestId("intro-tour-go-manage"));
    expect(screen.getByTestId("tab-manage")).toHaveAttribute("aria-current", "true");
    expect(window.location.search).toBe("?tab=manage");

    await user.click(screen.getByTestId("intro-tour-go-domains"));
    expect(screen.getByTestId("domain-select-healthcare")).toHaveAttribute("aria-selected", "true");
    expect(window.location.search).toBe("?domain=healthcare");

    await user.click(screen.getByTestId("intro-tour-go-qa-tests"));
    expect(screen.getByTestId("tab-qa-platform")).toHaveAttribute("aria-current", "page");
    expect(await screen.findByTestId("qa-subtab-tests")).toHaveClass("active");
    await waitFor(() => expect(new URLSearchParams(window.location.search).get("subtab")).toBe("tests"));
    expect(screen.getByTestId("intro-tour-go-qa-tests")).toHaveAttribute("aria-current", "step");

    await user.click(screen.getByTestId("intro-tour-go-qa-overview"));
    expect(screen.getByTestId("qa-subtab-overview")).toHaveClass("active");

    await user.click(screen.getByTestId("intro-tour-go-flights"));
    expect(screen.getByTestId("domain-select-airline")).toHaveAttribute("aria-selected", "true");
    expect(screen.getByTestId("tab-flights")).toHaveAttribute("aria-current", "true");
    expect(window.location.search).toBe("");
  });
});

/** The requests only the QA Architecture & Quality Gates section needs. */
const QA_DATA_PATHS = [
  "/defects",
  "/ai/providers",
  "/quality-gate/runs",
  "/qa/layers",
  "/qa/catalog/summary",
  "/qa/evidence/latest",
];

function qaDataRequests(fetchMock: ReturnType<typeof stubBackend>): string[] {
  return fetchMock.mock.calls
    .map(([url]) => new URL(requestUrl(url), "http://localhost").pathname)
    .filter((path) => QA_DATA_PATHS.some((qaPath) => path.endsWith(qaPath)));
}

describe("App keeps the domain and tab in the URL", () => {
  it("keeps the landing page at / with the airline booking tab", async () => {
    stubBackend();

    render(<App />);

    expect(await screen.findByTestId("search-flights-btn")).toBeInTheDocument();
    expect(screen.getByTestId("tab-flights")).toHaveAttribute("aria-current", "true");
    expect(window.location.search).toBe("");
  });

  it("writes the domain and tab to the URL when they change", async () => {
    stubBackend();
    const user = userEvent.setup();

    render(<App />);
    await user.click(screen.getByTestId("tab-manage"));
    expect(window.location.search).toBe("?tab=manage");

    await user.click(screen.getByTestId("domain-select-fintech"));
    expect(new URLSearchParams(window.location.search).get("domain")).toBe("fintech");

    await user.click(screen.getByTestId("tab-qa-platform"));
    const params = new URLSearchParams(window.location.search);
    expect([params.get("domain"), params.get("tab")]).toEqual(["fintech", "qa-platform"]);

    await user.click(screen.getByTestId("domain-select-airline"));
    expect(window.location.search).toBe("");
  });

  it("opens the domain and tab named in the URL, so a refresh keeps the place", async () => {
    window.history.replaceState(null, "", "/?domain=healthcare&tab=qa-platform");
    stubBackend();

    render(<App />);

    expect(screen.getByTestId("domain-select-healthcare")).toHaveAttribute("aria-selected", "true");
    expect(screen.getByTestId("tab-qa-platform")).toHaveAttribute("aria-current", "page");
    expect(await screen.findByTestId("qa-subtab-overview")).toBeInTheDocument();
  });

  it("goes back to the previous tab with the browser Back button", async () => {
    stubBackend();
    const user = userEvent.setup();

    render(<App />);
    await user.click(screen.getByTestId("tab-manage"));
    expect(await screen.findByTestId("lookup-input")).toBeInTheDocument();

    act(() => {
      window.history.back();
    });

    await waitFor(() => expect(screen.getByTestId("tab-flights")).toHaveAttribute("aria-current", "true"));
    expect(await screen.findByTestId("search-flights-btn")).toBeInTheDocument();
    expect(window.location.search).toBe("");
  });
});

describe("App loads QA data only when its tab opens", () => {
  it("sends no QA requests on the first load of the airline tab", async () => {
    const fetchMock = stubBackend();

    render(<App />);

    await within(await screen.findByTestId("origin-select")).findAllByRole("option");
    await waitFor(() => expect(screen.getByText("Backend: HEALTHY")).toBeInTheDocument());
    expect(qaDataRequests(fetchMock)).toEqual([]);
  });

  it("loads QA data once when the QA tab opens and keeps it when switching back", async () => {
    const fetchMock = stubBackend();
    const user = userEvent.setup();

    render(<App />);
    await screen.findByTestId("origin-select");
    expect(qaDataRequests(fetchMock)).toEqual([]);

    await user.click(screen.getByTestId("tab-qa-platform"));
    await waitFor(() => expect(qaDataRequests(fetchMock)).toHaveLength(QA_DATA_PATHS.length));
    await waitFor(() => expect(screen.getByTestId("stat-total-capabilities")).toHaveTextContent("unavailable"));

    await user.click(screen.getByTestId("tab-flights"));
    await user.click(screen.getByTestId("tab-qa-platform"));
    await screen.findByTestId("stat-total-capabilities");
    expect(qaDataRequests(fetchMock)).toHaveLength(QA_DATA_PATHS.length);
  });
});

describe("App sections keep their own messages", () => {
  it("does not show the tracker's error on the booking tab, and keeps it for the tracker", async () => {
    // The first flight search works, so any error on the booking tab would be the tracker's.
    stubBackend([{ match: (url) => url.includes("/search/flights"), respond: () => jsonResponse([]) }]);
    const user = userEvent.setup();

    render(<App />);
    await user.click(screen.getByTestId("tab-manage"));
    await user.type(await screen.findByTestId("lookup-input"), "not-a-booking");
    await user.click(screen.getByTestId("lookup-btn"));
    expect(await screen.findByTestId("error-banner")).toHaveTextContent("Enter a valid booking reference");

    await user.click(screen.getByTestId("tab-flights"));
    expect(await screen.findByTestId("search-flights-btn")).toBeInTheDocument();
    expect(screen.queryByTestId("error-banner")).not.toBeInTheDocument();

    await user.click(screen.getByTestId("tab-manage"));
    expect(await screen.findByTestId("error-banner")).toHaveTextContent("Enter a valid booking reference");
    expect(screen.getByTestId("lookup-input")).toHaveValue("not-a-booking");
  });
});

describe("App hands a paid booking to the tracker", () => {
  const FLIGHT: Flight = {
    flight_id: 9,
    flight_number: "QA909",
    airline: "QA Air",
    origin: "ATH",
    destination: "SKG",
    departure_time: new Date(2026, 11, 15, 9, 0).toISOString(),
    arrival_time: new Date(2026, 11, 15, 10, 0).toISOString(),
    duration_minutes: 60,
    available_seats: 120,
    base_price: 100,
  };
  const BOOKING = {
    id: 41,
    reference: "QAH-4141",
    flight_id: 9,
    passenger_name: "Senior SDET",
    passenger_email: "sdet@qahub.io",
    seats: 1,
    total_amount: 100,
    status: "PENDING_PAYMENT",
  };
  const PAYMENT = {
    id: 5,
    booking_id: 41,
    amount: 100,
    currency: "EUR",
    method: "CREDIT_CARD",
    status: "PAID",
    three_ds_required: false,
    three_ds_status: "NOT_REQUIRED",
    authorization_status: "AUTHORIZED",
    transaction_reference: "TXN-1",
    provider_reference: "PRV-1",
    failure_code: null,
    failure_reason: null,
    retry_count: 0,
  };

  it("opens the tracker with the booking reference filled in from the receipt", async () => {
    stubBackend([
      { match: (url) => url.includes("/search/flights"), respond: () => jsonResponse([FLIGHT]) },
      { match: (url) => url.endsWith("/payments"), respond: () => jsonResponse(PAYMENT) },
      { match: (url) => url.endsWith("/bookings/41"), respond: () => jsonResponse({ ...BOOKING, status: "PAID" }) },
      { match: (url) => url.endsWith("/bookings"), respond: () => jsonResponse(BOOKING) },
    ]);
    const user = userEvent.setup();

    render(<App />);
    // Saving stays off until /health answers (fail-safe read-only default).
    await screen.findByText("Backend: HEALTHY");
    await user.click(await screen.findByTestId("select-flight-9"));
    await user.click(screen.getByTestId("create-booking-btn"));
    expect(await screen.findByTestId("success-banner")).toHaveTextContent("Booking QAH-4141 confirmed!");

    // Payment methods are a radio group that also works from the keyboard.
    const methods = screen.getByRole("radiogroup", { name: "Select Payment Method" });
    const creditCard = screen.getByTestId("method-cc");
    expect(methods).toContainElement(creditCard);
    expect(creditCard).toHaveAttribute("aria-checked", "false");
    creditCard.focus();
    await user.keyboard("{Enter}");
    expect(creditCard).toHaveAttribute("aria-checked", "true");
    expect(screen.getByTestId("method-3ds")).toHaveAttribute("aria-checked", "false");
    await user.type(screen.getByTestId("payment-cardholder"), "Demo Card");
    await user.type(screen.getByTestId("payment-card-number"), "4111111111111111");
    await user.type(screen.getByTestId("payment-card-expiry"), "12/30");
    await user.type(screen.getByTestId("payment-card-cvc"), "123");
    await user.click(screen.getByTestId("pay-btn"));
    expect(await screen.findByTestId("receipt-booking-status")).toHaveTextContent("PAID");

    await user.click(screen.getByRole("button", { name: /View in Tracker/ }));

    expect(screen.getByTestId("tab-manage")).toHaveAttribute("aria-current", "true");
    expect(window.location.search).toBe("?tab=manage");
    expect(await screen.findByTestId("lookup-input")).toHaveValue("QAH-4141");
    // The booking flow's success message stays with the booking flow.
    expect(screen.queryByTestId("success-banner")).not.toBeInTheDocument();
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

  it("catches a system change between initial read and listener registration", () => {
    const query = {
      matches: true,
      media: "(prefers-color-scheme: light)",
      addEventListener: vi.fn(() => { query.matches = false; }),
      removeEventListener: vi.fn(),
    };
    // The browser changes preference after render's initial snapshot, just as
    // React installs the change listener. No event is delivered to that listener.
    vi.stubGlobal("matchMedia", vi.fn(() => query));
    stubBackend();

    render(<App />);

    expect(document.documentElement).toHaveAttribute("data-theme", "dark");
    expect(screen.getByTestId("theme-toggle-btn")).toHaveAccessibleName("Switch to light mode");
    expect(window.localStorage.getItem("qa_hub_theme")).toBeNull();
  });

  it("keeps the saved toggle choice over the OS setting", () => {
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

    expect(screen.getByRole("tab", { name: "Airline (NDC-inspired)" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("button", { name: "Flight Booking & 3DS", hidden: true })).toHaveAttribute("aria-current", "true");
  });

  // The demos borrow terms from NDC and FHIR and do not implement the standards.
  it("names the domain tabs, and says inspired where a demo only borrows from a standard", () => {
    stubBackend();

    render(<App />);

    const domainTabs = within(screen.getByRole("tablist", { name: "Domain Selection" })).getAllByRole("tab");
    expect(domainTabs.map((tab) => tab.textContent?.replace(/^\S+ /, ""))).toEqual([
      "Airline (NDC-inspired)",
      "Healthcare (FHIR-inspired)",
      "FinTech (Ledger)",
      "E-Commerce (Retail)",
      "Telecom (5G/BSS)",
    ]);
  });

  it("offers the airline views in a dropdown that names the open view", async () => {
    stubBackend();
    const user = userEvent.setup();

    render(<App />);

    const trigger = screen.getByTestId("airline-view-menu");
    expect(trigger).toHaveAttribute("aria-expanded", "false");
    expect(trigger).toHaveTextContent("Flight Booking & 3DS");
    expect(screen.getByTestId("tab-manage")).not.toBeVisible();
    expect(document.getElementById("main-tabpanel")).toHaveAttribute("aria-labelledby", "airline-view-menu");

    await user.click(trigger);
    expect(trigger).toHaveAttribute("aria-expanded", "true");
    await user.click(screen.getByTestId("tab-manage"));

    expect(trigger).toHaveAttribute("aria-expanded", "false");
    expect(trigger).toHaveTextContent("Track Booking");
    expect(screen.getByTestId("tab-manage")).toHaveAttribute("aria-current", "true");
  });

  it("drives a dropdown with the keyboard: arrows open and move, Escape closes, Enter selects", async () => {
    stubBackend();
    const user = userEvent.setup();

    render(<App />);

    const trigger = screen.getByTestId("airline-view-menu");
    const flights = screen.getByTestId("tab-flights");
    const manage = screen.getByTestId("tab-manage");

    act(() => trigger.focus());
    await user.keyboard("{ArrowDown}");
    await waitFor(() => expect(flights).toHaveFocus());
    await user.keyboard("{ArrowDown}");
    expect(manage).toHaveFocus();
    await user.keyboard("{ArrowDown}");
    expect(flights).toHaveFocus();
    await user.keyboard("{End}");
    expect(manage).toHaveFocus();
    await user.keyboard("{Escape}");
    expect(trigger).toHaveFocus();
    expect(trigger).toHaveAttribute("aria-expanded", "false");

    await user.keyboard("{ArrowUp}");
    await waitFor(() => expect(manage).toHaveFocus());
    await user.keyboard("{Enter}");
    expect(manage).toHaveAttribute("aria-current", "true");
    expect(trigger).toHaveFocus();
  });

  it("groups the QA sections into four dropdowns and names the open page on its trigger", async () => {
    stubBackend();
    const user = userEvent.setup();

    render(<App />);

    await user.click(screen.getByTestId("tab-qa-platform"));
    const nav = await screen.findByRole("navigation", { name: "QA sections" });
    const triggers = within(nav).getAllByRole("button", { expanded: false });
    expect(triggers.map((button) => button.getAttribute("data-testid"))).toEqual([
      "qa-menu-start",
      "qa-menu-results",
      "qa-menu-quality",
      "qa-menu-ai",
    ]);
    expect(screen.getByTestId("qa-menu-start")).toHaveTextContent("Architecture Overview");
    expect(screen.getByTestId("qa-menu-results")).not.toHaveTextContent("Test Explorer");

    await user.click(screen.getByTestId("qa-menu-results"));
    await user.click(screen.getByTestId("qa-subtab-tests"));
    expect(screen.getByTestId("qa-menu-results")).toHaveTextContent("Test Explorer & History");
    expect(screen.getByTestId("qa-menu-start")).not.toHaveTextContent("Architecture Overview");
  });

  it("closes a dropdown when a click lands outside it", async () => {
    stubBackend();
    const user = userEvent.setup();

    render(<App />);

    const trigger = screen.getByTestId("airline-view-menu");
    await user.click(trigger);
    expect(trigger).toHaveAttribute("aria-expanded", "true");
    await user.click(document.body);
    expect(trigger).toHaveAttribute("aria-expanded", "false");
  });

  it("opens the shared QA entry from the domain bar and marks it as the current page", async () => {
    stubBackend();
    const user = userEvent.setup();

    render(<App />);

    const qa = screen.getByTestId("tab-qa-platform");
    expect(qa).not.toHaveAttribute("aria-current");
    await user.click(qa);
    expect(qa).toHaveAttribute("aria-current", "page");
    expect(document.getElementById("main-tabpanel")).toHaveAttribute("aria-labelledby", "main-tab-qa-platform");
    expect(screen.getByTestId("airline-view-menu")).not.toHaveTextContent("Flight Booking");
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

  it("has no SUT line or version badge and links to the source code", () => {
    stubBackend();

    render(<App />);

    expect(screen.queryByTestId("domain-selector-help")).not.toBeInTheDocument();
    expect(screen.queryByText("Platform v0.1")).not.toBeInTheDocument();
    const link = screen.getByTestId("footer-github-link");
    expect(link).toHaveAttribute("href", "https://github.com/madhurprayag1-cpu/qa-intelligence-hub");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
    const feedback = screen.getByTestId("footer-feedback-link");
    expect(feedback).toHaveTextContent("Send feedback");
    expect(feedback).toHaveAttribute("href", "https://github.com/madhurprayag1-cpu/qa-intelligence-hub/issues/new");
    expect(feedback).toHaveAttribute("target", "_blank");
    expect(feedback).toHaveAttribute("rel", "noopener noreferrer");
    const glossary = screen.getByTestId("footer-glossary");
    expect(glossary).not.toHaveTextContent("HERMETIC");
    expect(glossary).toHaveTextContent("pain.001.001.09");
  });

  it("explains FSM, which the shop and telecom demos show, in the glossary", () => {
    stubBackend();

    render(<App />);

    const term = within(screen.getByTestId("footer-glossary")).getByText("FSM");
    expect(term.tagName).toBe("DT");
    expect(term.nextElementSibling).toHaveTextContent(/^Finite state machine: /);
  });

  it("formats fares by currency and times on one clock, and shows the passenger form without a data warning box", async () => {
    stubBackend([{ match: (url) => url.includes("/search/flights"), respond: () => jsonResponse([FLIGHT]) }]);
    const user = userEvent.setup();

    render(<App />);

    const card = await screen.findByTestId("flight-card-7");
    expect(card).toHaveTextContent("€1,234.50");
    expect(card).toHaveTextContent("Dep: 07:45");

    await user.click(within(card).getByTestId("select-flight-7"));

    // The form has no warning box; the prefilled sample values stay.
    expect(screen.queryByTestId("synthetic-data-notice")).not.toBeInTheDocument();
    expect(screen.queryByText(/Synthetic data only/)).not.toBeInTheDocument();
    expect(screen.getByTestId("passenger-name-input")).not.toHaveAttribute("aria-describedby");
    expect(screen.getByTestId("passenger-email-input")).not.toHaveAttribute("aria-describedby");
    expect(screen.getByTestId("passenger-name-input")).toHaveValue("Senior SDET");
    expect(screen.getByTestId("passenger-email-input")).toHaveValue("sdet@qahub.io");
  });
});
