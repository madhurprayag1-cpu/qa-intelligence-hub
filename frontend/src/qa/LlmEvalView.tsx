import { fetchLlmEvalLatest } from "../api";
import type { LlmEvalLatest } from "../api";
import { AsyncBoundary, EmptyState } from "../components/DataState";
import { ErrorBoundary } from "../components/ErrorBoundary";
import { MISSING_VALUE, formatDateTime } from "../format";
import { useApiResource } from "../hooks/useApiResource";
import { formatCost, formatScore } from "./llmEvalFormat";
import "./LlmEvalView.css";

/**
 * Live LLM evaluation panel (gap review S25). Shows only what the committed
 * report/history files say (GET /qa/llm-eval/latest): scores vs thresholds per
 * domain, pass/fail, model, date, estimated cost and the run trend. It loads
 * the first time it is shown (the QA section's AI sub-tab).
 */

type Threshold = NonNullable<LlmEvalLatest["thresholds"]>[number];
type Domain = NonNullable<LlmEvalLatest["domains"]>[number];
type TrendPoint = NonNullable<LlmEvalLatest["trend"]>[number];

const TREND_ROWS = 10;
const SHORT_HASH = 19; // "sha256:" + 12 hex characters

function resultLabel(passed: boolean | null | undefined, gated = true): string {
  if (!gated) return "Reported, not gated";
  if (passed === true) return "Pass";
  if (passed === false) return "Fail";
  return MISSING_VALUE;
}

/** Cell class for a pass / fail / not-gated result (colours live in LlmEvalView.css). */
function resultClass(passed: boolean | null | undefined): string {
  if (passed === true) return "le-cell le-result-pass";
  if (passed === false) return "le-cell le-result-fail";
  return "le-cell le-result-none";
}

function Verdict({ status, passed }: { status: string; passed: boolean | null | undefined }) {
  const tone = passed === true ? "le-verdict-success" : passed === false ? "le-verdict-danger" : "le-verdict-warning";
  return (
    <span
      data-testid="llm-eval-verdict"
      data-status={status}
      className={`le-verdict ${tone}`}
    >
      {status.toUpperCase().replace(/_/g, " ")}
    </span>
  );
}

function DomainTable({ domains }: { domains: Domain[] }) {
  return (
    <table className="le-table" data-testid="llm-eval-domains" aria-label="Case pass rate per domain">
      <thead>
        <tr>
          <th className="le-cell le-head-cell" scope="col">Domain</th>
          <th className="le-cell le-head-cell" scope="col">Case pass rate</th>
          <th className="le-cell le-head-cell" scope="col">Threshold</th>
          <th className="le-cell le-head-cell" scope="col">Result</th>
        </tr>
      </thead>
      <tbody>
        {domains.map((d) => {
          const gated = d.threshold !== null && d.threshold !== undefined;
          return (
            <tr key={d.name} data-testid={`llm-eval-domain-${d.name}`}>
              <th className="le-cell le-row-head" scope="row">{d.name}</th>
              <td className="le-cell" data-testid="llm-eval-domain-rate">
                {formatScore(d.pass_rate)}
                {d.cases !== null && d.cases !== undefined && d.passed_cases !== null && d.passed_cases !== undefined
                  ? ` (${d.passed_cases}/${d.cases})`
                  : ""}
              </td>
              <td className="le-cell" data-testid="llm-eval-domain-threshold">{gated ? formatScore(d.threshold) : MISSING_VALUE}</td>
              <td className={resultClass(gated ? d.passed : null)} data-testid="llm-eval-domain-result">
                {resultLabel(d.passed, gated)}
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

function ThresholdTable({ thresholds }: { thresholds: Threshold[] }) {
  return (
    <table className="le-table" data-testid="llm-eval-thresholds" aria-label="Overall signals against thresholds">
      <thead>
        <tr>
          <th className="le-cell le-head-cell" scope="col">Signal</th>
          <th className="le-cell le-head-cell" scope="col">Actual</th>
          <th className="le-cell le-head-cell" scope="col">Threshold</th>
          <th className="le-cell le-head-cell" scope="col">Result</th>
        </tr>
      </thead>
      <tbody>
        {thresholds.map((t) => (
          <tr key={t.name} data-testid={`llm-eval-threshold-${t.name}`}>
            <th className="le-cell le-row-head" scope="row">{t.name}</th>
            <td className="le-cell">{formatScore(t.actual)}</td>
            <td className="le-cell">{formatScore(t.threshold)}</td>
            <td className={resultClass(t.passed)}>{resultLabel(t.passed)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** Case pass rate per run as a small line (0 to 1 scale); runs without a score are skipped. */
function TrendSparkline({ points }: { points: TrendPoint[] }) {
  const scored = points.filter((p) => typeof p.case_pass_rate === "number");
  if (scored.length < 2) return null;
  const width = 160;
  const height = 40;
  const step = width / (scored.length - 1);
  const coords = scored
    .map((p, i) => `${(i * step).toFixed(1)},${(height - (p.case_pass_rate as number) * height).toFixed(1)}`)
    .join(" ");
  return (
    <svg
      width={width}
      height={height}
      viewBox={`0 0 ${width} ${height}`}
      role="img"
      aria-label={`Case pass rate over the last ${scored.length} scored runs`}
      data-testid="llm-eval-trend-sparkline"
      className="le-sparkline"
    >
      <polyline points={coords} fill="none" stroke="var(--primary)" strokeWidth={2} />
    </svg>
  );
}

function TrendTable({ trend }: { trend: TrendPoint[] }) {
  const recent = trend.slice(-TREND_ROWS).reverse();
  return (
    <div data-testid="llm-eval-trend">
      <div className="le-trend-head">
        <h3 className="le-trend-title">
          Trend ({trend.length} recorded run{trend.length === 1 ? "" : "s"})
        </h3>
        <TrendSparkline points={trend} />
      </div>
      <table className="le-table" aria-label="Recorded runs, newest first">
        <thead>
          <tr>
            <th className="le-cell le-head-cell" scope="col">Run</th>
            <th className="le-cell le-head-cell" scope="col">Date</th>
            <th className="le-cell le-head-cell" scope="col">Status</th>
            <th className="le-cell le-head-cell" scope="col">Case pass rate</th>
            <th className="le-cell le-head-cell" scope="col">Est. cost</th>
          </tr>
        </thead>
        <tbody>
          {recent.map((p, i) => (
            <tr key={`${p.run_id ?? "run"}-${i}`} data-testid="llm-eval-trend-row">
              <td className="le-cell">{p.run_id ?? MISSING_VALUE}</td>
              <td className="le-cell">{formatDateTime(p.evaluated_at)}</td>
              <td className="le-cell">{p.status ?? MISSING_VALUE}</td>
              <td className="le-cell">{formatScore(p.case_pass_rate)}</td>
              <td className="le-cell">{formatCost(p.cost_usd_est)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function ConfiguredThresholds({ data }: { data: LlmEvalLatest }) {
  const configured = data.configured;
  if (!configured) return null;
  const domains = Object.entries(configured.domain_thresholds ?? {});
  return (
    <div data-testid="llm-eval-configured" className="le-configured">
      <p className="le-configured-line">
        Configured: {configured.provider ?? MISSING_VALUE} / {configured.model ?? MISSING_VALUE}, budget{" "}
        {formatCost(configured.budget_usd)} per run, minimum case pass rate {formatScore(configured.min_case_pass_rate)}.
      </p>
      {domains.length > 0 && (
        <p className="le-configured-line">
          Domain thresholds: {domains.map(([name, limit]) => `${name} ${formatScore(limit)}`).join(", ")}.
        </p>
      )}
    </div>
  );
}

function Results({ data }: { data: LlmEvalLatest }) {
  const run = data.run;
  if (!run) return null;
  const usage = data.usage;
  return (
    <>
      <dl
        data-testid="llm-eval-meta"
        className="le-meta"
      >
        <dt>Model</dt>
        <dd data-testid="llm-eval-model">
          {run.provider ?? MISSING_VALUE} / {run.model ?? MISSING_VALUE}
          {run.model_version_reported ? ` (reported version ${run.model_version_reported})` : ""}
        </dd>
        <dt>Run date</dt>
        <dd data-testid="llm-eval-date">{formatDateTime(run.evaluated_at)}</dd>
        <dt>Cases</dt>
        <dd>
          {run.passed_cases ?? MISSING_VALUE} passed of {run.evaluated_cases ?? MISSING_VALUE} evaluated (
          {run.total_cases ?? MISSING_VALUE} in the set)
        </dd>
        <dt>Prompt set</dt>
        <dd className="le-mono" title={run.prompt_set_hash ?? undefined}>
          {run.prompt_set_hash ? run.prompt_set_hash.slice(0, SHORT_HASH) : MISSING_VALUE}
        </dd>
        <dt>Est. cost</dt>
        <dd data-testid="llm-eval-cost">
          {formatCost(usage?.cost_usd_est)}
          {usage?.budget_usd !== null && usage?.budget_usd !== undefined ? ` of ${formatCost(usage.budget_usd)} budget` : ""}
          {usage?.model_calls !== null && usage?.model_calls !== undefined ? `, ${usage.model_calls} model calls` : ""}
          {data.cost_is_estimate === false ? "" : " (estimate)"}
        </dd>
      </dl>

      {data.domains && data.domains.length > 0 && <DomainTable domains={data.domains} />}
      {data.thresholds && data.thresholds.length > 0 && (
        <div className="le-mt-12">
          <ThresholdTable thresholds={data.thresholds} />
        </div>
      )}
      {data.thresholds_from === "config" && (
        <p className="stat-detail le-mt-8" data-testid="llm-eval-thresholds-note">
          Thresholds come from the current config, which may have changed since this run.
        </p>
      )}
    </>
  );
}

function LlmEvalViewInner({ hideWhenEmpty }: { hideWhenEmpty: boolean }) {
  const resource = useApiResource<LlmEvalLatest>("llm-eval-latest", (signal) => fetchLlmEvalLatest({ signal }));
  const data = resource.data;

  // Nothing to show yet: leave the panel out so visitors do not see an empty card.
  if (hideWhenEmpty && data?.state === "no_results") return null;

  return (
    <div className="card fade-in llm-eval-panel" data-testid="llm-eval-panel">
      <div className="card-header">
        <div>
          <h2 className="card-title">Live LLM evaluation</h2>
          <p className="card-subtitle">
            Nightly RAG evaluation against a real model with a hard cost budget: scores vs thresholds per domain.
          </p>
        </div>
        {data?.state === "results" && data.run && <Verdict status={data.run.status} passed={data.run.passed} />}
      </div>

      <AsyncBoundary
        loading={!resource.error && !data}
        loadingRows={3}
        loadingLabel="Loading live LLM evaluation…"
        loadingTestId="llm-eval-loading"
        error={resource.error ? resource.error.message || "Failed to load the live LLM evaluation results" : null}
        errorTitle="Live LLM evaluation unavailable"
        onRetry={resource.reload}
        errorTestId="llm-eval-error"
        empty={data?.state === "no_results"}
        emptyFallback={
          data && (
            <>
              <EmptyState className="stat-detail le-text-13" testId="llm-eval-empty">
                No results yet. {data.message}
              </EmptyState>
              <ConfiguredThresholds data={data} />
            </>
          )
        }
      >
        {() =>
          data?.state === "results" && (
            <>
              <Results data={data} />
              {data.trend && data.trend.length > 0 && <TrendTable trend={data.trend} />}
              <p className="stat-detail le-mt-12" data-testid="llm-eval-source">
                Source: {[data.sources.report_file, data.sources.history_file].filter(Boolean).join(", ")}
              </p>
            </>
          )
        }
      </AsyncBoundary>
    </div>
  );
}

/** Live LLM eval panel inside its own error boundary, so a render crash stays in this card. */
export function LlmEvalView({ hideWhenEmpty = false }: { hideWhenEmpty?: boolean } = {}) {
  return (
    <ErrorBoundary name="Live LLM evaluation">
      <LlmEvalViewInner hideWhenEmpty={hideWhenEmpty} />
    </ErrorBoundary>
  );
}
