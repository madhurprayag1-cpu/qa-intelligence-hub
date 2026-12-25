import type { QaPlatformState } from "../useQaPlatform";

/** Capability catalog paging controls. */
export function CatalogPagination({ qa }: { qa: QaPlatformState }) {
  const { catalogPage, catalogTotalPages, catalogTotal, catalogLoading, catalogFailed, loadCatalogData } = qa;
  if (catalogFailed) return null;
  return (
    <div className="qpv-pagination">
      <span className="qpv-text-sm-secondary">
        Showing Page <strong>{catalogPage}</strong> of <strong>{catalogTotalPages}</strong> ({catalogTotal ?? "unavailable"} entries)
      </span>
      <div className="qpv-row-8">
        <button
          type="button"
          className="btn btn-secondary qpv-btn-page"
          disabled={catalogPage <= 1 || catalogLoading}
          onClick={() => void loadCatalogData(catalogPage - 1)}
        >
          ◀ Previous
        </button>
        <button
          type="button"
          className="btn btn-secondary qpv-btn-page"
          disabled={catalogPage >= catalogTotalPages || catalogLoading}
          onClick={() => void loadCatalogData(catalogPage + 1)}
        >
          Next ▶
        </button>
      </div>
    </div>
  );
}
