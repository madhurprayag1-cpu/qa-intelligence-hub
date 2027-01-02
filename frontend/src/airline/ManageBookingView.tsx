import { LoadError } from "../components/DataState";
import { HiddenInDemoNotice } from "../components/HiddenInDemo";
import { useReadOnlyDemo, writeActionProps } from "../components/ReadOnlyDemoContext";
import { SectionBanners } from "../components/SectionBanners";
import { formatMoney } from "../format";
import { HEALTH_CHECK_FAILED, useDemoReads } from "../hooks/useDemoReads";
import { AIRLINE_CURRENCY } from "./dates";
import { DemoBookingLabel } from "./DemoBookingLabel";
import type { ManageBookingState } from "./useManageBooking";

interface ManageBookingViewProps {
  manage: ManageBookingState;
  /** Overrides the read-only demo flag from ReadOnlyDemoContext (mainly for tests). */
  readOnlyDemo?: boolean;
}

/** Booking & payment tracker: look up a booking, see its payment audit, cancel it. */
export function ManageBookingView({ manage, readOnlyDemo: readOnlyDemoProp }: ManageBookingViewProps) {
  const readOnlyDemo = useReadOnlyDemo(readOnlyDemoProp);
  // The public demo hides booking records: say so instead of a lookup that always fails.
  const { demoReads, recheck } = useDemoReads(readOnlyDemo);
  // On the public site the tracker looks up the demo bookings made in this browser tab.
  const demoMode = manage.demoMode;
  const lookupHidden = !demoMode && demoReads === "hidden";
  const lookupOff = !demoMode && demoReads !== "allowed";
  const lookupTitle = demoMode
    ? undefined
    : lookupHidden
    ? "Booking records are hidden in the public demo"
    : demoReads === "checking"
    ? "Checking whether booking records are available"
    : undefined;
  const {
    lookupQuery,
    setLookupQuery,
    lookupBooking,
    lookupPayment,
    loading,
    handleLookup,
    handleCancelBooking,
  } = manage;

  return (
    <>
      <SectionBanners error={manage.error} successMsg={manage.successMsg} readOnlyBannerShown={readOnlyDemo} />
        <div className="card fade-in">
          <div className="card-header">
            <div>
              <h2 className="card-title">Booking & Payment Tracker</h2>
              <p className="card-subtitle">
                Inspect persistent booking status, payment records, and audit details.
              </p>
            </div>
          </div>

          {lookupHidden && (
            <HiddenInDemoNotice testId="lookup-hidden">
              This public site does not send booking records to visitors, so a lookup cannot return a result here.
            </HiddenInDemoNotice>
          )}

          {!demoMode && demoReads === "unknown" && (
            <LoadError
              title="Booking lookup unavailable"
              message={HEALTH_CHECK_FAILED}
              onRetry={recheck}
              testId="lookup-check-error"
            />
          )}

          {demoMode && (
            <p data-testid="tracker-demo-note" style={{ fontSize: "13px" }}>
              Demo mode: this tracker finds the demo bookings you made in this browser tab.{" "}
              <button type="button" className="btn btn-secondary" onClick={manage.handleClearDemoBookings} data-testid="clear-demo-bookings-btn">
                Clear demo bookings
              </button>
            </p>
          )}

          <form onSubmit={(e) => void handleLookup(e)} className="lookup-form">
            <div style={{ display: "flex", gap: "12px", maxWidth: "600px" }}>
              <input
                type="text"
                className="form-control"
                placeholder="Enter Booking Reference (e.g. QAH-1A2B) or numeric ID"
                value={lookupQuery}
                onChange={(e) => setLookupQuery(e.target.value)}
                aria-label="Booking reference or numeric ID"
                disabled={lookupOff}
                data-testid="lookup-input"
              />
              <button
                type="submit"
                className="btn btn-primary"
                disabled={loading || lookupOff}
                title={lookupTitle}
                data-testid="lookup-btn"
              >
                {loading ? <span className="spinner" /> : "Lookup"}
              </button>
            </div>
          </form>

          {lookupBooking && (
            <div className="fade-in lookup-result-stack">
              <div className="lookup-result" data-testid="lookup-result">
                {demoMode && <DemoBookingLabel testId="lookup-demo-label" />}
                <div
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "center",
                    marginBottom: "14px",
                  }}
                >
                  <div>
                    <span className="lookup-reference">
                      {lookupBooking.reference}
                    </span>
                    <span
                      className="lookup-status-chip"
                      style={{
                        background:
                          lookupBooking.status === "PAID"
                            ? "var(--success-bg)"
                            : "var(--warning-bg)",
                        color:
                          lookupBooking.status === "PAID"
                            ? "var(--success)"
                            : "var(--warning)",
                        border: `1px solid ${
                          lookupBooking.status === "PAID"
                            ? "var(--success-border)"
                            : "var(--warning-border)"
                        }`,
                      }}
                    >
                      {lookupBooking.status}
                    </span>
                  </div>
                  <span className="lookup-flight-id">
                    Flight ID: {lookupBooking.flight_id}
                  </span>
                </div>

                <div className="receipt-rows receipt-rows--compact">
                  <div className="receipt-row">
                    <span className="receipt-label">Passenger Name</span>
                    <span className="receipt-value">{lookupBooking.passenger_name}</span>
                  </div>
                  <div className="receipt-row">
                    <span className="receipt-label">Passenger Email</span>
                    <span className="receipt-value">{lookupBooking.passenger_email}</span>
                  </div>
                  <div className="receipt-row">
                    <span className="receipt-label">Reserved Seats</span>
                    <span className="receipt-value">{lookupBooking.seats}</span>
                  </div>
                  {lookupBooking.base_fare !== undefined && lookupBooking.base_fare > 0 && (
                    <div className="receipt-row">
                      <span className="receipt-label">Base Airfare</span>
                      <span className="receipt-value">{formatMoney(lookupBooking.base_fare, AIRLINE_CURRENCY)}</span>
                    </div>
                  )}
                  {lookupBooking.ancillary_amount !== undefined && lookupBooking.ancillary_amount > 0 && (
                    <div className="receipt-row">
                      <span className="receipt-label">Ancillaries Total</span>
                      <span className="receipt-value text-accent-hover">
                        +{formatMoney(lookupBooking.ancillary_amount, AIRLINE_CURRENCY)}
                      </span>
                    </div>
                  )}
                  <div className="receipt-row">
                    <span className="receipt-label">Total Amount</span>
                    <span className="receipt-value" data-testid="lookup-total-amount">
                      {formatMoney(lookupBooking.total_amount, AIRLINE_CURRENCY)}
                    </span>
                  </div>
                </div>

                {lookupBooking.ancillaries && (
                  <div className="tracker-ancillaries-card" data-testid="tracker-ancillaries-card">
                    <div
                      style={{
                        fontSize: "13px",
                        fontWeight: 600,
                        color: "var(--primary-hover)",
                        marginBottom: "6px",
                        display: "flex",
                        alignItems: "center",
                        gap: "6px",
                      }}
                    >
                      <span>🧳</span>
                      <span>Itemized Ancillary Services Package</span>
                    </div>
                    <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "6px", fontSize: "13px" }}>
                      <div>Baggage: <strong>{lookupBooking.ancillaries.baggage?.name ?? "Standard"}</strong></div>
                      <div>Seat: <strong>{lookupBooking.ancillaries.seat?.name ?? "Allocated"}</strong></div>
                      <div>Dining: <strong>{lookupBooking.ancillaries.meal?.name ?? "Standard"}</strong></div>
                      <div>Add-on Total: <strong>{formatMoney(lookupBooking.ancillary_amount ?? 0, AIRLINE_CURRENCY)}</strong></div>
                    </div>
                  </div>
                )}

                {lookupPayment ? (
                  <div className="payment-audit-card">
                    <div className="payment-audit-title">
                      💳 Payment Transaction Audit
                    </div>
                    <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "8px", fontSize: "13px" }}>
                      <div>Method: <strong>{lookupPayment.method}</strong></div>
                      <div>Status: <strong>{lookupPayment.status}</strong></div>
                      <div>Auth: <strong>{lookupPayment.authorization_status}</strong></div>
                      <div>3DS: <strong>{lookupPayment.three_ds_status}</strong></div>
                      <div>Txn Ref: <code>{lookupPayment.transaction_reference}</code></div>
                      <div>Prov Ref: <code>{lookupPayment.provider_reference}</code></div>
                    </div>
                  </div>
                ) : (
                  <div className="payment-audit-empty">
                    ℹ️ No payment record yet. Awaiting payment authorization.
                  </div>
                )}

                {lookupBooking.status !== "CANCELLED" && (
                  <div className="lookup-cancel-actions">
                    <button
                      type="button"
                      className="btn btn-danger"
                      onClick={() => void handleCancelBooking()}
                      {...writeActionProps(readOnlyDemo && !demoMode, loading)}
                      data-testid="cancel-booking-btn"
                    >
                      {loading ? <span className="spinner" /> : "❌ Cancel Booking & Request Refund"}
                    </button>
                  </div>
                )}
              </div>
            </div>
          )}
        </div>
    </>
  );
}

export default ManageBookingView;
