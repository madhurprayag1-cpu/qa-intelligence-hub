
/** Architecture overview sub-tab: the platform's QA layers. */
export function QaOverviewTab() {
  return (
    <div className="card fade-in">
      <div className="card-header">
        <div>
          <h2 className="card-title">Connected Quality Engineering Platform</h2>
          <p className="card-subtitle">
            System Architecture mapped from AGENTS.md Section 39
          </p>
        </div>
      </div>

      <div className="qpv-overview-grid">
        <div className="qpv-overview-tile">
          <h3 className="qpv-overview-title-sut">
            1. System Under Test (SUT)
          </h3>
          <p className="qpv-overview-text">
            Synthetic airline reservation & NDC domain with PostgreSQL 18, SQLAlchemy 2.0, Alembic migrations, and multi-method payments.
          </p>
        </div>

        <div className="qpv-overview-tile">
          <h3 className="qpv-overview-title-engine">
            2. QA Engine & Gates
          </h3>
          <p className="qpv-overview-text">
            Test registry with tag filtering, result normalization, and configurable release readiness quality gate metrics.
          </p>
        </div>

        <div className="qpv-overview-tile">
          <h3 className="qpv-overview-title-ai">
            3. AI Engine & RAG
          </h3>
          <p className="qpv-overview-text">
            Replaceable model providers (AIProvider abstraction) ensuring zero vendor lock-in, RAG evaluation metrics, and specialist agents.
          </p>
        </div>

        <div className="qpv-overview-tile">
          <h3 className="qpv-overview-title-cicd">
            4. CI/CD & Automation
          </h3>
          <p className="qpv-overview-text">
            GitHub Actions pipeline with isolated PostgreSQL service container, automated database migrations, synthetic seeding, and regression testing.
          </p>
        </div>
      </div>
    </div>
  );
}
