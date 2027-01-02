/// <reference types="node" />
import { readFileSync, readdirSync } from "node:fs";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { ReadOnlyDemoContext } from "../components/ReadOnlyDemoContext";
import { jsonResponse, requestUrl, stubFetch } from "../test/fetchMock";
import { QaPlatformView } from "./QaPlatformView";
import { GATE_POLICIES, gatePolicyLabel } from "./platform/qaPlatformFormat";
import { useQaPlatform } from "./useQaPlatform";

// Read from disk: Vitest turns CSS imports (even ?raw) into empty modules.
const fromHere = (rel: string) => decodeURIComponent(new URL(rel, import.meta.url).pathname);
const shellSource = readFileSync(fromHere("./QaPlatformView.tsx"), "utf8");
// The view's sub-tabs and cards live in ./platform/ (P3-1 split); they share QaPlatformView.css.
const partFiles = readdirSync(fromHere("./platform/")).filter((file) => file.endsWith(".tsx"));
const partSources = partFiles.map((file) => readFileSync(fromHere(`./platform/${file}`), "utf8"));
const viewSource = [shellSource, ...partSources].join("\n");
const viewCss = readFileSync(fromHere("./QaPlatformView.css"), "utf8");
const gateSource = readFileSync(fromHere("../../../qa-engine/quality_gate.py"), "utf8");

const READ_ONLY_TITLE = "Disabled in the read-only public demo";

function Harness({ readOnlyDemo }: { readOnlyDemo?: boolean }) {
  const qa = useQaPlatform();
  return <QaPlatformView qa={qa} aiProviderStatus={null} readOnlyDemo={readOnlyDemo} />;
}

/** Like the app shell: the QA state outlives the view while another main tab is open. */
function ShellWithOtherTab() {
  const qa = useQaPlatform();
  const [qaTabOpen, setQaTabOpen] = useState(true);
  const toggle = () => {
    // The shell's own navigation (navToSearch) drops the sub-tab on other tabs.
    window.history.pushState(null, "", qaTabOpen ? "/?tab=manage" : "/?tab=qa-platform");
    setQaTabOpen(!qaTabOpen);
  };
  return (
    <>
      <button type="button" onClick={toggle}>
        toggle main tab
      </button>
      {qaTabOpen && <QaPlatformView qa={qa} aiProviderStatus={null} />}
    </>
  );
}

type Route = { match: (url: string, method: string) => boolean; respond: () => Response };

const DEFAULT_ROUTES: Route[] = [
  { match: (url) => url.endsWith("/defects"), respond: () => jsonResponse([]) },
  { match: (url) => url.includes("/quality-gate/runs"), respond: () => jsonResponse([]) },
  { match: (url) => url.endsWith("/qa/layers"), respond: () => jsonResponse({ layers: [] }) },
  {
    match: (url) => url.endsWith("/qa/catalog/summary"),
    respond: () => jsonResponse({ total_capabilities: 7, by_domain: {}, by_layer: {}, by_priority: {}, active_domain: "airline" }),
  },
  {
    match: (url) => url.includes("/qa/catalog?"),
    respond: () => jsonResponse({ capabilities: [], total: 0, page: 1, total_pages: 1 }),
  },
  {
    match: (url, method) => method === "POST" && url.endsWith("/qa/regression/impact"),
    respond: () =>
      jsonResponse({ selected_test_files: [], selected_tags: [], reasoning: [], pytest_command: "pytest", playwright_command: "" }),
  },
];

/** Routes the QA section's requests; anything not routed answers 503. */
function stubQaBackend(extra: Route[] = []) {
  return stubFetch((url, init) => {
    const method = init?.method ?? "GET";
    const route = [...extra, ...DEFAULT_ROUTES].find((r) => r.match(url, method));
    return route ? route.respond() : jsonResponse({ detail: "unavailable" }, 503);
  });
}

function requested(fetchMock: ReturnType<typeof stubFetch>, part: string): number {
  return fetchMock.mock.calls.filter(([input]) => requestUrl(input).includes(part)).length;
}

beforeEach(() => {
  window.history.replaceState(null, "", "/?tab=qa-platform");
});

afterEach(() => {
  window.history.replaceState(null, "", "/");
});

describe("QaPlatformView styles", () => {
  it("has no inline style objects and no hard-coded colours", () => {
    expect(viewSource).not.toMatch(/style=\{/);
    for (const source of [viewSource, viewCss]) {
      expect(source).not.toMatch(/#[0-9a-fA-F]{3,8}\b/);
      expect(source).not.toMatch(/rgba?\(/);
      expect(source).not.toMatch(/hsla?\(/);
    }
  });

  it("scopes every rule to the view and defines every class the view uses", () => {
    const selectors = viewCss.replace(/\/\*[\s\S]*?\*\//g, "").match(/^[^{}@\n][^{}\n]*(?=\s*[{,]\s*$)/gm) ?? [];
    expect(selectors.length).toBeGreaterThan(100);
    for (const selector of selectors) expect(selector.trim()).toMatch(/^\.qa-platform-view \.qpv-[\w-]+$/);

    const defined = new Set(Array.from(viewCss.matchAll(/\.(qpv-[\w-]+)/g), (m) => m[1]));
    const used = new Set(Array.from(viewSource.matchAll(/\b(qpv-[\w-]+)/g), (m) => m[1]));
    expect([...used].filter((cls) => !defined.has(cls))).toEqual([]);
    expect(shellSource).toContain('className="fade-in qa-platform-view"');
  });

  it("is split into small files: a thin shell plus one file per sub-tab or card", () => {
    const lineCount = (source: string) => source.split("\n").length;
    expect(partFiles.length).toBeGreaterThanOrEqual(15);
    expect(lineCount(shellSource)).toBeLessThan(200);
    for (const [index, source] of partSources.entries()) {
      expect(lineCount(source), partFiles[index]).toBeLessThan(250);
    }
    // Every sub-tab of the shell renders from its own component.
    for (const tab of ["QaOverviewTab", "QaDefectsTab", "QaAiTab", "QaGateTab", "QaRunnerTab", "QaSelfHealTab", "QaCatalogTab"]) {
      expect(partFiles).toContain(`${tab}.tsx`);
      expect(shellSource).toContain(`<${tab}`);
    }
  });
});

describe("QaPlatformView in the read-only public demo", () => {
  // The five staff actions that write data; the backend refuses them in the public demo.
  const WRITE_ACTIONS: Array<{ subTab: string; button: string }> = [
    { subTab: "catalog", button: "trigger-orchestrator-btn" },
    { subTab: "runner", button: "run-test-suite-btn" },
    { subTab: "self-heal", button: "run-stress-btn" },
    { subTab: "gate", button: "evaluate-gate-btn" },
    { subTab: "ai", button: "run-security-audit-btn" },
  ];

  it.each(WRITE_ACTIONS)("disables $button from the read-only context", async ({ subTab, button }) => {
    stubQaBackend();
    const user = userEvent.setup();
    render(
      <ReadOnlyDemoContext.Provider value>
        <Harness />
      </ReadOnlyDemoContext.Provider>,
    );

    await user.click(screen.getByTestId(`qa-subtab-${subTab}`));
    const action = await screen.findByTestId(button);
    expect(action).toBeDisabled();
    expect(action).toHaveAttribute("title", READ_ONLY_TITLE);
    expect(screen.getByTestId("qa-readonly-demo-banner")).toHaveTextContent("You're viewing the live demo");
  });

  it("keeps the computation-only assistants usable", async () => {
    stubQaBackend();
    const user = userEvent.setup();
    render(<Harness readOnlyDemo />);

    await user.click(screen.getByTestId("qa-subtab-ai"));
    expect(await screen.findByTestId("rag-query-btn")).toBeEnabled();
    expect(screen.getByTestId("run-rca-btn")).toBeEnabled();
    await user.click(screen.getByTestId("qa-subtab-self-heal"));
    expect(await screen.findByTestId("heal-selector-btn")).toBeEnabled();
  });

  it.each(WRITE_ACTIONS)("leaves $button enabled outside the demo", async ({ subTab, button }) => {
    stubQaBackend();
    const user = userEvent.setup();
    render(<Harness />);

    await user.click(screen.getByTestId(`qa-subtab-${subTab}`));
    const action = await screen.findByTestId(button);
    await waitFor(() => expect(action).toBeEnabled());
    expect(action).not.toHaveAttribute("title");
    expect(screen.queryByTestId("qa-readonly-demo-banner")).not.toBeInTheDocument();
  });
});

describe("QaPlatformView sub-tab in the URL", () => {
  it("opens the sub-tab named in the URL, so a refresh keeps it", async () => {
    window.history.replaceState(null, "", "/?tab=qa-platform&subtab=gate");
    stubQaBackend();
    render(<Harness />);

    expect(await screen.findByTestId("evaluate-gate-btn")).toBeInTheDocument();
    expect(screen.getByTestId("qa-subtab-gate")).toHaveClass("active");
  });

  it("writes each sub-tab into the URL and goes back with the browser Back button", async () => {
    stubQaBackend();
    const user = userEvent.setup();
    render(<Harness />);

    await user.click(screen.getByTestId("qa-subtab-defects"));
    expect(window.location.search).toBe("?tab=qa-platform&subtab=defects");
    await user.click(screen.getByTestId("qa-subtab-gate"));
    expect(window.location.search).toBe("?tab=qa-platform&subtab=gate");
    await user.click(screen.getByTestId("qa-subtab-overview"));
    expect(window.location.search).toBe("?tab=qa-platform");

    // Back: the browser restores the previous URL and fires popstate.
    act(() => {
      window.history.replaceState(null, "", "/?tab=qa-platform&subtab=gate");
      window.dispatchEvent(new PopStateEvent("popstate"));
    });
    expect(await screen.findByTestId("evaluate-gate-btn")).toBeInTheDocument();
    expect(screen.getByTestId("qa-subtab-gate")).toHaveClass("active");
  });

  it("puts the last sub-tab back into the URL when the QA tab opens again", async () => {
    stubQaBackend();
    const user = userEvent.setup();
    render(<ShellWithOtherTab />);

    await user.click(screen.getByTestId("qa-subtab-gate"));
    await user.click(screen.getByRole("button", { name: "toggle main tab" }));
    expect(window.location.search).toBe("?tab=manage");

    await user.click(screen.getByRole("button", { name: "toggle main tab" }));
    expect(await screen.findByTestId("evaluate-gate-btn")).toBeInTheDocument();
    expect(window.location.search).toBe("?tab=qa-platform&subtab=gate");
  });

  it("loads the catalog and the impact plan when their sub-tab is opened from the URL", async () => {
    window.history.replaceState(null, "", "/?tab=qa-platform&subtab=catalog");
    const fetchMock = stubQaBackend();
    const { unmount } = render(<Harness />);
    await waitFor(() => expect(requested(fetchMock, "/qa/catalog?")).toBe(1));
    unmount();

    window.history.replaceState(null, "", "/?tab=qa-platform&subtab=runner");
    const fetchMock2 = stubQaBackend();
    render(<Harness />);
    await waitFor(() => expect(requested(fetchMock2, "/qa/regression/impact")).toBe(1));
  });

  it("ignores an unknown sub-tab", async () => {
    window.history.replaceState(null, "", "/?tab=qa-platform&subtab=admin");
    stubQaBackend();
    render(<Harness />);

    expect(await screen.findByRole("heading", { name: "Connected Quality Engineering Platform" })).toBeInTheDocument();
    expect(window.location.search).toBe("?tab=qa-platform");
  });
});

describe("QaPlatformView load states", () => {
  it("shows a failed defect catalog load as an error with a retry, not an empty catalog", async () => {
    let defectsUp = false;
    stubQaBackend([
      {
        match: (url) => url.endsWith("/defects"),
        respond: () =>
          defectsUp
            ? jsonResponse([
                {
                  id: "SCHEMA_CONTRACT_VIOLATION",
                  name: "Schema drift",
                  category: "CONTRACT",
                  description: "d",
                  how_to_reproduce: "h",
                  expected_qa_detection: "e",
                  affected_endpoint: "/x",
                },
              ])
            : jsonResponse({ detail: "down" }, 503),
      },
    ]);
    const user = userEvent.setup();
    render(<Harness />);
    await user.click(screen.getByTestId("qa-subtab-defects"));

    expect(await screen.findByTestId("defects-error")).toHaveTextContent("Defect catalog unavailable");
    expect(screen.queryByTestId("defects-empty")).not.toBeInTheDocument();

    defectsUp = true;
    await user.click(screen.getByTestId("defects-error-retry"));
    expect(await screen.findByTestId("defect-card-SCHEMA_CONTRACT_VIOLATION")).toBeInTheDocument();
  });

  it("shows an HTTP error from the quality gate history as an error, not as an empty history", async () => {
    window.history.replaceState(null, "", "/?tab=qa-platform&subtab=gate");
    stubQaBackend([
      {
        match: (url) => url.includes("/quality-gate/runs"),
        respond: () => jsonResponse({ detail: "boom" }, 500),
      },
    ]);
    render(<Harness />);

    expect(await screen.findByTestId("gate-history-error")).toHaveTextContent("Simulation history unavailable");
    expect(screen.queryByTestId("gate-history-empty")).not.toBeInTheDocument();
  });

  it("shows a failed quality gate history load as an error, and an empty history as empty", async () => {
    // A network failure.
    stubQaBackend([
      {
        match: (url) => url.includes("/quality-gate/runs"),
        respond: () => {
          throw new TypeError("Failed to fetch");
        },
      },
    ]);
    const user = userEvent.setup();
    const { unmount } = render(<Harness />);
    await user.click(screen.getByTestId("qa-subtab-gate"));

    expect(await screen.findByTestId("gate-history-error")).toHaveTextContent("Simulation history unavailable");
    expect(screen.queryByTestId("gate-history-empty")).not.toBeInTheDocument();
    unmount();

    window.history.replaceState(null, "", "/?tab=qa-platform&subtab=gate");
    stubQaBackend();
    render(<Harness />);
    expect(await screen.findByTestId("gate-history-empty")).toHaveTextContent("No simulations recorded yet.");
  });
});

describe("QaPlatformView RAG citations", () => {
  it("shows each citation's source: text as-is, client metadata objects as JSON", async () => {
    const rag = {
      question: "q",
      answer: "Grounded answer",
      domain: "airline",
      citations: [
        { chunk_id: "c-1", source: "baggage_policy.md", score: 0.9, document_id: "doc-1" },
        { chunk_id: "c-2", source: { title: "Fees" }, score: 0.8, document_id: "doc-2" },
      ],
      evidence: [],
      context_text: "",
      similarity_scores: [0.9, 0.8],
      groundedness_score: 0.95,
      context_relevance_score: 1,
      citation_accuracy_score: 1,
      // Null when the question was not a refusal case.
      truthful_refusal_score: null,
      confidence: "HIGH",
      model: "mock",
      provider: "mock",
      latency_ms: 1,
      refusal: false,
      guardrails: { question_flags: [], blocked_chunk_ids: [] },
      evaluation: {},
    };
    stubQaBackend([
      { match: (url, method) => method === "POST" && url.endsWith("/ai/rag/query"), respond: () => jsonResponse(rag) },
    ]);
    const user = userEvent.setup();
    render(<Harness />);

    await user.click(screen.getByTestId("qa-subtab-ai"));
    await user.click(await screen.findByTestId("rag-query-btn"));

    expect(await screen.findByText("Grounded answer")).toBeInTheDocument();
    expect(screen.getByTestId("rag-answer-source")).toHaveTextContent("Offline mock answer");
    expect(screen.getByText(/baggage_policy\.md \(c-1\)/)).toBeInTheDocument();
    expect(screen.getByText(/\{"title":"Fees"\} \(c-2\)/)).toBeInTheDocument();
  });
});

const STORED_RUN = {
  run_id: "RUN-CI-42-ABCDEF0",
  total_tests: 20,
  passed_tests: 20,
  failed_tests: 0,
  skipped_tests: 0,
  pass_rate: 100,
  total_duration_sec: 12.5,
  timestamp: "2026-12-20T07:55:56Z",
  environment: "github_actions_ci",
  commit_sha: "abcdef0123456789abcdef0123456789abcdef01",
  records: [],
};

const evidenceRoute = (respond: () => Response): Route => ({
  match: (url) => url.includes("/qa/evidence/latest"),
  respond,
});

describe("QaPlatformView catalog accessibility", () => {
  it("keeps the Refresh Catalog button named while the catalog request is held", async () => {
    window.history.replaceState(null, "", "/?tab=qa-platform&subtab=catalog");
    let release!: (response: Response) => void;
    const pending = new Promise<Response>((resolve) => { release = resolve; });
    const api = stubFetch((url, init) => {
      if (url.includes("/qa/catalog?")) return pending;
      const route = DEFAULT_ROUTES.find((entry) => entry.match(url, init?.method ?? "GET"));
      return route ? route.respond() : jsonResponse({ detail: "unavailable" }, 503);
    });
    render(<Harness />);

    await waitFor(() => expect(requested(api, "/qa/catalog?")).toBeGreaterThan(0));
    const button = screen.getByRole("button", { name: "Refresh Catalog" });
    expect(button).toHaveAccessibleName("Refresh Catalog");
    expect(button).toHaveAttribute("aria-busy", "true");
    expect(button).toHaveTextContent("Refresh Catalog");
    expect(button).toBeDisabled();

    await act(async () => {
      release(jsonResponse({ capabilities: [], total: 0, page: 1, total_pages: 1 }));
      await pending;
    });
    await waitFor(() => expect(button).toHaveAttribute("aria-busy", "false"));
    expect(button).toHaveAccessibleName("Refresh Catalog");
    expect(button).toBeEnabled();
  });
});

describe("QaPlatformView shows API values, not typed ones", () => {
  it("shows a passed stored run with its run ID, short SHA and date", async () => {
    stubQaBackend([evidenceRoute(() => jsonResponse(STORED_RUN))]);
    render(<Harness />);

    await waitFor(() => expect(screen.getByTestId("stat-latest-run-result")).toHaveTextContent("PASSED"));
    const card = screen.getByTestId("stat-card-quality-gate");
    expect(card).toHaveTextContent("20 of 20 tests passed");
    expect(screen.getByTestId("stat-latest-run-stamp")).toHaveTextContent(/RUN-CI-42-ABCDEF0 · abcdef0 · 20 Dec 2026/);
    expect(screen.getByTestId("qa-subtab-tests")).toHaveTextContent("Test Explorer (20) · Evidence & History");
  });

  it("shows a failed stored run as failed", async () => {
    window.history.replaceState(null, "", "/?tab=qa-platform&subtab=catalog");
    stubQaBackend([evidenceRoute(() => jsonResponse({ ...STORED_RUN, passed_tests: 17, failed_tests: 3, pass_rate: 85 }))]);
    render(<Harness />);

    await waitFor(() => expect(screen.getByTestId("stat-latest-run-result")).toHaveTextContent("FAILED"));
    const card = screen.getByTestId("stat-card-quality-gate");
    expect(card).toHaveTextContent("17 of 20 tests passed, 3 failed");
    expect(within(card).queryByText("PASSED")).not.toBeInTheDocument();
    expect(screen.getByTestId("stat-latest-run-result")).toHaveClass("qpv-text-danger");
    expect(within(screen.getByTestId("catalog-evidence-panel")).getByText("17/20")).toHaveClass("qpv-text-danger");
  });

  it.each([
    ["an API error", () => jsonResponse({ detail: "boom" }, 500)],
    [
      "the placeholder for no stored run",
      () => jsonResponse({ run_id: "NONE", total_tests: 0, passed_tests: 0, failed_tests: 0, pass_rate: 100, records: [] }),
    ],
    ["missing counts", () => jsonResponse({ ...STORED_RUN, passed_tests: null, failed_tests: null })],
    ["counts that do not add up", () => jsonResponse({ ...STORED_RUN, passed_tests: 12 })],
    ["more passed tests than tests", () => jsonResponse({ ...STORED_RUN, passed_tests: 25 })],
  ])("shows the latest run as unavailable for %s", async (_case, respond) => {
    stubQaBackend([evidenceRoute(respond)]);
    render(<Harness />);

    await waitFor(() => expect(screen.getByTestId("stat-latest-run-result")).toHaveTextContent("unavailable"));
    expect(screen.getByTestId("stat-card-quality-gate")).not.toHaveTextContent("PASSED");
  });

  it("claims no result, count or compliance on any sub-tab when the API is down", async () => {
    stubFetch(() => jsonResponse({ detail: "down" }, 503));
    const user = userEvent.setup();
    const { container } = render(<Harness />);
    await waitFor(() => expect(screen.getByTestId("stat-latest-run-result")).toHaveTextContent("unavailable"));

    for (const subTab of ["overview", "defects", "ai", "gate", "runner", "self-heal", "catalog"]) {
      await user.click(screen.getByTestId(`qa-subtab-${subTab}`));
      await waitFor(() => expect(screen.getByTestId(`qa-subtab-${subTab}`)).toHaveAttribute("aria-current", "true"));
      const text = container.textContent;
      expect(text, subTab).not.toMatch(/PASSED|COMPLIAN|Safe Harbor|DAST|AI Agent|Specialist Agent|AGENTS\.md|Zero-Defect/i);
      expect(text, subTab).not.toMatch(/\d+ (Tests|verified|architecture layers|layers)\b/i);
    }
  });

  it("takes the catalog counts and the layer filter from the summary", async () => {
    window.history.replaceState(null, "", "/?tab=qa-platform&subtab=catalog");
    stubQaBackend([
      {
        match: (url) => url.endsWith("/qa/catalog/summary"),
        respond: () =>
          jsonResponse({ total_capabilities: 31, by_domain: {}, by_layer: { API: 30, CORE: 1 }, by_priority: {}, active_domain: "airline" }),
      },
    ]);
    render(<Harness />);

    await waitFor(() => expect(screen.getByTestId("catalog-summary-text")).toHaveTextContent("31 catalog entries in 2 layers"));
    const layerFilter = screen.getByLabelText("Test Layer:");
    expect(within(layerFilter).getAllByRole("option").map((o) => o.getAttribute("value"))).toEqual(["all", "API", "CORE"]);
    expect(screen.getByTestId("stat-card-automated-tests")).toHaveTextContent("Catalog entries in 2 layers");
  });

  it("shows a catalog outage as an error with a retry, and only VERIFIED rows in green", async () => {
    window.history.replaceState(null, "", "/?tab=qa-platform&subtab=catalog");
    let catalogUp = false;
    const row = { domain: "airline", layer: "API", feature: "f", priority: "HIGH", source_test: "t.py::t" };
    stubQaBackend([
      {
        match: (url) => url.includes("/qa/catalog?"),
        respond: () =>
          catalogUp
            ? jsonResponse({
                capabilities: [
                  { ...row, id: "CAP-1", current_status: "VERIFIED" },
                  { ...row, id: "CAP-2", current_status: "UNVERIFIED" },
                  { ...row, id: "CAP-3" },
                ],
                total: 3,
                page: 1,
                total_pages: 1,
              })
            : jsonResponse({ detail: "down" }, 503),
      },
    ]);
    const user = userEvent.setup();
    render(<Harness />);

    expect(await screen.findByTestId("catalog-error")).toHaveTextContent("Test catalog unavailable");
    expect(screen.queryByText(/No capabilities matched/)).not.toBeInTheDocument();

    catalogUp = true;
    await user.click(screen.getByTestId("catalog-error-retry"));
    expect(await screen.findByText("VERIFIED")).toHaveClass("badge-success");
    expect(screen.getByText("UNVERIFIED")).toHaveClass("badge-warning");
    const row3 = screen.getByText("CAP-3").closest("tr");
    expect(row3).toHaveTextContent("unavailable");
  });

  it("labels gate history rows as simulations and never shows an approved 0% pass rate", async () => {
    window.history.replaceState(null, "", "/?tab=qa-platform&subtab=gate");
    const run = {
      policy_name: "PRODUCTION_STRICT",
      status: "PASSED",
      passed: true,
      failure_rate: 0,
      total: 140,
      passed_tests: 140,
      failed_tests: 0,
      skipped: 0,
      violations: [],
      signals: {},
      evaluated_at: "2026-10-01T10:00:00Z",
    };
    stubQaBackend([
      {
        match: (url) => url.includes("/quality-gate/runs"),
        respond: () => jsonResponse([{ ...run, run_id: "QG-OLD", pass_rate: 0 }, { ...run, run_id: "QG-NEW", pass_rate: 1 }]),
      },
    ]);
    render(<Harness />);

    const oldRow = (await screen.findByText("QG-OLD")).closest("tr");
    expect(oldRow).toHaveTextContent("APPROVED (simulation)");
    expect(oldRow).toHaveTextContent("N/A");
    expect(oldRow).not.toHaveTextContent("0.0%");
    expect(screen.getByText("QG-NEW").closest("tr")).toHaveTextContent("100.0%");
  });

  it("says what the payload pattern checker checked, with no compliance claim", async () => {
    // The route needs a session; the token is synthetic.
    window.localStorage.setItem("qa_auth_token", "synthetic-token");
    window.history.replaceState(null, "", "/?tab=qa-platform&subtab=ai");
    let report: Record<string, unknown> = { status: "SECURE", findings: [], pci_dss_compliant: true, sanitization_status: "PASSED" };
    stubQaBackend([
      { match: (url, method) => method === "POST" && url.endsWith("/security/audit"), respond: () => jsonResponse({ report }) },
    ]);
    const user = userEvent.setup();
    render(<Harness />);

    await user.click(await screen.findByTestId("run-security-audit-btn"));
    const result = await screen.findByTestId("security-audit-result");
    expect(result).toHaveTextContent("No card data pattern matched");
    expect(result).toHaveTextContent("Pattern check: No pattern matched");
    expect(result).toHaveTextContent("This is not a security scan");
    expect(result).not.toHaveTextContent(/COMPLIAN|SECURE\b|Zero vulnerabilities|PASSED/);

    report = { status: "VULNERABLE", findings: [], pci_dss_compliant: false, sanitization_status: "FAILED" };
    await user.click(screen.getByTestId("run-security-audit-btn"));
    await waitFor(() => expect(screen.getByTestId("security-audit-result")).toHaveTextContent("Card data pattern matched"));
    expect(screen.getByTestId("security-audit-result")).toHaveTextContent("At least one pattern matched");
    expect(screen.getByTestId("security-audit-result")).not.toHaveTextContent("This is not a security scan");
    window.localStorage.removeItem("qa_auth_token");
  });
});

/** Answers of POST /qa/self-heal/selector to the card's first two presets, as the backend gives them. */
const NAMED_SELECTOR = "//form/div[3]/button[contains(., 'Search')]";
const POSITION_SELECTOR = "//div[2]/form/div[3]/button[1]";
const SUGGESTED = {
  status: "VERIFIED",
  verified: true,
  match_count: 1,
  original_selector: NAMED_SELECTOR,
  failure_message: "",
  healed_selector: "page.getByTestId('search-flights-btn')",
  selector_type: "TEST_ID",
  confidence_score: 0.98,
  resilience_rating: "HIGH",
  diagnosis: "The original selector used an absolute or hierarchical XPath. Any layout change or wrapper div breaks the test.",
  justification:
    "Test id attribute 'data-testid=\"search-flights-btn\"', not tied to CSS classes or position. [Verified: exactly 1 matching element found in DOM, and it carries the name in the broken selector or failure text]. Review before use.",
  code_replacement: "await page.getByTestId('search-flights-btn').click();",
  alternatives: ["page.getByRole('button', { name: 'Search Flights' })"],
  candidates: ["page.getByTestId('search-flights-btn')", "page.getByRole('button', { name: 'Search Flights' })"],
};
const NEEDS_REVIEW = {
  ...SUGGESTED,
  status: "NEEDS_REVIEW",
  verified: false,
  match_count: 0,
  original_selector: POSITION_SELECTOR,
  healed_selector: null,
  selector_type: "NONE",
  confidence_score: 0,
  resilience_rating: "UNKNOWN",
  justification:
    "Needs review: the broken selector and failure text give no element name, only position, tag or style. No locator suggested.",
  code_replacement: "",
  alternatives: [],
};

describe("QaPlatformView locator suggestion", () => {
  /** Opens the locator sub-tab; each request gets the answer that `answer` gives for its selector. */
  function openLocatorTab(answer: (selector: string) => Record<string, unknown>) {
    window.history.replaceState(null, "", "/?tab=qa-platform&subtab=self-heal");
    stubFetch((url, init) => {
      if (!url.endsWith("/qa/self-heal/selector")) return jsonResponse({ detail: "unavailable" }, 503);
      const { broken_selector } = JSON.parse(init?.body as string) as { broken_selector: string };
      return jsonResponse({ run_id: "RUN-1", status: "COMPLETED", recommendation: answer(broken_selector) });
    });
    render(<Harness />);
    return userEvent.setup();
  }

  it("starts with a selector that names its button and shows the suggestion for review", async () => {
    const user = openLocatorTab((selector) => (selector === NAMED_SELECTOR ? SUGGESTED : NEEDS_REVIEW));
    await user.click(screen.getByTestId("heal-selector-btn"));

    const result = await screen.findByTestId("heal-result-box");
    expect(result).toHaveTextContent("Suggested locator: page.getByTestId('search-flights-btn')");
    expect(result).toHaveTextContent("Rule score: 98%");
    expect(screen.getByTestId("heal-code")).toHaveTextContent("await page.getByTestId('search-flights-btn').click();");
    expect(result).toHaveClass("qpv-border-success");
    expect(screen.queryByTestId("heal-needs-review")).not.toBeInTheDocument();
    expect(screen.getByTestId("success-banner")).toHaveTextContent("Locator suggested (rule score 98%). Review before use.");
  });

  it("says Needs review for a position-only selector, with the reason and nothing to copy", async () => {
    const user = openLocatorTab((selector) => (selector === POSITION_SELECTOR ? NEEDS_REVIEW : SUGGESTED));
    // An earlier suggestion and its success message must not stay on screen.
    await user.click(screen.getByTestId("heal-selector-btn"));
    await screen.findByTestId("success-banner");
    await user.click(screen.getByRole("button", { name: "Preset: Position-only XPath" }));
    expect(screen.getByTestId("heal-broken-input")).toHaveValue(POSITION_SELECTOR);
    await user.click(screen.getByTestId("heal-selector-btn"));

    expect(await screen.findByTestId("heal-needs-review")).toHaveTextContent("Needs review. No locator suggested.");
    const result = screen.getByTestId("heal-result-box");
    expect(result).toHaveTextContent("the broken selector and failure text give no element name");
    expect(result).toHaveClass("qpv-border-warning");
    expect(result).not.toHaveTextContent(/verified|Suggested locator|Suggested Playwright Code|Rule score|Rule rating|null/i);
    expect(screen.queryByTestId("heal-code")).not.toBeInTheDocument();
    expect(within(result).queryByRole("button")).not.toBeInTheDocument();
    expect(screen.queryByTestId("success-banner")).not.toBeInTheDocument();

    // The other XPath preset brings the suggestion back.
    await user.click(screen.getByRole("button", { name: "Preset: XPath with Button Text" }));
    await user.click(screen.getByTestId("heal-selector-btn"));
    await waitFor(() => expect(screen.getByTestId("heal-result-box")).toHaveTextContent("Suggested locator:"));
  });

  it.each([
    ["AMBIGUOUS_MATCH", { healed_selector: null, alternatives: ["page.getByTestId('save-btn')"] }],
    ["HEALING_FAILED", { healed_selector: null, alternatives: [] }],
    // A locator without a VERIFIED status is not a suggestion.
    ["NEEDS_REVIEW", { healed_selector: "page.getByTestId('other-btn')", alternatives: [] }],
  ])("suggests nothing for %s", async (status, fields) => {
    const user = openLocatorTab(() => ({ ...NEEDS_REVIEW, status, ...fields }));
    await user.click(screen.getByTestId("heal-selector-btn"));

    expect(await screen.findByTestId("heal-needs-review")).toHaveTextContent("No locator suggested");
    const result = screen.getByTestId("heal-result-box");
    expect(result).not.toHaveTextContent(/Suggested locator|other-btn|Other Candidates/);
    if (fields.alternatives.length > 0) expect(result).toHaveTextContent("Found in the HTML, Not Suggested");
  });
});

const VERDICT_GREEN = "qpv-text-success";

describe("QaPlatformView run results that prove less than a full pass", () => {
  it.each([
    ["No tests passed", { passed_tests: 0, skipped_tests: 20 }, "0/20", "qpv-text-secondary"],
    ["15 of 20 passed, 5 skipped", { passed_tests: 15, skipped_tests: 5 }, "15/20", "qpv-text-secondary"],
    ["unavailable", { passed_tests: 15 }, "15/20", "qpv-text-muted"],
    ["unavailable", { passed_tests: 25 }, "25/20", "qpv-text-muted"],
    ["unavailable", { failed_tests: -1 }, "20/20", "qpv-text-muted"],
  ])("shows %s in a neutral colour on the stat card and the catalog panel for %o", async (label, counts, ratio, tone) => {
    window.history.replaceState(null, "", "/?tab=qa-platform&subtab=catalog");
    stubQaBackend([evidenceRoute(() => jsonResponse({ ...STORED_RUN, ...counts }))]);
    render(<Harness />);

    const result = screen.getByTestId("stat-latest-run-result");
    await waitFor(() => expect(result).toHaveTextContent(label));
    expect(result).toHaveClass(tone);
    expect(result).not.toHaveClass(VERDICT_GREEN);
    expect(screen.getByTestId("stat-card-quality-gate")).not.toHaveTextContent("PASSED");
    const panelRatio = within(screen.getByTestId("catalog-evidence-panel")).getByText(ratio);
    expect(panelRatio).toHaveClass(tone);
    expect(panelRatio).not.toHaveClass(VERDICT_GREEN);
  });

  it("shows a full pass in green in both places", async () => {
    window.history.replaceState(null, "", "/?tab=qa-platform&subtab=catalog");
    stubQaBackend([evidenceRoute(() => jsonResponse(STORED_RUN))]);
    render(<Harness />);

    await waitFor(() => expect(screen.getByTestId("stat-latest-run-result")).toHaveTextContent("PASSED"));
    expect(screen.getByTestId("stat-latest-run-result")).toHaveClass(VERDICT_GREEN);
    expect(within(screen.getByTestId("catalog-evidence-panel")).getByText("20/20")).toHaveClass(VERDICT_GREEN);
  });
});

describe("QaPlatformView gate policy text", () => {
  /** A number of one preset policy, read from the backend source. */
  const backendValue = (policy: string, field: string): number => {
    const presets = gateSource.slice(gateSource.indexOf("PRESET_POLICIES"));
    const block = new RegExp(`"${policy}": QualityGatePolicy\\(([\\s\\S]*?)\\n    \\),`).exec(presets)?.[1] ?? "";
    return Number(new RegExp(`\\b${field}=([\\d.]+)`).exec(block)?.[1] ?? Number.NaN);
  };

  it("states the limits that the backend policies enforce", () => {
    const names = Array.from(gateSource.matchAll(/^ {4}"(\w+)": QualityGatePolicy\(/gm), (m) => m[1] ?? "");
    expect(names).toHaveLength(3);
    expect(GATE_POLICIES).toEqual(
      names.map((name) => ({
        name,
        minPassRate: backendValue(name, "min_pass_rate"),
        maxCriticalDefects: backendValue(name, "max_critical_defects"),
        maxContractFailures: backendValue(name, "max_contract_failures"),
        minRagGroundedness: backendValue(name, "min_rag_groundedness"),
      })),
    );
  });

  it("shows the same policy text on the gate and the runner sub-tab", async () => {
    window.history.replaceState(null, "", "/?tab=qa-platform&subtab=gate");
    stubQaBackend();
    const user = userEvent.setup();
    render(<Harness />);

    const labels = GATE_POLICIES.map(gatePolicyLabel);
    expect(labels[1]).toBe("STAGING_STANDARD (at least 95% pass, 0 critical defects, up to 1 contract failure, RAG at least 0.75)");
    const options = (label: string) => within(screen.getByLabelText(label)).getAllByRole("option").map((o) => o.textContent);
    expect(options("Gate Policy Tier")).toEqual(labels);
    await user.click(screen.getByTestId("qa-subtab-runner"));
    expect(options("Target Quality Gate Policy:")).toEqual(labels);
  });
});

describe("QaPlatformView example question", () => {
  it("starts with a question the policy text answers and names only topics it finds", async () => {
    window.history.replaceState(null, "", "/?tab=qa-platform&subtab=ai");
    stubQaBackend();
    render(<Harness />);

    const input = await screen.findByTestId("rag-query-input");
    expect(input).toHaveValue("What does excess baggage cost?");
    // At the default similarity floor a question about "3DS rules" finds no source.
    expect(input).toHaveAttribute("placeholder", "Ask a question about airline policy (baggage, refunds)...");
  });
});

const GATE_APPROVED = {
  run_id: "QG-1",
  policy_name: "PRODUCTION_STRICT",
  status: "PASSED",
  passed: true,
  pass_rate: 1,
  failure_rate: 0,
  total: 7,
  passed_tests: 7,
  failed_tests: 0,
  skipped: 0,
  violations: [],
  signals: {},
  evaluated_at: "2026-10-01T10:00:00Z",
};
const RUNNER_PASSED = { total_tests: 140, passed_tests: 140, failed_tests: 0, duration_ms: 5, results: [], quality_gate: GATE_APPROVED };
const IMPACT_PLAN = {
  selected_test_files: ["tests/api/test_payments.py"],
  selected_tags: [],
  reasoning: [],
  pytest_command: "pytest tests/api/test_payments.py",
  playwright_command: "",
};
const BENCHMARK = {
  total_requests: 40,
  successful_requests: 40,
  failed_requests: 0,
  requests_per_second: 99.5,
  duration_seconds: 1,
  min_latency_ms: 1,
  avg_latency_ms: 1,
  max_latency_ms: 1,
  p50_latency_ms: 1,
  p90_latency_ms: 1,
  p95_latency_ms: 1,
  p99_latency_ms: 1,
};
const PIPELINE_READY = {
  run_id: "LOOP-1",
  overall_status: "PRODUCTION_READY",
  total_duration_sec: 2,
  total_capabilities: 7,
  executed_tests: 20,
  passed_tests: 20,
  failed_tests: 0,
  security_status: "PASSED",
  quality_gate_status: "PASSED",
  defects_found: 0,
  defects_fixed: 0,
  phases: [],
};
const RAG_ANSWER = { answer: "Synthetic answer", citations: [], groundedness_score: 1, provider: "MockAIProvider" };
const RCA_ANSWER = { summary: "s", severity: "HIGH", root_cause: "Synthetic cause", affected_component: "payments", recommended_fix: "f" };

/** The actions of the QA tab: the button, its route, a good answer and a text that only that answer brings. */
const ACTIONS = [
  { name: "gate", subTab: "gate", button: "evaluate-gate-btn", route: "/quality-gate/evaluate", good: GATE_APPROVED, shown: /RELEASE APPROVED/ },
  {
    name: "payload checker",
    subTab: "ai",
    button: "run-security-audit-btn",
    route: "/security/audit",
    good: { report: { status: "SECURE", findings: [], pci_dss_compliant: true, sanitization_status: "PASSED" } },
    shown: /No card data pattern matched/,
  },
  { name: "test runner", subTab: "runner", button: "run-test-suite-btn", route: "/qa/test-runner/execute", good: RUNNER_PASSED, shown: /Quality Gate Status|140\/140/ },
  {
    name: "locator suggestion",
    subTab: "self-heal",
    button: "heal-selector-btn",
    route: "/qa/self-heal/selector",
    good: { run_id: "RUN-1", status: "COMPLETED", recommendation: SUGGESTED },
    shown: /Suggested locator|Locator suggested/,
  },
  { name: "benchmark", subTab: "self-heal", button: "run-stress-btn", route: "/qa/performance/stress-test", good: BENCHMARK, shown: /THROUGHPUT|99\.5/ },
  { name: "RAG assistant", subTab: "ai", button: "rag-query-btn", route: "/ai/rag/query", good: RAG_ANSWER, shown: /Synthetic answer/ },
  { name: "RCA assistant", subTab: "ai", button: "run-rca-btn", route: "/ai/rca", good: RCA_ANSWER, shown: /Synthetic cause/ },
  {
    name: "scripted pipeline",
    subTab: "catalog",
    button: "trigger-orchestrator-btn",
    route: "/qa/orchestrator/run",
    good: PIPELINE_READY,
    shown: /PRODUCTION_READY/,
  },
];

describe("QaPlatformView after a good answer", () => {
  beforeEach(() => {
    // The staff routes need a session; the token is synthetic.
    window.localStorage.setItem("qa_auth_token", "synthetic-token");
  });
  afterEach(() => {
    window.localStorage.removeItem("qa_auth_token");
  });

  /** Opens a sub-tab; `api.up = false` makes the given route answer HTTP 500. */
  function openWith(subTab: string, route: string, good: unknown, extra: Route[] = []) {
    window.history.replaceState(null, "", `/?tab=qa-platform&subtab=${subTab}`);
    const api = { up: true };
    stubQaBackend([
      {
        match: (url, method) => method === "POST" && url.endsWith(route),
        respond: () => (api.up ? jsonResponse(good) : jsonResponse({ detail: "synthetic outage" }, 500)),
      },
      evidenceRoute(() => jsonResponse(STORED_RUN)),
      ...extra,
    ]);
    const { container } = render(<Harness />);
    return { api, container, user: userEvent.setup() };
  }

  it.each(ACTIONS)("$name: an API error removes the old result", async ({ subTab, button, route, good, shown }) => {
    const { api, container, user } = openWith(subTab, route, good);
    await user.click(await screen.findByTestId(button));
    await waitFor(() => expect(container).toHaveTextContent(shown));

    api.up = false;
    await user.click(screen.getByTestId(button));
    expect(await screen.findByTestId("error-banner")).toBeInTheDocument();
    expect(container).not.toHaveTextContent(shown);
    expect(screen.queryByTestId("success-banner")).not.toBeInTheDocument();

    api.up = true;
    await user.click(screen.getByTestId(button));
    await waitFor(() => expect(container).toHaveTextContent(shown));
    expect(screen.queryByTestId("error-banner")).not.toBeInTheDocument();
  });

  it("regression impact: an API error removes the old plan", async () => {
    const { api, container, user } = openWith("runner", "/qa/regression/impact", IMPACT_PLAN);
    await waitFor(() => expect(container).toHaveTextContent("pytest tests/api/test_payments.py"));

    api.up = false;
    await user.click(screen.getByRole("button", { name: /Database & Schema PR/ }));
    expect(await screen.findByTestId("error-banner")).toBeInTheDocument();
    expect(container).not.toHaveTextContent("pytest tests/api/test_payments.py");
  });

  it("release summary: an API error removes the old summary", async () => {
    const { api, container, user } = openWith(
      "runner",
      "/qa/reporting/release-report",
      { run_id: "REL-1", report_markdown: "Synthetic summary" },
      [{ match: (url) => url.endsWith("/qa/test-runner/execute"), respond: () => jsonResponse(RUNNER_PASSED) }],
    );
    await user.click(await screen.findByTestId("run-test-suite-btn"));
    await user.click(await screen.findByTestId("generate-release-report-btn"));
    await waitFor(() => expect(container).toHaveTextContent("Synthetic summary"));

    api.up = false;
    await user.click(screen.getByTestId("generate-release-report-btn"));
    expect(await screen.findByTestId("error-banner")).toBeInTheDocument();
    expect(container).not.toHaveTextContent("Synthetic summary");
  });

  it("scripted pipeline: a failed refresh shows the stored run as unavailable, not the old PASSED", async () => {
    let evidenceUp = true;
    const { user } = openWith("catalog", "/qa/orchestrator/run", PIPELINE_READY, []);
    await waitFor(() => expect(screen.getByTestId("stat-latest-run-result")).toHaveTextContent("PASSED"));
    stubQaBackend([
      { match: (url) => url.endsWith("/qa/orchestrator/run"), respond: () => jsonResponse(PIPELINE_READY) },
      evidenceRoute(() => (evidenceUp ? jsonResponse(STORED_RUN) : jsonResponse({ detail: "synthetic outage" }, 500))),
    ]);
    evidenceUp = false;
    await user.click(screen.getByTestId("trigger-orchestrator-btn"));
    await waitFor(() => expect(screen.getByTestId("stat-latest-run-result")).toHaveTextContent("unavailable"));
    expect(screen.queryByTestId("stat-latest-run-stamp")).not.toBeInTheDocument();
    expect(screen.getByTestId("catalog-evidence-panel")).toHaveTextContent("unavailable");
  });

  it("gate history: a failed refresh replaces the old rows with the error", async () => {
    let up = true;
    window.history.replaceState(null, "", "/?tab=qa-platform&subtab=gate");
    stubQaBackend([
      {
        match: (url) => url.includes("/quality-gate/runs"),
        respond: () => (up ? jsonResponse([GATE_APPROVED]) : jsonResponse({ detail: "synthetic outage" }, 500)),
      },
    ]);
    const user = userEvent.setup();
    render(<Harness />);
    expect(await screen.findByText("QG-1")).toBeInTheDocument();

    up = false;
    await user.click(screen.getByRole("button", { name: /Refresh/ }));
    expect(await screen.findByTestId("gate-history-error")).toBeInTheDocument();
    expect(screen.queryByText("APPROVED (simulation)")).not.toBeInTheDocument();
  });

  it.each([
    { action: "gate", change: (user: ReturnType<typeof userEvent.setup>) => user.type(screen.getByLabelText("Failed Tests"), "4") },
    { action: "payload checker", change: (user: ReturnType<typeof userEvent.setup>) => user.click(screen.getByRole("button", { name: /Card Data/ })) },
    { action: "test runner", change: (user: ReturnType<typeof userEvent.setup>) => user.selectOptions(screen.getByLabelText("Target Quality Gate Policy:"), "DEV_PR_FAST") },
    { action: "locator suggestion", change: (user: ReturnType<typeof userEvent.setup>) => user.click(screen.getByRole("button", { name: "Preset: Dynamic ID" })) },
    { action: "benchmark", change: (user: ReturnType<typeof userEvent.setup>) => user.selectOptions(screen.getByTestId("stress-requests-select"), "80") },
  ])("$action: a result is not shown next to other inputs", async ({ action, change }) => {
    const { subTab, button, route, good, shown } = ACTIONS.find((a) => a.name === action)!;
    const { container, user } = openWith(subTab, route, good);
    await user.click(await screen.findByTestId(button));
    await waitFor(() => expect(container).toHaveTextContent(shown));

    await change(user);
    expect(container).not.toHaveTextContent(shown);
  });

  it.each([
    [{ passed_tests: 0, failed_tests: 0 }, "No tests passed"],
    [{ passed_tests: 135, failed_tests: 0 }, "135 of 140 passed, 5 skipped"],
    [{ passed_tests: 137, failed_tests: 3 }, "137 of 140 tests passed, 3 failed"],
  ])("test runner: %o is never plain green", async (counts, text) => {
    const { user } = openWith("runner", "/qa/test-runner/execute", { ...RUNNER_PASSED, ...counts });
    await user.click(await screen.findByTestId("run-test-suite-btn"));

    const card = (await screen.findByText("Passed (Simulated)")).closest(".stat-card") as HTMLElement;
    expect(card).toHaveTextContent(text);
    expect(within(card).getByText(String(counts.passed_tests))).not.toHaveClass(VERDICT_GREEN);
    expect(screen.getByTestId("runner-gate-status")).not.toHaveClass(VERDICT_GREEN);
  });

  it("scripted pipeline: a check that was not evaluated has a neutral chip, neither green nor red", async () => {
    const { user } = openWith("catalog", "/qa/orchestrator/run", {
      ...PIPELINE_READY,
      overall_status: "BLOCKED_BY_QUALITY_GATE",
      security_status: "NOT_EVALUATED",
      quality_gate_status: "FAILED",
      phases: [
        { phase_name: "SECURITY_AUDIT", status: "NOT_EVALUATED", duration_ms: 1 },
        { phase_name: "RUN", status: "PASSED", duration_ms: 1 },
        { phase_name: "QUALITY_GATE", status: "FAILED", duration_ms: 1 },
        { phase_name: "UNKNOWN", status: "SOMETHING_NEW", duration_ms: 1 },
      ],
    });
    await user.click(await screen.findByTestId("trigger-orchestrator-btn"));

    const notEvaluated = await screen.findByText(/^SECURITY_AUDIT: not evaluated/);
    expect(notEvaluated).toHaveClass("badge-secondary");
    expect(notEvaluated).not.toHaveClass("qpv-chip-phase--passed");
    expect(notEvaluated).not.toHaveClass("qpv-chip-phase--failed");
    expect(screen.getByText(/^RUN: PASSED/)).toHaveClass("qpv-chip-phase--passed");
    expect(screen.getByText(/^QUALITY_GATE: FAILED/)).toHaveClass("qpv-chip-phase--failed");
    expect(screen.getByText(/^UNKNOWN: SOMETHING_NEW/)).toHaveClass("qpv-chip-phase--failed");
    expect(screen.getByText("BLOCKED_BY_QUALITY_GATE")).not.toHaveClass(VERDICT_GREEN);
  });

  it("scripted pipeline: a report with no passed test is not green", async () => {
    const { user } = openWith("catalog", "/qa/orchestrator/run", { ...PIPELINE_READY, executed_tests: 0, passed_tests: 0 });
    await user.click(await screen.findByTestId("trigger-orchestrator-btn"));
    expect(await screen.findByText("PRODUCTION_READY")).not.toHaveClass(VERDICT_GREEN);
  });
});

describe("QaPlatformView stat cards from the keyboard", () => {
  it.each([
    ["stat-card-automated-tests", "tests"],
    ["stat-card-quality-gate", "runs"],
  ])("%s opens its explorer with Space, without scrolling the page", async (card, subTab) => {
    window.history.replaceState(null, "", "/?tab=qa-platform&subtab=overview");
    stubQaBackend([]);
    render(<Harness />);

    // false: the browser's own action for Space (scrolling) was stopped.
    expect(fireEvent.keyDown(await screen.findByTestId(card), { key: " " })).toBe(false);
    await waitFor(() => expect(screen.getByTestId(`qa-subtab-${subTab}`)).toHaveAttribute("aria-current", "true"));
  });
});
