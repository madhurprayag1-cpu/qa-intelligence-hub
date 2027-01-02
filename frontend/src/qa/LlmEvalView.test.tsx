import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { LlmEvalLatest } from "../api";
import { jsonResponse, requestUrl, stubFetch } from "../test/fetchMock";
import { expectScopedViewStyles, readSource } from "../test/styleHygiene";
import { LlmEvalView } from "./LlmEvalView";
import { formatScore } from "./llmEvalFormat";
import { at } from "../test/at";

const sources = { config_file: ".qa/live-llm-eval.json", report_file: null, history_file: null };
const configured = {
  provider: "gemini",
  model: "gemini-3.1-flash-lite",
  budget_usd: 0.25,
  min_case_pass_rate: 0.8,
  domain_thresholds: { airline: 0.7, healthcare: 0.5 },
};

function noResults(): LlmEvalLatest {
  return {
    state: "no_results",
    message: "No live LLM evaluation results are committed yet.",
    sources,
    thresholds_from: null,
    configured,
    run: null,
    thresholds: [],
    domains: [],
    usage: null,
    cost_is_estimate: true,
    trend: [],
  };
}

function results(overrides: Partial<LlmEvalLatest> = {}): LlmEvalLatest {
  return {
    state: "results",
    message: "Latest run from .qa/live-llm-eval-report.json.",
    sources: { ...sources, report_file: ".qa/live-llm-eval-report.json", history_file: ".qa/live-llm-eval-history.json" },
    thresholds_from: "report",
    configured,
    run: {
      run_id: "9001",
      revision: "abc123",
      evaluated_at: "2026-12-13T03:43:00+00:00",
      status: "failed",
      passed: false,
      provider: "gemini",
      model: "gemini-3.1-flash-lite",
      model_version_reported: "gemini-3.1-flash-lite-001",
      prompt_set_hash: "sha256:0123456789abcdef0123456789abcdef",
      evaluated_cases: 12,
      total_cases: 12,
      passed_cases: 10,
    },
    thresholds: [
      { name: "groundedness", threshold: 0.6, actual: 0.7512, passed: true },
      { name: "case_pass_rate", threshold: 0.8, actual: 0.8333, passed: true },
    ],
    domains: [
      { name: "airline", cases: 6, passed_cases: 5, pass_rate: 0.8333, threshold: 0.7, passed: true },
      { name: "healthcare", cases: 2, passed_cases: 0, pass_rate: 0, threshold: 0.5, passed: false },
      { name: "retail", cases: 1, passed_cases: 1, pass_rate: 1, threshold: null, passed: null },
    ],
    usage: { model_calls: 13, input_tokens_est: 9000, output_tokens_est: 1200, cost_usd_est: 0.0123, budget_usd: 0.25 },
    cost_is_estimate: true,
    trend: [
      { run_id: "9000", evaluated_at: "2026-12-12T03:43:00+00:00", status: "passed", case_pass_rate: 0.9, cost_usd_est: 0.011, model: "gemini-3.1-flash-lite", model_version_reported: null, prompt_set_hash: null },
      { run_id: "9001", evaluated_at: "2026-12-13T03:43:00+00:00", status: "failed", case_pass_rate: 0.8333, cost_usd_est: 0.0123, model: "gemini-3.1-flash-lite", model_version_reported: null, prompt_set_hash: null },
    ],
    ...overrides,
  };
}

describe("LlmEvalView", () => {
  it("requests the latest committed eval once", async () => {
    const fetchMock = stubFetch(() => jsonResponse(results()));

    render(<LlmEvalView />);

    expect(screen.getByTestId("llm-eval-loading")).toBeInTheDocument();
    await screen.findByTestId("llm-eval-meta");
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(requestUrl(at(fetchMock.mock.calls, 0)[0])).toMatch(/\/qa\/llm-eval\/latest$/);
  });

  it("renders the verdict, model, date, cost and scores vs thresholds per domain", async () => {
    stubFetch(() => jsonResponse(results()));

    render(<LlmEvalView />);

    const verdict = await screen.findByTestId("llm-eval-verdict");
    expect(verdict).toHaveTextContent("FAILED");
    expect(verdict).toHaveAttribute("data-status", "failed");
    expect(screen.getByTestId("llm-eval-model")).toHaveTextContent(
      "gemini / gemini-3.1-flash-lite (reported version gemini-3.1-flash-lite-001)",
    );
    expect(screen.getByTestId("llm-eval-date")).toHaveTextContent("13 Dec 2026");
    expect(screen.getByTestId("llm-eval-cost")).toHaveTextContent("$0.0123 of $0.2500 budget, 13 model calls (estimate)");

    const airline = screen.getByTestId("llm-eval-domain-airline");
    expect(within(airline).getByTestId("llm-eval-domain-rate")).toHaveTextContent("0.833 (5/6)");
    expect(within(airline).getByTestId("llm-eval-domain-threshold")).toHaveTextContent("0.7");
    expect(within(airline).getByTestId("llm-eval-domain-result")).toHaveTextContent("Pass");
    const healthcare = screen.getByTestId("llm-eval-domain-healthcare");
    expect(within(healthcare).getByTestId("llm-eval-domain-rate")).toHaveTextContent("0 (0/2)");
    expect(within(healthcare).getByTestId("llm-eval-domain-result")).toHaveTextContent("Fail");
    const retail = screen.getByTestId("llm-eval-domain-retail");
    expect(within(retail).getByTestId("llm-eval-domain-result")).toHaveTextContent("Reported, not gated");

    const thresholds = screen.getByTestId("llm-eval-thresholds");
    expect(within(thresholds).getByTestId("llm-eval-threshold-groundedness")).toHaveTextContent("groundedness0.7510.6Pass");
    expect(screen.queryByTestId("llm-eval-thresholds-note")).not.toBeInTheDocument();
  });

  it("shows the trend newest first with a sparkline", async () => {
    stubFetch(() => jsonResponse(results()));

    render(<LlmEvalView />);

    const trend = await screen.findByTestId("llm-eval-trend");
    expect(trend).toHaveTextContent("Trend (2 recorded runs)");
    const rows = within(trend).getAllByTestId("llm-eval-trend-row");
    expect(rows[0]).toHaveTextContent("9001");
    expect(rows[1]).toHaveTextContent("9000");
    expect(rows[1]).toHaveTextContent("$0.0110");
    expect(within(trend).getByRole("img", { name: "Case pass rate over the last 2 scored runs" })).toBeInTheDocument();
  });

  it("notes when thresholds come from the config rather than the run's report", async () => {
    stubFetch(() => jsonResponse(results({ thresholds_from: "config", trend: [] })));

    render(<LlmEvalView />);

    expect(await screen.findByTestId("llm-eval-thresholds-note")).toHaveTextContent(
      "Thresholds come from the current config",
    );
    expect(screen.queryByTestId("llm-eval-trend")).not.toBeInTheDocument();
  });

  it("shows the no-results state with the configured thresholds and no invented scores", async () => {
    stubFetch(() => jsonResponse(noResults()));

    render(<LlmEvalView />);

    expect(await screen.findByTestId("llm-eval-empty")).toHaveTextContent(
      "No results yet. No live LLM evaluation results are committed yet.",
    );
    const configuredBlock = screen.getByTestId("llm-eval-configured");
    expect(configuredBlock).toHaveTextContent("gemini / gemini-3.1-flash-lite, budget $0.2500 per run");
    expect(configuredBlock).toHaveTextContent("Domain thresholds: airline 0.7, healthcare 0.5.");
    expect(screen.queryByTestId("llm-eval-verdict")).not.toBeInTheDocument();
    expect(screen.queryByTestId("llm-eval-domains")).not.toBeInTheDocument();
  });

  it("renders nothing while there are no results when asked to hide the empty panel", async () => {
    let asked = false;
    stubFetch(() => {
      asked = true;
      return jsonResponse(noResults());
    });

    const { container } = render(<LlmEvalView hideWhenEmpty />);

    await vi.waitFor(() => expect(asked).toBe(true));
    await vi.waitFor(() => expect(screen.queryByTestId("llm-eval-loading")).not.toBeInTheDocument());
    expect(container).toBeEmptyDOMElement();
  });

  it("shows an error with a working retry", async () => {
    let calls = 0;
    stubFetch(() => (++calls === 1 ? jsonResponse({ detail: "boom" }, 500) : jsonResponse(noResults())));

    render(<LlmEvalView />);

    const error = await screen.findByTestId("llm-eval-error");
    expect(error).toHaveTextContent("Live LLM evaluation unavailable");
    await userEvent.click(within(error).getByRole("button", { name: "Retry" }));
    expect(await screen.findByTestId("llm-eval-empty")).toBeInTheDocument();
    expect(screen.queryByTestId("llm-eval-error")).not.toBeInTheDocument();
  });
});

describe("formatScore", () => {
  it("keeps file values unscaled with at most three decimals", () => {
    expect(formatScore(0.66)).toBe("0.66");
    expect(formatScore(0.83333)).toBe("0.833");
    expect(formatScore(1)).toBe("1");
    expect(formatScore(null)).toBe("—");
  });
});

describe("LlmEvalView styles (P3-1)", () => {
  it("keeps its styles in LlmEvalView.css, scoped to the panel", () => {
    expectScopedViewStyles({
      source: readSource(import.meta.url, "./LlmEvalView.tsx"),
      css: readSource(import.meta.url, "./LlmEvalView.css"),
      rootClass: "llm-eval-panel",
      prefix: "le",
    });
  });

  it("colours the verdict and each result with a class per outcome", async () => {
    stubFetch(() => jsonResponse(results()));

    render(<LlmEvalView />);

    expect(await screen.findByTestId("llm-eval-verdict")).toHaveClass("le-verdict", "le-verdict-danger");
    expect(screen.getByTestId("llm-eval-panel")).toHaveClass("llm-eval-panel");
    const result = (domain: string) =>
      within(screen.getByTestId(`llm-eval-domain-${domain}`)).getByTestId("llm-eval-domain-result");
    expect(result("airline")).toHaveClass("le-cell", "le-result-pass");
    expect(result("healthcare")).toHaveClass("le-cell", "le-result-fail");
    expect(result("retail")).toHaveClass("le-cell", "le-result-none");
  });

  it("shows a passed run's verdict in the success tone and an unknown result as warning", async () => {
    const passed = results();
    stubFetch(() => jsonResponse({ ...passed, run: { ...passed.run!, status: "passed", passed: true } }));
    const { unmount } = render(<LlmEvalView />);
    expect(await screen.findByTestId("llm-eval-verdict")).toHaveClass("le-verdict-success");
    unmount();

    stubFetch(() => jsonResponse({ ...passed, run: { ...passed.run!, status: "error", passed: null } }));
    render(<LlmEvalView />);
    expect(await screen.findByTestId("llm-eval-verdict")).toHaveClass("le-verdict-warning");
  });
});
