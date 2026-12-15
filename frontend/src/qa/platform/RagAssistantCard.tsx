import type { QaPlatformState } from "../useQaPlatform";
import { citationSource } from "./qaPlatformFormat";

/** RAG policy assistant: asks the knowledge base a question and shows the grounded answer with its citations. */
export function RagAssistantCard({ qa }: { qa: QaPlatformState }) {
  const { aiInfo, handleRunRAG, ragQueryText, setRagQueryText, ragLoading, ragResult } = qa;
  return (
    <div className="card">
      <div className="card-header">
        <div>
          <h2 className="card-title">RAG Airline Policy & Groundedness Assistant</h2>
          <p className="card-subtitle">
            Retrieval-Augmented Generation over airline domain policies with citation tracing and hallucination scoring.
          </p>
        </div>
        <span className="qpv-pill-info">
          Provider: {aiInfo?.provider ?? "Provider-Agnostic"}
        </span>
      </div>

      <form onSubmit={(e) => void handleRunRAG(e)}>
        <div className="qpv-query-row">
          <input
            type="text"
            className="form-control"
            placeholder="Ask a question about airline policy (baggage, refunds, 3DS rules)..."
            value={ragQueryText}
            onChange={(e) => setRagQueryText(e.target.value)}
            data-testid="rag-query-input"
          />
          <button
            type="submit"
            className="btn btn-primary qpv-nowrap"
            disabled={ragLoading}
            data-testid="rag-query-btn"
          >
            {ragLoading ? <span className="spinner" /> : "Query RAG ➔"}
          </button>
        </div>
      </form>

      {ragResult && (
        <div className="rag-result-box fade-in" data-testid="rag-result-box">
          <div className="qpv-row-between-mb10">
            <span className="qpv-result-heading">
              💡 Synthesized Response
            </span>
            <span className="qpv-score">
              Groundedness Score: <strong>{(ragResult.groundedness_score * 100).toFixed(0)}%</strong>
            </span>
          </div>
          <p className="qpv-answer">
            {ragResult.answer}
          </p>
          <div>
            <span className="qpv-label-strong">
              Citations:
            </span>
            <div className="qpv-mt4">
              {ragResult.citations.map((c, i) => (
                <span key={i} className="citation-chip">
                  📄 {citationSource(c.source)} ({c.chunk_id})
                </span>
              ))}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
