import type { QaPlatformState } from "../useQaPlatform";

/** Capability catalog filters: domain, layer, priority and text search. */
export function CatalogFilters({ qa }: { qa: QaPlatformState }) {
  const {
    catalogDomainFilter,
    setCatalogDomainFilter,
    loadCatalogData,
    catalogLayerFilter,
    catalogPriorityFilter,
    catalogSearchFilter,
    setCatalogLayerFilter,
    setCatalogPriorityFilter,
    setCatalogSearchFilter,
  } = qa;
  return (
    <div className="qpv-filter-bar">
      <div>
        <label htmlFor="catalog-domain-filter" className="qpv-filter-label">
          Domain Pack:
        </label>
        <select
          id="catalog-domain-filter"
          className="form-control"
          value={catalogDomainFilter}
          onChange={(e) => {
            setCatalogDomainFilter(e.target.value);
            void loadCatalogData(1, e.target.value, catalogLayerFilter, catalogPriorityFilter, catalogSearchFilter);
          }}
        >
          <option value="all">All Domains (5 Packs + Core)</option>
          <option value="airline">Airline (NDC / Reservation)</option>
          <option value="healthcare">Healthcare (HL7 / FHIR)</option>
          <option value="fintech">FinTech (ISO20022 / Payments)</option>
          <option value="ecommerce">E-Commerce (Orders / Inventory)</option>
          <option value="telecom">Telecom (CDR / SIM)</option>
          <option value="platform">Platform Core Infrastructure</option>
        </select>
      </div>

      <div>
        <label htmlFor="catalog-layer-filter" className="qpv-filter-label">
          Architecture Layer:
        </label>
        <select
          id="catalog-layer-filter"
          className="form-control"
          value={catalogLayerFilter}
          onChange={(e) => {
            setCatalogLayerFilter(e.target.value);
            void loadCatalogData(1, catalogDomainFilter, e.target.value, catalogPriorityFilter, catalogSearchFilter);
          }}
        >
          <option value="all">All 11 Architecture Layers</option>
          <option value="API">API (Integration Routes)</option>
          <option value="UNIT">UNIT (Components & Gates)</option>
          <option value="UI_E2E">UI_E2E (Playwright Browsers)</option>
          <option value="AI_RAG">AI_RAG (10D Evaluator & Vector)</option>
          <option value="SECURITY">SECURITY (AppSec Probes)</option>
          <option value="AGENTS">AGENTS (Specialist Evaluators)</option>
          <option value="DATABASE">DATABASE (Data Invariants)</option>
          <option value="DOMAIN_PACK">DOMAIN_PACK (Industry Suites)</option>
          <option value="REGRESSION">REGRESSION (Diff Impact)</option>
          <option value="CONTRACT">CONTRACT (OpenAPI Schemas)</option>
          <option value="PERFORMANCE">PERFORMANCE (SLA Benchmarks)</option>
        </select>
      </div>

      <div>
        <label htmlFor="catalog-priority-filter" className="qpv-filter-label">
          Priority:
        </label>
        <select
          id="catalog-priority-filter"
          className="form-control"
          value={catalogPriorityFilter}
          onChange={(e) => {
            setCatalogPriorityFilter(e.target.value);
            void loadCatalogData(1, catalogDomainFilter, catalogLayerFilter, e.target.value, catalogSearchFilter);
          }}
        >
          <option value="all">All Priorities</option>
          <option value="CRITICAL">CRITICAL</option>
          <option value="HIGH">HIGH</option>
        </select>
      </div>

      <div>
        <label htmlFor="catalog-search-filter" className="qpv-filter-label">
          Keyword Search:
        </label>
        <input
          id="catalog-search-filter"
          type="text"
          className="form-control"
          placeholder="Search ID, feature, test..."
          value={catalogSearchFilter}
          onChange={(e) => setCatalogSearchFilter(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              void loadCatalogData(1, catalogDomainFilter, catalogLayerFilter, catalogPriorityFilter, catalogSearchFilter);
            }
          }}
        />
      </div>

      <button
        type="button"
        className="btn btn-secondary qpv-btn-filter"
        onClick={() => void loadCatalogData(1, catalogDomainFilter, catalogLayerFilter, catalogPriorityFilter, catalogSearchFilter)}
      >
        Filter
      </button>
    </div>
  );
}
