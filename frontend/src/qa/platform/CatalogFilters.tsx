import type { QaPlatformState } from "../useQaPlatform";
import { layerCount } from "./qaPlatformFormat";

/** Words for the layers the catalog can hold; a layer without an entry here shows its own name. */
const LAYER_LABELS: Record<string, string> = {
  API: "API (Integration Routes)",
  UNIT: "UNIT (Components & Gates)",
  UI_E2E: "UI_E2E (Playwright Browsers)",
  AI_RAG: "AI_RAG (RAG & Vector Tests)",
  SECURITY: "SECURITY (AppSec Checks)",
  AGENTS: "AGENTS (Rule-based Assistants)",
  DATABASE: "DATABASE (Data Invariants)",
  DOMAIN_PACK: "DOMAIN_PACK (Domain Suites)",
  REGRESSION: "REGRESSION (Diff Impact)",
  CONTRACT: "CONTRACT (OpenAPI Schemas)",
  PERFORMANCE: "PERFORMANCE (In-process Benchmarks)",
  CORE: "CORE (Shared Checks)",
};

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
    catalogSummary,
  } = qa;
  const layers = layerCount(catalogSummary);
  const layerIds = layers ? Object.keys(catalogSummary?.by_layer ?? {}) : Object.keys(LAYER_LABELS);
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
          <option value="all">All Domains</option>
          <option value="airline">Airline (Reservations)</option>
          <option value="healthcare">Healthcare (FHIR-inspired)</option>
          <option value="fintech">FinTech (Payments)</option>
          <option value="ecommerce">E-Commerce (Orders / Inventory)</option>
          <option value="telecom">Telecom (CDR / SIM)</option>
          <option value="platform">Platform (Shared Code)</option>
        </select>
      </div>

      <div>
        <label htmlFor="catalog-layer-filter" className="qpv-filter-label">
          Test Layer:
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
          <option value="all">{layers ? `All ${layers} Layers` : "All Layers"}</option>
          {layerIds.map((id) => (
            <option key={id} value={id}>
              {LAYER_LABELS[id] ?? id}
            </option>
          ))}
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
