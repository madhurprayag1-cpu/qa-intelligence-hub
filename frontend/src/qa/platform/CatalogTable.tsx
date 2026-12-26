import { LoadError } from "../../components/DataState";
import type { QaPlatformState } from "../useQaPlatform";

/** Capability catalog table for the current page. */
export function CatalogTable({ qa }: { qa: QaPlatformState }) {
  const { catalogItems, catalogLoading, catalogFailed, catalogPage, loadCatalogData } = qa;
  if (catalogFailed) {
    return (
      <LoadError
        title="Test catalog unavailable"
        message="The catalog could not be loaded. This is an outage, not an empty result."
        testId="catalog-error"
        onRetry={() => void loadCatalogData(catalogPage)}
      />
    );
  }
  return (
    // On a phone the table scrolls sideways and holds nothing focusable, so the box itself takes the focus.
    // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
    <div className="qpv-catalog-table-wrap" role="region" aria-label="Test catalog entries" tabIndex={0}>
      <table className="qpv-table">
        <thead>
          <tr className="qpv-table-head-row">
            <th className="qpv-cell-catalog">Capability ID</th>
            <th className="qpv-cell-catalog">Domain</th>
            <th className="qpv-cell-catalog">Layer</th>
            <th className="qpv-cell-catalog">Feature</th>
            <th className="qpv-cell-catalog">Priority</th>
            <th className="qpv-cell-catalog">Source Test Specification</th>
            <th className="qpv-cell-catalog">Status</th>
          </tr>
        </thead>
        <tbody>
          {catalogItems.length > 0 ? (
            catalogItems.map((item) => (
              <tr key={item.id} className="qpv-table-row">
                <td className="qpv-cell-catalog-id">
                  {item.id}
                </td>
                <td className="qpv-cell-catalog">
                  <span className="badge badge-info qpv-badge-domain">
                    {item.domain}
                  </span>
                </td>
                <td className="qpv-cell-catalog">
                  <span className="badge badge-warning qpv-badge-10">
                    {item.layer}
                  </span>
                </td>
                <td className="qpv-cell-catalog-strong">{item.feature}</td>
                <td className="qpv-cell-catalog">
                  <span className={`qpv-chip-priority ${item.priority === "CRITICAL" ? "qpv-chip-priority--critical" : "qpv-chip-priority--high"}`}>
                    {item.priority}
                  </span>
                </td>
                <td className="qpv-cell-catalog-source">
                  <code className="qpv-source-test">{item.source_test}</code>
                </td>
                <td className="qpv-cell-catalog">
                  <span className={`badge ${item.current_status === "VERIFIED" ? "badge-success" : "badge-warning"} qpv-badge-10`}>
                    {item.current_status || "unavailable"}
                  </span>
                </td>
              </tr>
            ))
          ) : (
            <tr>
              <td colSpan={7} className="qpv-cell-empty">
                {catalogLoading ? "Loading capabilities..." : "No capabilities matched current filter criteria."}
              </td>
            </tr>
          )}
        </tbody>
      </table>
    </div>
  );
}
