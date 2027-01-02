import { DomainRouterCard } from "./DomainRouterCard";

/** Architecture overview sub-tab: the platform's QA layers. */
export function QaOverviewTab() {
  return (
    <>
      <div className="card fade-in">
        <div className="card-header">
          <div>
            <h2 className="card-title">Connected Quality Engineering Platform</h2>
            <p className="card-subtitle">
              The four parts of this portfolio platform
            </p>
          </div>
        </div>

        <div className="qpv-overview-grid">
          <div className="qpv-overview-tile">
            <h3 className="qpv-overview-title-sut">
              1. System Under Test (SUT)
            </h3>
            <p className="qpv-overview-text">
              Five synthetic demo apps (airline, healthcare, FinTech, e-commerce, telecom) on FastAPI and PostgreSQL, with Alembic migrations and simulated payments.
            </p>
          </div>

          <div className="qpv-overview-tile">
            <h3 className="qpv-overview-title-engine">
              2. QA Engine & Gates
            </h3>
            <p className="qpv-overview-text">
              Test catalog, stored CI results and configurable quality gate policies.
            </p>
          </div>

          <div className="qpv-overview-tile">
            <h3 className="qpv-overview-title-ai">
              3. AI Engine & RAG
            </h3>
            <p className="qpv-overview-text">
              One provider interface with an offline mock, RAG evaluation metrics and rule-based QA assistants (no LLM).
            </p>
          </div>

          <div className="qpv-overview-tile">
            <h3 className="qpv-overview-title-cicd">
              4. CI/CD & Automation
            </h3>
            <p className="qpv-overview-text">
              GitHub Actions pipeline with a PostgreSQL service container, database migrations, synthetic seed data and regression tests.
            </p>
          </div>
        </div>
      </div>
      <DomainRouterCard />
    </>
  );
}
