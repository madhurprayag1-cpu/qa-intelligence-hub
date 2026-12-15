import { writeActionProps } from "../../components/ReadOnlyDemoContext";
import type { QaPlatformState } from "../useQaPlatform";

/** Load and stress benchmark launcher with its telemetry (staff only). */
export function StressBenchmarkCard({ qa, readOnlyDemo }: { qa: QaPlatformState; readOnlyDemo: boolean }) {
  const {
    setStressEndpoint,
    handleRunStressTest,
    stressEndpoint,
    stressConcurrency,
    setStressConcurrency,
    stressTotalRequests,
    setStressTotalRequests,
    stressLoading,
    stressResult,
  } = qa;
  return (
    <div className="card">
      <div className="card-header">
        <div>
          <h2 className="card-title">🚀 High-Concurrency Load & Stress Benchmark</h2>
          <p className="card-subtitle">
            Simulates concurrent virtual users (VUs) against live API endpoints, collecting throughput (RPS), p50/p90/p95/p99 latency, and error distributions.
          </p>
        </div>
        <div className="qpv-row-8">
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => setStressEndpoint("/search/flights?origin=ATH&destination=SKG")}
          >
            Target: /search/flights
          </button>
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => setStressEndpoint("/bookings/ancillaries/catalog")}
          >
            Target: /ancillaries/catalog
          </button>
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => setStressEndpoint("/health")}
          >
            Target: /health
          </button>
        </div>
      </div>

      <form onSubmit={(e) => void handleRunStressTest(e)}>
        <div className="qpv-stress-form-grid">
          <div className="form-group">
            <label className="form-label" htmlFor="stress-endpoint">
              Target Endpoint Route
            </label>
            <input
              id="stress-endpoint"
              className="form-control"
              value={stressEndpoint}
              onChange={(e) => setStressEndpoint(e.target.value)}
              data-testid="stress-endpoint-input"
              required
            />
          </div>
          <div className="form-group">
            <label className="form-label" htmlFor="stress-concurrency">
              Virtual Users (Concurrency)
            </label>
            <select
              id="stress-concurrency"
              className="form-control"
              value={stressConcurrency}
              onChange={(e) => setStressConcurrency(Number(e.target.value))}
              data-testid="stress-concurrency-select"
            >
              <option value={4}>4 Concurrent VUs</option>
              <option value={8}>8 Concurrent VUs</option>
              <option value={16}>16 Concurrent VUs</option>
              <option value={24}>24 Concurrent VUs</option>
            </select>
          </div>
          <div className="form-group">
            <label className="form-label" htmlFor="stress-requests">
              Total Requests
            </label>
            <select
              id="stress-requests"
              className="form-control"
              value={stressTotalRequests}
              onChange={(e) => setStressTotalRequests(Number(e.target.value))}
              data-testid="stress-requests-select"
            >
              <option value={20}>20 Total Requests</option>
              <option value={40}>40 Total Requests</option>
              <option value={80}>80 Total Requests</option>
            </select>
          </div>
        </div>

        <button
          type="submit"
          className="btn btn-primary"
          {...writeActionProps(readOnlyDemo, stressLoading)}
          data-testid="run-stress-btn"
        >
          {stressLoading ? <span className="spinner" /> : "⚡ Launch High-Concurrency Stress Test"}
        </button>
      </form>

      {/* Stress Benchmark Telemetry Grid */}
      {stressResult && (
        <div
          className="rag-result-box fade-in qpv-stress-result"
          data-testid="stress-result-box"
        >
          <div className="qpv-stress-metrics">
            <div className="qpv-stress-metric">
              <div className="qpv-caption-muted">THROUGHPUT</div>
              <div className="qpv-metric-value-success">
                {stressResult.requests_per_second} <span className="qpv-metric-unit">req/s</span>
              </div>
            </div>
            <div className="qpv-stress-metric">
              <div className="qpv-caption-muted">p95 LATENCY</div>
              <div className={`qpv-metric-value ${stressResult.p95_latency_ms < 250 ? "qpv-text-success" : "qpv-text-danger"}`}>
                {stressResult.p95_latency_ms} <span className="qpv-metric-unit">ms</span>
              </div>
            </div>
            <div className="qpv-stress-metric">
              <div className="qpv-caption-muted">SUCCESS RATE</div>
              <div className="qpv-metric-value-success">
                {((stressResult.successful_requests / stressResult.total_requests) * 100).toFixed(0)}%
              </div>
            </div>
            <div className="qpv-stress-metric">
              <div className="qpv-caption-muted">TOTAL DURATION</div>
              <div className="qpv-metric-value-info">
                {stressResult.duration_seconds}s
              </div>
            </div>
          </div>

          <div className="qpv-scroll-x">
            <table className="qpv-table">
              <thead>
                <tr className="qpv-table-head-row">
                  <th className="qpv-cell-sm">Min</th>
                  <th className="qpv-cell-sm">p50 (Median)</th>
                  <th className="qpv-cell-sm">p90</th>
                  <th className="qpv-cell-sm">p95 (SLA)</th>
                  <th className="qpv-cell-sm">p99</th>
                  <th className="qpv-cell-sm">Max</th>
                  <th className="qpv-cell-sm">Average</th>
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td className="qpv-cell-sm">{stressResult.min_latency_ms}ms</td>
                  <td className="qpv-cell-sm-strong">{stressResult.p50_latency_ms}ms</td>
                  <td className="qpv-cell-sm">{stressResult.p90_latency_ms}ms</td>
                  <td className="qpv-cell-sm-sla">{stressResult.p95_latency_ms}ms</td>
                  <td className="qpv-cell-sm">{stressResult.p99_latency_ms}ms</td>
                  <td className="qpv-cell-sm">{stressResult.max_latency_ms}ms</td>
                  <td className="qpv-cell-sm">{stressResult.avg_latency_ms}ms</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}
