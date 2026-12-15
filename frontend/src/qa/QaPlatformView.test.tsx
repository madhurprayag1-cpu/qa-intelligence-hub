/// <reference types="node" />
import { readFileSync, readdirSync } from "node:fs";
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { ReadOnlyDemoContext } from "../components/ReadOnlyDemoContext";
import { jsonResponse, requestUrl, stubFetch } from "../test/fetchMock";
import { QaPlatformView } from "./QaPlatformView";
import { useQaPlatform } from "./useQaPlatform";

// Read from disk: Vitest turns CSS imports (even ?raw) into empty modules.
const fromHere = (rel: string) => decodeURIComponent(new URL(rel, import.meta.url).pathname);
const shellSource = readFileSync(fromHere("./QaPlatformView.tsx"), "utf8");
// The view's sub-tabs and cards live in ./platform/ (P3-1 split); they share QaPlatformView.css.
const partFiles = readdirSync(fromHere("./platform/")).filter((file) => file.endsWith(".tsx"));
const partSources = partFiles.map((file) => readFileSync(fromHere(`./platform/${file}`), "utf8"));
const viewSource = [shellSource, ...partSources].join("\n");
const viewCss = readFileSync(fromHere("./QaPlatformView.css"), "utf8");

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
    expect(screen.getByTestId("qa-readonly-demo-banner")).toHaveTextContent("Read-only public demo");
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

    expect(await screen.findByTestId("gate-history-error")).toHaveTextContent("Audit history unavailable");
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

    expect(await screen.findByTestId("gate-history-error")).toHaveTextContent("Audit history unavailable");
    expect(screen.queryByTestId("gate-history-empty")).not.toBeInTheDocument();
    unmount();

    window.history.replaceState(null, "", "/?tab=qa-platform&subtab=gate");
    stubQaBackend();
    render(<Harness />);
    expect(await screen.findByTestId("gate-history-empty")).toHaveTextContent("No previous evaluations recorded.");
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
      truthful_refusal_score: 1,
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
    expect(screen.getByText(/baggage_policy\.md \(c-1\)/)).toBeInTheDocument();
    expect(screen.getByText(/\{"title":"Fees"\} \(c-2\)/)).toBeInTheDocument();
  });
});
