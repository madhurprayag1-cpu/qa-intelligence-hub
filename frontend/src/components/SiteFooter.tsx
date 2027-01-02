import { REPO_URL } from "./startHere";

const FEEDBACK_URL = `${REPO_URL}/issues/new`;

export interface SiteFooterProps {
  onOpenAbout: () => void;
  healthLabel: string;
  healthOnline: boolean;
  aiLabel: string;
  aiOnline: boolean;
  aiTitle: string;
}

/** Terms a visitor meets on the pages, in plain words. */
const TERMS: readonly { term: string; meaning: string }[] = [
  {
    term: "System under test",
    meaning: "The demo app that the tests run against: airline, healthcare, fintech, e-commerce or telecom.",
  },
  {
    term: "Rule-based QA assistants",
    meaning: "The five QA assistants (for example root cause analysis) follow fixed rules. They do not call an LLM.",
  },
  { term: "RAG", meaning: "Retrieval-augmented generation: find matching policy text first, then answer from it." },
  { term: "NDC", meaning: "New Distribution Capability: an airline industry standard for selling flights and extras." },
  {
    term: "3DS",
    meaning: "3-D Secure: the extra check a bank asks for when a card pays online. Here it is simulated.",
  },
  { term: "FHIR", meaning: "Fast Healthcare Interoperability Resources: the HL7 format for health records." },
  {
    term: "BSS, CDR, CPNI",
    meaning:
      "Telecom terms: business support systems (plans and billing), call detail record (one call or data session), and customer proprietary network information (private usage data).",
  },
  {
    term: "FSM",
    meaning:
      "Finite state machine: a fixed list of allowed status changes. The shop and telecom demos use one to decide which status an order or a phone line can move to next.",
  },
  {
    term: "pain.001.001.09",
    meaning: "The ISO 20022 message type a bank customer sends to start a credit transfer (a payment instruction).",
  },
  {
    term: "Synthetic data",
    meaning: "All names, accounts, patients and payments here are made up. Never enter real personal details.",
  },
];

export function SiteFooter({ onOpenAbout, healthLabel, healthOnline, aiLabel, aiOnline, aiTitle }: SiteFooterProps) {
  return (
    <footer className="app-footer" data-testid="app-footer">
      <p>QA Intelligence Hub: Production-Oriented Quality Engineering & Architecture Portfolio</p>
      <p className="footer-links">
        <button type="button" className="footer-link-btn" data-testid="about-open" onClick={onOpenAbout}>
          About
        </button>
        {" · "}
        <a href={REPO_URL} target="_blank" rel="noopener noreferrer" data-testid="footer-github-link">
          Source code on GitHub
        </a>
        {" · "}
        <a href={FEEDBACK_URL} target="_blank" rel="noopener noreferrer" data-testid="footer-feedback-link">
          Send feedback
        </a>
      </p>
      {/* Not shown to visitors. Browser tests wait on these to know the backend and the AI status have answered. */}
      <p className="visually-hidden" aria-hidden="true">
        <span data-testid="health-status-pill">
          <span className={`status-dot ${healthOnline ? "online" : "offline"}`} />
          <span>{healthLabel}</span>
        </span>
        <span data-testid="ai-provider-pill" title={aiTitle}>
          <span className={`status-dot ${aiOnline ? "online status-dot-ai" : ""}`} />
          <span>{aiLabel}</span>
        </span>
      </p>
      <details className="footer-glossary" data-testid="footer-glossary">
        <summary>Terms used on this site</summary>
        <dl>
          {TERMS.map(({ term, meaning }) => (
            <div key={term} className="footer-term">
              <dt>{term}</dt>
              <dd>{meaning}</dd>
            </div>
          ))}
        </dl>
      </details>
      <p className="footer-legal">
        <a href="/THIRD_PARTY_NOTICES.txt" data-testid="footer-notices-link">
          Open source licence notices
        </a>
      </p>
    </footer>
  );
}
