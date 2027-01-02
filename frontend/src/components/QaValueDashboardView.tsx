import { fetchQaValueMetrics } from "../api";
import { useApiResource } from "../hooks/useApiResource";
import type { QaValueMetric, QaValueMetrics, QaValueSection } from "../types";
import { AsyncBoundary, EmptyState } from "./DataState";
import { ErrorBoundary } from "./ErrorBoundary";

/**
 * QA Value dashboard: renders the CI-generated qa-value-metrics.json
 * (schema_version 1) generically. Sections and metrics come only from the
 * file, so new metrics need no frontend change. One exception: files written
 * before production builds and deploys were told apart (see LEGACY_METRICS).
 */

type LoadState =
  | { kind: "loading" }
  | { kind: "error"; message: string }
  | { kind: "ready"; data: QaValueMetrics };

const SHORT_SHA_LENGTH = 7;

// UTC, fixed format: the same file renders the same text in every timezone.
function formatGeneratedAt(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return `${date.toISOString().slice(0, 16).replace("T", " ")} UTC`;
}

const DAY_MS = 86_400_000;
const STALE_AFTER_DAYS = 7;

// Whole days old when the snapshot is older than 7 days; null when fresh or the date is invalid.
function staleDays(iso: string, now: number = Date.now()): number | null {
  const time = new Date(iso).getTime();
  if (Number.isNaN(time)) return null;
  const age = now - time;
  return age > STALE_AFTER_DAYS * DAY_MS ? Math.floor(age / DAY_MS) : null;
}

// Only https links are rendered, so a bad file cannot inject a javascript: URL.
function safeHttpsUrl(url: string | null): string | null {
  return url && url.startsWith("https://") ? url : null;
}

// Older files used these ids for numbers that counted production builds, not
// deploys. The newer files use other ids, so only old entries are corrected.
const LEGACY_METRICS = new Map<string, (metric: QaValueMetric) => QaValueMetric>([
  [
    "deploy_frequency",
    (metric) => ({
      ...metric,
      label: "Production builds per week",
      detail:
        metric.status === "na"
          ? "No production builds recorded in the window."
          : "Counts builds. A build goes live only when it is promoted, so this is not a deploy count.",
    }),
  ],
  ["lead_time", (metric) => ({ ...metric, label: "PR open to merge (median)" })],
  [
    "change_failure_rate",
    (metric) => ({
      ...metric,
      status: "na",
      value: null,
      detail: "Not measured in this file: it also counted builds that were not live yet as failed.",
    }),
  ],
]);

function correctLegacySection(section: QaValueSection): QaValueSection {
  if (!section.metrics.some((metric) => LEGACY_METRICS.has(metric.id))) return section;
  return {
    ...section,
    title: "Delivery",
    description: "How fast changes merge and how often main is built for production.",
    metrics: section.metrics.map((metric) => LEGACY_METRICS.get(metric.id)?.(metric) ?? metric),
  };
}

function MetricCard({ metric }: { metric: QaValueMetric }) {
  const notAvailable = metric.status === "na";
  return (
    <li
      className={`stat-card qa-value-metric${notAvailable ? " qa-value-metric-na" : ""}`}
      data-testid={`qa-value-metric-${metric.id}`}
      data-status={metric.status}
    >
      <span className="stat-label">{metric.label}</span>
      <span className="stat-value" data-testid="qa-value-metric-value">
        {notAvailable ? "N/A" : metric.display}
      </span>
      <span className="stat-detail" data-testid="qa-value-metric-detail">
        {notAvailable ? `Not available: ${metric.detail}` : metric.detail}
      </span>
      <span className="stat-detail" data-testid="qa-value-metric-source">
        Source: {metric.source}
      </span>
    </li>
  );
}

function SectionBlock({ section }: { section: QaValueSection }) {
  const headingId = `qa-value-section-${section.id}-title`;
  return (
    <section
      aria-labelledby={headingId}
      className="qa-value-section"
      data-testid={`qa-value-section-${section.id}`}
    >
      <h3 id={headingId} className="qa-value-section-title">{section.title}</h3>
      <p className="card-subtitle">{section.description}</p>
      <ul className="qa-grid qa-value-list">
        {section.metrics.map((metric) => (
          <MetricCard key={metric.id} metric={metric} />
        ))}
      </ul>
    </section>
  );
}

function ProvenanceLine({ data }: { data: QaValueMetrics }) {
  const runUrl = safeHttpsUrl(data.source.ci_run_url);
  const shortSha = data.source.revision?.slice(0, SHORT_SHA_LENGTH);
  const stale = staleDays(data.generated_at);
  return (
    <>
    {stale !== null && (
      <p role="status" className="card-subtitle" data-testid="qa-value-stale">
        Snapshot is {stale} days old. Numbers may be out of date.
      </p>
    )}
    <p className="card-subtitle qa-value-provenance" data-testid="qa-value-provenance">
      Generated <time dateTime={data.generated_at}>{formatGeneratedAt(data.generated_at)}</time>
      {" · "}last {data.window_days} days · {data.repository}
      {runUrl && (
        <>
          {" · "}
          <a href={runUrl} target="_blank" rel="noopener noreferrer" data-testid="qa-value-ci-run-link">
            CI run{data.source.ci_run_id ? ` #${data.source.ci_run_id}` : ""}
            {shortSha ? ` (${shortSha})` : ""}
          </a>
        </>
      )}
      {!runUrl && shortSha && <> · revision {shortSha}</>}
    </p>
    </>
  );
}

function QaValueDashboardViewInner() {
  const metrics = useApiResource<QaValueMetrics>("qa-value-metrics", (signal) => fetchQaValueMetrics({ signal }));
  const state: LoadState = metrics.error
    ? { kind: "error", message: metrics.error.message || "Failed to load QA value metrics" }
    : metrics.data
      ? { kind: "ready", data: metrics.data }
      : { kind: "loading" };

  return (
    <div className="card fade-in" data-testid="qa-value-dashboard">
      <div className="card-header">
        <div>
          <h2 className="card-title">QA Value</h2>
          {state.kind === "ready" ? (
            <ProvenanceLine data={state.data} />
          ) : (
            <p className="card-subtitle">What the QA platform delivered, measured from CI data.</p>
          )}
        </div>
      </div>

      <AsyncBoundary
        loading={state.kind === "loading"}
        loadingRows={4}
        loadingLabel="Loading QA value metrics…"
        loadingTestId="qa-value-loading"
        error={state.kind === "error" ? state.message : null}
        errorTitle="QA value metrics unavailable"
        onRetry={metrics.reload}
        errorTestId="qa-value-error"
        empty={state.kind === "ready" && state.data.sections.length === 0}
        emptyFallback={
          <EmptyState className="stat-detail" testId="qa-value-empty">
            No QA value metrics have been collected yet.
          </EmptyState>
        }
      >
        {() =>
          state.kind === "ready" &&
          state.data.sections.map((section) => (
            <SectionBlock key={section.id} section={correctLegacySection(section)} />
          ))
        }
      </AsyncBoundary>
    </div>
  );
}

/** QA Value dashboard inside its own error boundary, so a render crash stays in this tab. */
export function QaValueDashboardView() {
  return (
    <ErrorBoundary name="QA Value">
      <QaValueDashboardViewInner />
    </ErrorBoundary>
  );
}
