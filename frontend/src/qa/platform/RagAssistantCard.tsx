import type { QaPlatformState } from "../useQaPlatform";
import { answerSource, citationSource, scoreText } from "./qaPlatformFormat";

/** RAG policy assistant: asks the knowledge base a question and shows the grounded answer with its citations. */
export function RagAssistantCard({ qa }: { qa: QaPlatformState }) {
  const { aiInfo, handleRunRAG, ragQueryText, setRagQueryText, ragLoading, ragResult } = qa;
  return (
    <div className="card">
      <div className="card-header">
        <div>
          <h2 className="card-title">RAG Policy Assistant</h2>
          <p className="card-subtitle">
            Retrieves synthetic airline policy text and answers from it, with citations and a groundedness score.
          </p>
        </div>
        <span className="qpv-pill-info">
          Provider: {aiInfo?.provider ?? "unavailable"}
        </span>
      </div>

      <form onSubmit={(e) => void handleRunRAG(e)}>
        <div className="qpv-query-row">
          <input
            type="text"
            className="form-control"
            placeholder="Ask a question about airline policy (baggage, refunds)..."
            value={ragQueryText}
            onChange={(e) => setRagQueryText(e.target.value)}
            data-testid="rag-query-input"
            aria-label="Ask a policy question"
          />
          <button
            type="submit"
            className="btn btn-primary qpv-nowrap"
            disabled={ragLoading}
            data-testid="rag-query-btn"
          >
            {ragLoading ? <span className="spinner" role="img" aria-label="Loading" /> : "Query RAG ➔"}
          </button>
        </div>
      </form>

      {ragResult && (
        <div className="rag-result-box fade-in" data-testid="rag-result-box">
          <div className="qpv-row-between-mb10">
            <span className="qpv-result-heading" data-testid="rag-answer-source">
              💡 {answerSource(ragResult.provider)}
            </span>
            <span className="qpv-score">
              Groundedness Score: <strong>{scoreText(ragResult.groundedness_score)}</strong>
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
