import { useEffect, useRef } from "react";
import { AUTHOR_NAME, REPO_URL, TOUR_STEPS } from "./startHere";
import type { TourStepId } from "./startHere";

export interface StartHerePanelProps {
  open: boolean;
  onDismiss: () => void;
  /** Navigates to a tour stop. */
  onTourStep: (step: TourStepId) => void;
  /** The tour stop the user is on now, if any (marked as the current step). */
  currentStep?: TourStepId | null;
  /** Each change to a value above 0 moves keyboard focus to the panel heading. */
  focusRequest?: number;
}

/**
 * "Start here" panel for first-time visitors: what the site is, who built it,
 * a short tour of the main areas and the source code link. The wording only
 * repeats what the README says about the project; it makes no new claims.
 */
export function StartHerePanel({
  open,
  onDismiss,
  onTourStep,
  currentStep = null,
  focusRequest = 0,
}: StartHerePanelProps) {
  const headingRef = useRef<HTMLHeadingElement>(null);

  useEffect(() => {
    if (!open || focusRequest === 0) return;
    const heading = headingRef.current;
    if (!heading) return;
    heading.focus();
    // jsdom has no scrollIntoView.
    if (typeof heading.scrollIntoView === "function") heading.scrollIntoView({ block: "nearest" });
  }, [open, focusRequest]);

  if (!open) return null;

  return (
    <section
      id="intro-panel"
      className="intro-panel fade-in"
      aria-labelledby="intro-panel-title"
      data-testid="intro-panel"
    >
      <div className="intro-panel-header">
        <h2 id="intro-panel-title" className="intro-panel-title" tabIndex={-1} ref={headingRef}>
          Start here
        </h2>
        <button
          type="button"
          className="btn btn-secondary btn-sm"
          onClick={onDismiss}
          aria-label="Dismiss the start here panel"
          data-testid="intro-panel-dismiss"
        >
          Dismiss
        </button>
      </div>
      <p className="intro-panel-text" data-testid="intro-panel-about">
        <strong>QA Intelligence Hub</strong> is a QA portfolio: a portfolio Quality Engineering project, not a
        commercial product. It has five demo domains (Airline, Healthcare, FinTech, E-Commerce and Telecom) that act as
        systems under test, and a QA platform that shows how they are tested. All data here is synthetic.
      </p>
      <p className="intro-panel-text" data-testid="intro-panel-safety-notice">
        Use synthetic test data only. Never enter real personal or payment data.
      </p>
      <p className="intro-panel-text" data-testid="intro-panel-author">
        Built by <strong>{AUTHOR_NAME}</strong>.
      </p>
      <h3 className="intro-panel-subtitle" id="intro-tour-title">
        Quick tour
      </h3>
      <p className="intro-panel-text intro-tour-hint" data-testid="intro-tour-hint">
        Each button opens that part of the app.
      </p>
      <ol className="intro-tour" aria-labelledby="intro-tour-title" data-testid="intro-tour">
        {TOUR_STEPS.map((step) => {
          const current = step.id === currentStep;
          return (
            <li
              key={step.id}
              className={current ? "intro-tour-step current" : "intro-tour-step"}
              data-testid={`intro-tour-step-${step.id}`}
            >
              <div className="intro-tour-row">
                <div className="intro-tour-copy">
                  <span className="intro-tour-title">{step.title}</span>
                  <span className="intro-tour-text">{step.text}</span>
                </div>
                <button
                  type="button"
                  className="btn btn-secondary intro-tour-btn"
                  onClick={() => onTourStep(step.id)}
                  aria-current={current ? "step" : undefined}
                  data-testid={`intro-tour-go-${step.id}`}
                >
                  {step.action}
                </button>
              </div>
            </li>
          );
        })}
      </ol>
      <p className="intro-panel-text">
        Source code, docs and CI evidence:{" "}
        <a href={REPO_URL} target="_blank" rel="noopener noreferrer" data-testid="intro-panel-repo-link">
          GitHub repository (opens in a new tab)
        </a>
      </p>
    </section>
  );
}
