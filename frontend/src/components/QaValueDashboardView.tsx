import { useEffect, useState } from "react";
import { fetchQaValueMetrics } from "../api";
import type { QaValueMetric, QaValueMetrics, QaValueSection } from "../types";

/**
 * QA Value dashboard: renders the CI-generated qa-value-metrics.json
 * (schema_version 1) generically. Sections and metrics come only from the
 * file, so new metrics need no frontend change.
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

// Only https links are rendered, so a bad file cannot inject a javascript: URL.
function safeHttpsUrl(url: string | null): string | null {
  return url && url.startsWith("https://") ? url : null;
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
  return (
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
  );
}

export function QaValueDashboardView() {
  const [state, setState] = useState<LoadState>({ kind: "loading" });

  useEffect(() => {
    let ignore = false;
    fetchQaValueMetrics()
      .then((data) => {
        if (!ignore) setState({ kind: "ready", data });
      })
      .catch((err: unknown) => {
        if (!ignore) {
          setState({ kind: "error", message: err instanceof Error ? err.message : "Failed to load QA value metrics" });
        }
      });
    return () => {
      ignore = true;
    };
  }, []);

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

      {state.kind === "loading" && (
        <p className="stat-detail" role="status" data-testid="qa-value-loading">
          Loading QA value metrics…
        </p>
      )}

      {state.kind === "error" && (
        <div className="alert alert-danger" role="alert" data-testid="qa-value-error">
          {state.message}
        </div>
      )}

      {state.kind === "ready" && state.data.sections.length === 0 && (
        <p className="stat-detail" data-testid="qa-value-empty">
          No QA value metrics have been collected yet.
        </p>
      )}

      {state.kind === "ready" &&
        state.data.sections.map((section) => <SectionBlock key={section.id} section={section} />)}
    </div>
  );
}
