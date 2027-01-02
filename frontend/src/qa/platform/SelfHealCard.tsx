import type { QaPlatformState } from "../useQaPlatform";
import { scoreText, suggestedLocator } from "./qaPlatformFormat";

/** Page snapshot of the two XPath presets: one search button. */
const SEARCH_FORM = `<div class="search-form-container">\n  <form>\n    <div class="row"><input type="text" value="ATH" /></div>\n    <div class="actions">\n      <button type="submit" data-testid="search-flights-btn" class="btn btn-primary btn-lg">Search Flights</button>\n    </div>\n  </form>\n</div>`;

/** Rule-based locator suggestion for a broken selector. A person reviews and applies it. */
export function SelfHealCard({ qa }: { qa: QaPlatformState }) {
  const {
    setHealBrokenSelector,
    setHealDomSnippet,
    setHealAction,
    handleRunSelfHeal,
    healBrokenSelector,
    healAction,
    healDomSnippet,
    healLoading,
    healResult,
  } = qa;
  const suggestion = healResult && suggestedLocator(healResult);
  return (
    <div className="card">
      <div className="card-header">
        <div>
          <h2 className="card-title">🩺 Rule-based Locator Suggestion</h2>
          <p className="card-subtitle">
            Reads the pasted HTML with fixed rules (no LLM) and suggests a Playwright locator. A person reviews and applies it.
          </p>
        </div>
        <div className="qpv-wrap-row-8">
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => {
              setHealBrokenSelector("//form/div[3]/button[contains(., 'Search')]");
              setHealDomSnippet(SEARCH_FORM);
              setHealAction("click");
            }}
          >
            Preset: XPath with Button Text
          </button>
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => {
              setHealBrokenSelector("//div[2]/form/div[3]/button[1]");
              setHealDomSnippet(SEARCH_FORM);
              setHealAction("click");
            }}
          >
            Preset: Position-only XPath
          </button>
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => {
              setHealBrokenSelector(".legacy-btn-v2024.btn-active");
              setHealDomSnippet(`<div class="payment-modal">\n  <button class="legacy-btn-v2024 active" data-testid="confirm-booking-btn">\n    Confirm & Pay\n  </button>\n</div>`);
              setHealAction("click");
            }}
          >
            Preset: Broken CSS Class
          </button>
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => {
              setHealBrokenSelector("#origin-dynamic-12345");
              setHealDomSnippet(`<div class="input-field">\n  <input id="origin-dynamic-12345" type="text" placeholder="Origin Airport (e.g. ATH)" />\n</div>`);
              setHealAction("fill('ATH')");
            }}
          >
            Preset: Dynamic ID
          </button>
        </div>
      </div>

      <form onSubmit={(e) => void handleRunSelfHeal(e)}>
        <div className="qpv-heal-form-grid">
          <div className="form-group">
            <label className="form-label" htmlFor="heal-broken-sel">
              Broken Locator / Failed Selector
            </label>
            <input
              id="heal-broken-sel"
              className="form-control"
              value={healBrokenSelector}
              onChange={(e) => setHealBrokenSelector(e.target.value)}
              placeholder="e.g. //div[2]/button[1] or .css-1a2b"
              data-testid="heal-broken-input"
              required
            />
          </div>
          <div className="form-group">
            <label className="form-label" htmlFor="heal-action">
              Target Action
            </label>
            <select
              id="heal-action"
              className="form-control"
              value={healAction}
              onChange={(e) => setHealAction(e.target.value)}
              data-testid="heal-action-select"
            >
              <option value="click">click()</option>
              <option value="fill('ATH')">fill(text)</option>
              <option value="check()">check()</option>
              <option value="isVisible()">isVisible()</option>
            </select>
          </div>
        </div>

        <div className="form-group qpv-mb16">
          <label className="form-label" htmlFor="heal-dom-snippet">
            Target HTML / DOM Snippet (from Failure Trace or Page Snapshot)
          </label>
          <textarea
            id="heal-dom-snippet"
            className="form-control qpv-mono-input-alt"
            rows={5}
            value={healDomSnippet}
            onChange={(e) => setHealDomSnippet(e.target.value)}
            data-testid="heal-dom-input"
            required
          />
        </div>

        <button
          type="submit"
          className="btn btn-primary"
          disabled={healLoading}
          data-testid="heal-selector-btn"
        >
          {healLoading ? <span className="spinner" role="img" aria-label="Loading" /> : "🩺 Suggest a Locator"}
        </button>
      </form>

      {/* Suggestion result */}
      {healResult && (
        <div
          className={`rag-result-box fade-in qpv-heal-result ${suggestion ? "qpv-border-success" : "qpv-border-warning"}`}
          data-testid="heal-result-box"
        >
          {suggestion ? (
            <>
              <div className="qpv-row-between-mb14">
                <span className="qpv-result-title">
                  Suggested locator:{" "}
                  <code className="qpv-healed-selector">{suggestion}</code>
                </span>
                <div className="qpv-row-8">
                  <span className="qpv-chip-confidence">
                    Rule score: {scoreText(healResult.confidence_score)}
                  </span>
                  <span className="qpv-chip-resilience">
                    Rule rating: {healResult.resilience_rating}
                  </span>
                </div>
              </div>

              {healResult.code_replacement && (
                <div className="qpv-mb12">
                  <div className="qpv-overline">
                    Suggested Playwright Code (review before use)
                  </div>
                  <pre className="qpv-code-replacement" data-testid="heal-code">
                    {healResult.code_replacement}
                  </pre>
                </div>
              )}
            </>
          ) : (
            <p role="status" className="qpv-heal-review" data-testid="heal-needs-review">
              <strong>Needs review.</strong> No locator suggested.
            </p>
          )}

          <div className="qpv-heal-detail-grid">
            <div className="qpv-heal-detail">
              <strong className="qpv-text-danger">Failure Diagnosis:</strong>
              <p className="qpv-heal-detail-text">{healResult.diagnosis}</p>
            </div>
            <div className="qpv-heal-detail">
              <strong className="qpv-text-info">{suggestion ? "Why This Locator:" : "Why No Locator:"}</strong>
              <p className="qpv-heal-detail-text">{healResult.justification}</p>
            </div>
          </div>

          {healResult.alternatives.length > 0 && (
            <div>
              <div className="qpv-overline">
                {suggestion ? "Other Candidates" : "Found in the HTML, Not Suggested"}
              </div>
              <div className="qpv-alternatives">
                {healResult.alternatives.map((alt, idx) => (
                  <code key={idx} className="qpv-alternative">
                    {alt}
                  </code>
                ))}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
