import { useState } from "react";

export const INTRO_DISMISSED_KEY = "qa_hub_intro_dismissed";
export const REPO_URL = "https://github.com/madhurprayag1-cpu/qa-intelligence-hub";

function readDismissed(): boolean {
  try {
    return window.localStorage.getItem(INTRO_DISMISSED_KEY) === "1";
  } catch {
    return false;
  }
}

/**
 * Short "start here" note for first-time visitors. The wording only repeats
 * what the README says about the project; it makes no new claims.
 */
export function StartHerePanel() {
  const [dismissed, setDismissed] = useState<boolean>(readDismissed);

  if (dismissed) return null;

  const dismiss = () => {
    setDismissed(true);
    try {
      window.localStorage.setItem(INTRO_DISMISSED_KEY, "1");
    } catch {
      // Storage can be blocked; the panel still hides for this visit.
    }
  };

  return (
    <section className="intro-panel fade-in" aria-labelledby="intro-panel-title" data-testid="intro-panel">
      <div className="intro-panel-header">
        <h2 id="intro-panel-title" className="intro-panel-title">
          Start here
        </h2>
        <button
          type="button"
          className="btn btn-secondary btn-sm"
          onClick={dismiss}
          aria-label="Dismiss the start here panel"
          data-testid="intro-panel-dismiss"
        >
          Dismiss
        </button>
      </div>
      <p className="intro-panel-text">
        QA Intelligence Hub is a portfolio Quality Engineering project, not a commercial product. It has five demo
        domains (Airline, Healthcare, FinTech, E-Commerce and Telecom) that act as systems under test, and a quality
        dashboard. All data here is synthetic.
      </p>
      <ol className="intro-panel-steps">
        <li>Search flights in the Airline domain below.</li>
        <li>Switch domains with the Domain SUT bar above.</li>
        <li>
          Open <strong>QA Architecture &amp; Quality Gates</strong>, then Test Explorer, to see stored CI test results.
        </li>
      </ol>
      <p className="intro-panel-text">
        Source code and docs:{" "}
        <a href={REPO_URL} target="_blank" rel="noreferrer" data-testid="intro-panel-repo-link">
          GitHub repository
        </a>
      </p>
    </section>
  );
}
