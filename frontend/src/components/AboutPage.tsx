import { useEffect, useRef } from "react";
import { AUTHOR_NAME, REPO_URL } from "./startHere";
import type { AboutTarget } from "./aboutPage";

export interface AboutPageProps {
  onGo: (target: AboutTarget) => void;
  onClose: () => void;
  onTour: () => void;
}

const AREAS: readonly { id: AboutTarget; title: string; text: string; action: string }[] = [
  {
    id: "flights",
    title: "Airline demo",
    text: "Search a route such as ATH → SKG and compare flights, seats and prices.",
    action: "Open flight search",
  },
  {
    id: "manage",
    title: "Booking tracker",
    text: "Look up a booking by its reference. Saving is turned off on the public site.",
    action: "Open booking tracker",
  },
  {
    id: "domains",
    title: "Four more domains",
    text: "Healthcare, FinTech, E-Commerce and Telecom, each with its own workflow and test results.",
    action: "Open Healthcare demo",
  },
  {
    id: "qa-overview",
    title: "QA platform: Architecture Overview",
    text: "How the test layers, the QA assistants and the release gate fit together. The other QA pages are in the menus next to it.",
    action: "Open QA overview",
  },
  {
    id: "qa-tests",
    title: "QA platform: Test Explorer & History",
    text: "Stored results of CI test runs: what ran, what passed and how a test changed over time.",
    action: "Open Test Explorer",
  },
  {
    id: "flow",
    title: "The full flow",
    text: "Follow one requirement from the request to the live site.",
    action: "See the full flow",
  },
];

/**
 * The About page: what the project is, how it is built, tested and released,
 * and what each part of the site shows. The facts come from README.md and
 * docs/DEPLOYMENT.md; keep them in step with those files.
 */
export function AboutPage({ onGo, onClose, onTour }: AboutPageProps) {
  const headingRef = useRef<HTMLHeadingElement>(null);

  useEffect(() => {
    headingRef.current?.focus();
    if (typeof window.scrollTo === "function") {
      try {
        window.scrollTo({ top: 0 });
      } catch {
        // jsdom does not implement scrollTo.
      }
    }
  }, []);

  return (
    <section className="about-page fade-in" aria-labelledby="about-title" data-testid="about-page">
      <div className="about-header">
        <h2 id="about-title" tabIndex={-1} ref={headingRef}>
          About QA Intelligence Hub
        </h2>
        <button type="button" className="btn btn-secondary btn-sm" onClick={onClose} data-testid="about-close">
          Back to the demo
        </button>
      </div>

      <p className="about-notice" data-testid="about-sample-data">
        This is a demo with sample data, so please don&apos;t enter real personal details. Demo bookings stay in your own browser and aren&apos;t saved on our server.
      </p>

      <h3>What it is</h3>
      <p>
        A quality engineering portfolio by <strong>{AUTHOR_NAME}</strong>. Five synthetic business domains (airline,
        healthcare, fintech, e-commerce and telecom) act as the systems under test. A QA platform shows how they are
        tested, gated and released. All data is made up. The public site is read-only.
      </p>

      <h3>How it is built</h3>
      <ul>
        <li>The screen you see is a React 19 and TypeScript app built with Vite.</li>
        <li>
          The API is FastAPI, running as a serverless function on the same Vercel project and address as the screen.
        </li>
        <li>Data is in a Neon PostgreSQL database. Changes to its structure go through versioned Alembic migrations.</li>
        <li>
          AI features sit behind one provider layer. The public site uses an offline demo model, so its answers do not
          come from a live LLM.
        </li>
      </ul>

      <h3>How a change is tested</h3>
      <ul>
        <li>
          Every pull request runs Pytest layers (unit, API, contract, database, security, performance and more),
          Playwright browser tests and Vitest component tests.
        </li>
        <li>Security checks include code scanning (CodeQL), a web scan of a test copy of the API and supply-chain checks.</li>
        <li>A skipped or missing test counts as not passed.</li>
        <li>
          Each CI run stores its results. Test Explorer & History shows them, with a test&apos;s history across runs.
        </li>
      </ul>

      <h3>How a release works</h3>
      <ul>
        <li>A merge to main does not change the live site. A separate release step does.</li>
        <li>
          It promotes one exact commit, only when all required checks passed on that commit and a rollback rehearsal
          passed on a test copy.
        </li>
        <li>Database migrations run only inside that release step, never during a build.</li>
        <li>After promotion a smoke test checks the live site. If it fails, the release stops and is rolled back.</li>
        <li>
          Going from a requirement to the live site with no person in between is the goal. Today a person approves
          merges and releases.
        </li>
      </ul>

      <h3>What each part of the site shows</h3>
      <ul className="about-areas" data-testid="about-areas">
        {AREAS.map((area) => (
          <li key={area.id} className="about-area">
            <div className="about-area-copy">
              <span className="about-area-title">{area.title}</span>
              <span className="about-area-text">{area.text}</span>
            </div>
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => onGo(area.id)}
              data-testid={`about-go-${area.id}`}
            >
              {area.action}
            </button>
          </li>
        ))}
      </ul>

      <h3>Real and simulated</h3>
      <p>
        Tests, CI results, the database and the release steps are real. Payments, 3-D Secure and identity checks are
        simulated, and the Test Runner and Quality Gate Simulation tabs show example results.
      </p>

      <p>
        Source code and documents:{" "}
        <a href={REPO_URL} target="_blank" rel="noopener noreferrer" data-testid="about-repo-link">
          GitHub repository (opens in a new tab)
        </a>
        . <button type="button" className="footer-link-btn" onClick={onTour} data-testid="about-tour">
          Take the quick tour
        </button>
      </p>
    </section>
  );
}
