import { LoadError } from "../components/DataState";
import { useReadOnlyDemo, writeActionProps } from "../components/ReadOnlyDemoContext";
import { SectionBanners } from "../components/SectionBanners";
import { onActivationKey } from "../utils/keyboard";
import { formatMoney, formatTime } from "../format";
import { AIRLINE_CURRENCY, formatLocalDateOffset, formatLocalDateYearsAhead } from "./dates";
import { DemoBookingLabel } from "./DemoBookingLabel";
import type { AirlineBookingState } from "./useAirlineBooking";

interface AirlineViewProps {
  booking: AirlineBookingState;
  /** Overrides the read-only demo flag from ReadOnlyDemoContext (mainly for tests). */
  readOnlyDemo?: boolean;
  /** Opens the booking tracker with this reference filled in. */
  onViewInTracker: (reference: string) => void;
}

/** Airline booking flow: flight search, passenger details, payment with 3DS, receipt. */
export function AirlineView({ booking, readOnlyDemo: readOnlyDemoProp, onViewInTracker }: AirlineViewProps) {
  const readOnlyDemo = useReadOnlyDemo(readOnlyDemoProp);
  // On the read-only public site the booking steps run as browser-only demo actions.
  const demoMode = booking.demoMode;
  const {
    airports,
    origin,
    setOrigin,
    destination,
    setDestination,
    travelDate,
    setTravelDate,
    flights,
    selectedFlight,
    setSelectedFlight,
    selectFlight,
    passengerName,
    setPassengerName,
    passengerEmail,
    setPassengerEmail,
    seats,
    setSeats,
    baggageTier,
    setBaggageTier,
    seatPreference,
    setSeatPreference,
    mealPreference,
    setMealPreference,
    currentBooking,
    selectedMethod,
    setSelectedMethod,
    threeDsResult,
    setThreeDsResult,
    cardholderName,
    setCardholderName,
    cardNumber,
    setCardNumber,
    cardExpiry,
    setCardExpiry,
    cardCvc,
    setCardCvc,
    upiId,
    setUpiId,
    walletProvider,
    setWalletProvider,
    walletAccount,
    setWalletAccount,
    easyPayPhone,
    setEasyPayPhone,
    cashConfirmed,
    setCashConfirmed,
    paymentResult,
    loading,
    handleSearch,
    handleQuickRoute,
    handleCreateBooking,
    handleProcessPayment,
    resetFlow,
  } = booking;

  return (
    <>
      <SectionBanners error={booking.error} successMsg={booking.successMsg} readOnlyBannerShown={readOnlyDemo} />
      {booking.loadError && !booking.error && (
        <LoadError
          title={booking.loadError.title}
          message={booking.loadError.message}
          onRetry={booking.retryLoad}
          testId="error-banner"
        />
      )}
        <div className="fade-in">
          {/* Stepper Header */}
          <div className="stepper">
            <div className={`step-item ${!selectedFlight ? "active" : "completed"}`}>
              <div className="step-number">1</div>
              <span>Flight Search</span>
            </div>
            <div className="step-divider" />
            <div
              className={`step-item ${
                selectedFlight && !currentBooking
                  ? "active"
                  : currentBooking
                  ? "completed"
                  : ""
              }`}
            >
              <div className="step-number">2</div>
              <span>Passenger Details</span>
            </div>
            <div className="step-divider" />
            <div
              className={`step-item ${
                currentBooking && !paymentResult
                  ? "active"
                  : paymentResult
                  ? "completed"
                  : ""
              }`}
            >
              <div className="step-number">3</div>
              <span>Payment & 3DS</span>
            </div>
            <div className="step-divider" />
            <div className={`step-item ${paymentResult ? "active completed" : ""}`}>
              <div className="step-number">4</div>
              <span>Receipt</span>
            </div>
          </div>

          {/* STEP 1: FLIGHT SEARCH */}
          {!selectedFlight && !currentBooking && (
            <div className="card fade-in">
              <div className="card-header">
                <div>
                  <h2 className="card-title">Search Available Flights</h2>
                  <p className="card-subtitle">
                    Query flight inventory across European and international routes.
                  </p>
                </div>
                <div style={{ display: "flex", gap: "8px" }}>
                  <button
                    type="button"
                    className="btn btn-secondary"
                    onClick={() => handleQuickRoute("ATH", "SKG")}
                  >
                    ATH → SKG
                  </button>
                  <button
                    type="button"
                    className="btn btn-secondary"
                    onClick={() => handleQuickRoute("FRA", "LHR")}
                  >
                    FRA → LHR
                  </button>
                  <button
                    type="button"
                    className="btn btn-secondary"
                    onClick={() => handleQuickRoute("AUH", "LHR")}
                  >
                    AUH → LHR
                  </button>
                </div>
              </div>

              <form onSubmit={(e) => void handleSearch(e)}>
                <div className="search-grid">
                  <div className="form-group">
                    <label className="form-label" htmlFor="origin-select">
                      Origin Airport
                    </label>
                    <select
                      id="origin-select"
                      className="form-control"
                      value={origin}
                      onChange={(e) => setOrigin(e.target.value)}
                      data-testid="origin-select"
                    >
                      {airports.map((a) => (
                        <option key={a.id} value={a.code}>
                          {a.code} - {a.city} ({a.name})
                        </option>
                      ))}
                    </select>
                  </div>

                  <div className="form-group">
                    <label className="form-label" htmlFor="destination-select">
                      Destination Airport
                    </label>
                    <select
                      id="destination-select"
                      className="form-control"
                      value={destination}
                      onChange={(e) => setDestination(e.target.value)}
                      data-testid="destination-select"
                    >
                      {airports.map((a) => (
                        <option key={a.id} value={a.code}>
                          {a.code} - {a.city} ({a.name})
                        </option>
                      ))}
                    </select>
                  </div>

                  <div className="form-group">
                    <label className="form-label" htmlFor="travel-date-input">
                      Travel Date
                    </label>
                    <input
                      id="travel-date-input"
                      type="date"
                      className="form-control"
                      value={travelDate}
                      min={formatLocalDateOffset(-730)}
                      max={formatLocalDateYearsAhead(3)}
                      onChange={(e) => setTravelDate(e.target.value)}
                      data-testid="travel-date-input"
                    />
                  </div>

                  <div>
                    <button
                      type="submit"
                      className="btn btn-primary btn-full-width"
                      disabled={loading}
                      data-testid="search-flights-btn"
                    >
                      {loading ? <span className="spinner" /> : "🔍 Search Flights"}
                    </button>
                  </div>
                </div>
              </form>

              {/* Results Grid */}
              <div className="flights-grid">
                {flights.map((flight) => (
                  <div
                    key={flight.flight_id}
                    className="flight-card"
                    data-testid={`flight-card-${flight.flight_id}`}
                  >
                    <div className="flight-info-main">
                      <span className="airline-badge">{flight.airline}</span>
                      <div>
                        <div className="flight-number">{flight.flight_number}</div>
                        <div className="flight-timing">
                          <span>
                            Dep: {formatTime(flight.departure_time)}
                          </span>
                          <span>{flight.duration_minutes} mins</span>
                        </div>
                      </div>

                      <div className="route-display">
                        <span className="airport-code">{flight.origin}</span>
                        <span className="route-arrow">✈ ➔</span>
                        <span className="airport-code">{flight.destination}</span>
                      </div>

                      <span
                        className={`seats-badge ${
                          flight.available_seats > 50 ? "plenty" : "low"
                        }`}
                      >
                        {flight.available_seats} seats remaining
                      </span>
                    </div>

                    <div className="flight-price-action">
                      <div>
                        <span className="flight-price">{formatMoney(flight.base_price, AIRLINE_CURRENCY)}</span>
                        <span className="price-currency">/ seat</span>
                      </div>
                      <button
                        type="button"
                        className="btn btn-primary"
                        onClick={() => selectFlight(flight)}
                        data-testid={`select-flight-${flight.flight_id}`}
                      >
                        Book Flight ➔
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* STEP 2: PASSENGER DETAILS FORM */}
          {selectedFlight && !currentBooking && (
            <div className="card fade-in">
              <div className="card-header">
                <div>
                  <h2 className="card-title">Passenger Information</h2>
                  <p className="card-subtitle">
                    Flight {selectedFlight.flight_number} ({selectedFlight.origin} →{" "}
                    {selectedFlight.destination})
                  </p>
                </div>
                <button
                  type="button"
                  className="btn btn-secondary"
                  onClick={() => setSelectedFlight(null)}
                >
                  ← Change Flight
                </button>
              </div>

              <form onSubmit={(e) => void handleCreateBooking(e)}>
                <p className="synthetic-data-notice" id="synthetic-data-notice" data-testid="synthetic-data-notice">
                  <span aria-hidden="true">ℹ️</span>{" "}
                  <strong>Synthetic data only.</strong> This is a demo: please don't enter real personal details. Use a
                  made-up name and email address.
                </p>
                <div className="search-grid search-grid--spaced">
                  <div className="form-group">
                    <label className="form-label" htmlFor="passenger-name">
                      Full Passenger Name
                    </label>
                    <input
                      id="passenger-name"
                      aria-describedby="synthetic-data-notice"
                      type="text"
                      className="form-control"
                      value={passengerName}
                      onChange={(e) => setPassengerName(e.target.value)}
                      required
                      data-testid="passenger-name-input"
                    />
                  </div>

                  <div className="form-group">
                    <label className="form-label" htmlFor="passenger-email">
                      Contact Email
                    </label>
                    <input
                      id="passenger-email"
                      aria-describedby="synthetic-data-notice"
                      type="email"
                      className="form-control"
                      value={passengerEmail}
                      onChange={(e) => setPassengerEmail(e.target.value)}
                      required
                      data-testid="passenger-email-input"
                    />
                  </div>

                  <div className="form-group">
                    <label className="form-label" htmlFor="seats-select">
                      Seats Count (Max 9)
                    </label>
                    <select
                      id="seats-select"
                      className="form-control"
                      value={seats}
                      onChange={(e) => setSeats(Number(e.target.value))}
                      data-testid="seats-select"
                    >
                      {[1, 2, 3, 4, 5, 6, 7, 8, 9].map((num) => (
                        <option key={num} value={num}>
                          {num} {num === 1 ? "Seat" : "Seats"}
                        </option>
                      ))}
                    </select>
                  </div>
                </div>

                {/* Ancillary Services Selection */}
                <div className="ancillaries-card" data-testid="ancillaries-selection-card">
                  <div style={{ display: "flex", alignItems: "center", gap: "8px", marginBottom: "14px" }}>
                    <span className="ancillaries-card-icon">🧳</span>
                    <span className="ancillaries-card-title">
                      Ancillary Services & In-Flight Add-ons
                    </span>
                    <span className="ancillaries-card-note">
                      Itemized Per Passenger
                    </span>
                  </div>

                  <div className="search-grid search-grid--flush">
                    <div className="form-group">
                      <label className="form-label" htmlFor="ancillary-baggage">
                        Checked Baggage
                      </label>
                      <select
                        id="ancillary-baggage"
                        className="form-control"
                        value={baggageTier}
                        onChange={(e) => setBaggageTier(Number(e.target.value))}
                        data-testid="ancillary-baggage-select"
                      >
                        <option value={0}>Carry-on Only (Up to 8kg): €0.00</option>
                        <option value={1}>1 Standard Bag (23kg): +€35.00</option>
                        <option value={2}>2 Checked Bags (46kg): +€70.00</option>
                      </select>
                    </div>

                    <div className="form-group">
                      <label className="form-label" htmlFor="ancillary-seat">
                        Seat Allocation
                      </label>
                      <select
                        id="ancillary-seat"
                        className="form-control"
                        value={seatPreference}
                        onChange={(e) => setSeatPreference(e.target.value)}
                        data-testid="ancillary-seat-select"
                      >
                        <option value="STANDARD">Standard Allocated: €0.00</option>
                        <option value="WINDOW_AISLE">Preferred Window / Aisle: +€15.00</option>
                        <option value="EXTRA_LEGROOM">Extra Legroom Exit Row: +€45.00</option>
                      </select>
                    </div>

                    <div className="form-group">
                      <label className="form-label" htmlFor="ancillary-meal">
                        In-Flight Dining
                      </label>
                      <select
                        id="ancillary-meal"
                        className="form-control"
                        value={mealPreference}
                        onChange={(e) => setMealPreference(e.target.value)}
                        data-testid="ancillary-meal-select"
                      >
                        <option value="STANDARD">Complimentary Snack & Drink: €0.00</option>
                        <option value="GOURMET">Chef Gourmet Hot Meal: +€20.00</option>
                        <option value="VEGAN">Vegan / Plant-Based: €0.00</option>
                        <option value="GLUTEN_FREE">Gluten-Free Certified: €0.00</option>
                        <option value="HALAL">Certified Halal Meal: €0.00</option>
                        <option value="KOSHER">Certified Kosher Meal: €0.00</option>
                      </select>
                    </div>
                  </div>
                </div>

                {(() => {
                  const bagPrice = baggageTier === 1 ? 35 : baggageTier === 2 ? 70 : 0;
                  const stPrice = seatPreference === "EXTRA_LEGROOM" ? 45 : seatPreference === "WINDOW_AISLE" ? 15 : 0;
                  const mlPrice = mealPreference === "GOURMET" ? 20 : 0;
                  const perPaxAncillary = bagPrice + stPrice + mlPrice;
                  const baseTotal = selectedFlight.base_price * seats;
                  const ancillaryTotal = perPaxAncillary * seats;
                  const grandTotal = baseTotal + ancillaryTotal;

                  return (
                    <div
                      style={{
                        background: "var(--bg-surface)",
                        padding: "16px",
                        borderRadius: "var(--radius-md)",
                        marginBottom: "20px",
                        display: "flex",
                        justifyContent: "space-between",
                        alignItems: "center",
                      }}
                    >
                      <div>
                        <div style={{ fontSize: "13px", color: "var(--text-secondary)", display: "flex", gap: "12px" }}>
                          <span>Base: {formatMoney(baseTotal, AIRLINE_CURRENCY)}</span>
                          {ancillaryTotal > 0 && (
                            <span className="text-accent-hover">
                              Ancillaries: +{formatMoney(ancillaryTotal, AIRLINE_CURRENCY)}
                            </span>
                          )}
                        </div>
                        <div className="booking-grand-total" data-testid="booking-grand-total">
                          {formatMoney(grandTotal, AIRLINE_CURRENCY)}
                        </div>
                      </div>
                      <button
                        type="submit"
                        className="btn btn-success"
                        {...writeActionProps(readOnlyDemo && !demoMode, loading)}
                        data-testid="create-booking-btn"
                      >
                        {loading ? <span className="spinner" /> : "Confirm Booking ➔"}
                      </button>
                    </div>
                  );
                })()}
              </form>
            </div>
          )}


          {/* STEP 3: PAYMENT & 3DS CHALLENGE SIMULATOR */}
          {currentBooking && !paymentResult && (
            <div className="card fade-in">
              {demoMode && <DemoBookingLabel testId="payment-demo-label" />}
              <div className="card-header">
                <div>
                  <h2 className="card-title">Payment & 3D Secure Authorization</h2>
                  <p className="card-subtitle">
                    Reference: <strong className="text-primary-strong">{currentBooking.reference}</strong> (ID: {currentBooking.id})
                  </p>
                </div>
                <div className="amount-due">
                  <div className="amount-due-label">
                    Amount Due
                  </div>
                  <div className="amount-due-value">
                    {formatMoney(currentBooking.total_amount, AIRLINE_CURRENCY)}
                  </div>
                </div>
              </div>

              <div className="payment-methods-section">
                <span className="form-label" id="payment-method-label">Select Payment Method</span>
                <div className="payment-methods-grid" role="radiogroup" aria-labelledby="payment-method-label">
                  <div
                    className={`payment-method-card ${
                      selectedMethod === "CREDIT_CARD_3DS" ? "selected" : ""
                    }`}
                    role="radio"
                    aria-checked={selectedMethod === "CREDIT_CARD_3DS"}
                    tabIndex={0}
                    onClick={() => setSelectedMethod("CREDIT_CARD_3DS")}
                    onKeyDown={onActivationKey(() => setSelectedMethod("CREDIT_CARD_3DS"))}
                    data-testid="method-3ds"
                  >
                    <div className="method-icon">🔐</div>
                    <div className="method-name">Credit Card (3DS)</div>
                    <div className="method-desc">3D Secure 2.0 Challenge Simulation</div>
                  </div>

                  <div
                    className={`payment-method-card ${
                      selectedMethod === "CREDIT_CARD" ? "selected" : ""
                    }`}
                    role="radio"
                    aria-checked={selectedMethod === "CREDIT_CARD"}
                    tabIndex={0}
                    onClick={() => setSelectedMethod("CREDIT_CARD")}
                    onKeyDown={onActivationKey(() => setSelectedMethod("CREDIT_CARD"))}
                    data-testid="method-cc"
                  >
                    <div className="method-icon">💳</div>
                    <div className="method-name">Credit Card</div>
                    <div className="method-desc">Direct frictionless authorization</div>
                  </div>

                  <div
                    className={`payment-method-card ${
                      selectedMethod === "DEBIT_CARD" ? "selected" : ""
                    }`}
                    role="radio"
                    aria-checked={selectedMethod === "DEBIT_CARD"}
                    tabIndex={0}
                    onClick={() => setSelectedMethod("DEBIT_CARD")}
                    onKeyDown={onActivationKey(() => setSelectedMethod("DEBIT_CARD"))}
                  >
                    <div className="method-icon">🏧</div>
                    <div className="method-name">Debit Card</div>
                    <div className="method-desc">Direct account debit</div>
                  </div>

                  <div
                    className={`payment-method-card ${
                      selectedMethod === "UPI" ? "selected" : ""
                    }`}
                    role="radio"
                    aria-checked={selectedMethod === "UPI"}
                    tabIndex={0}
                    onClick={() => setSelectedMethod("UPI")}
                    onKeyDown={onActivationKey(() => setSelectedMethod("UPI"))}
                  >
                    <div className="method-icon">📱</div>
                    <div className="method-name">UPI</div>
                    <div className="method-desc">Instant VPA payment</div>
                  </div>

                  <div
                    className={`payment-method-card ${
                      selectedMethod === "WALLET" ? "selected" : ""
                    }`}
                    role="radio"
                    aria-checked={selectedMethod === "WALLET"}
                    tabIndex={0}
                    onClick={() => setSelectedMethod("WALLET")}
                    onKeyDown={onActivationKey(() => setSelectedMethod("WALLET"))}
                  >
                    <div className="method-icon">👛</div>
                    <div className="method-name">Digital Wallet</div>
                    <div className="method-desc">Pre-funded digital wallet</div>
                  </div>

                  <div
                    className={`payment-method-card ${
                      selectedMethod === "EASY_PAY" ? "selected" : ""
                    }`}
                    role="radio"
                    aria-checked={selectedMethod === "EASY_PAY"}
                    tabIndex={0}
                    onClick={() => setSelectedMethod("EASY_PAY")}
                    onKeyDown={onActivationKey(() => setSelectedMethod("EASY_PAY"))}
                  >
                    <div className="method-icon">⚡</div>
                    <div className="method-name">Easy Pay</div>
                    <div className="method-desc">1-click express checkout</div>
                  </div>

                  <div
                    className={`payment-method-card ${
                      selectedMethod === "CASH" ? "selected" : ""
                    }`}
                    role="radio"
                    aria-checked={selectedMethod === "CASH"}
                    tabIndex={0}
                    onClick={() => setSelectedMethod("CASH")}
                    onKeyDown={onActivationKey(() => setSelectedMethod("CASH"))}
                  >
                    <div className="method-icon">💵</div>
                    <div className="method-name">Cash</div>
                    <div className="method-desc">Pay at ticketing desk</div>
                  </div>
                </div>
              </div>

              <div className="challenge-box fade-in payment-details-form" data-testid="payment-details-form">
                <div className="challenge-title">
                  <span>🔒</span>
                  <span>{selectedMethod === "CREDIT_CARD_3DS" ? "Card Details & 3D Secure" : selectedMethod === "CREDIT_CARD" ? "Credit Card Details" : selectedMethod === "DEBIT_CARD" ? "Debit Card Details" : selectedMethod === "UPI" ? "UPI Payment Details" : selectedMethod === "WALLET" ? "Digital Wallet Details" : selectedMethod === "EASY_PAY" ? "Easy Pay Details" : "Cash Payment Confirmation"}</span>
                </div>
                <p className="challenge-desc">Demo payment simulation only. Use test values; no real payment is collected and card security codes are not saved.</p>
                {["CREDIT_CARD", "CREDIT_CARD_3DS", "DEBIT_CARD"].includes(selectedMethod) && (
                  <div className="form-grid" data-testid="card-payment-fields">
                    <div className="form-group">
                      <label className="form-label" htmlFor="payment-cardholder">Cardholder name</label>
                      <input id="payment-cardholder" data-testid="payment-cardholder" className="form-input" autoComplete="off" value={cardholderName} onChange={(e) => setCardholderName(e.target.value)} placeholder="Name on card" />
                    </div>
                    <div className="form-group">
                      <label className="form-label" htmlFor="payment-card-number">Card number</label>
                      <input id="payment-card-number" data-testid="payment-card-number" className="form-input" inputMode="numeric" autoComplete="off" maxLength={23} value={cardNumber} onChange={(e) => setCardNumber(e.target.value.replace(/[^0-9 ]/g, ""))} placeholder="1234 5678 9012 3456" />
                    </div>
                    <div className="form-group">
                      <label className="form-label" htmlFor="payment-card-expiry">Expiry (MM/YY)</label>
                      <input id="payment-card-expiry" data-testid="payment-card-expiry" className="form-input" autoComplete="off" maxLength={5} value={cardExpiry} onChange={(e) => setCardExpiry(e.target.value.replace(/[^0-9/]/g, "").slice(0, 5))} placeholder="MM/YY" />
                    </div>
                    <div className="form-group">
                      <label className="form-label" htmlFor="payment-card-cvc">CVC</label>
                      <input id="payment-card-cvc" data-testid="payment-card-cvc" className="form-input" type="password" inputMode="numeric" autoComplete="new-password" maxLength={4} value={cardCvc} onChange={(e) => setCardCvc(e.target.value.replace(/\D/g, "").slice(0, 4))} placeholder="3–4 digits" />
                    </div>
                  </div>
                )}
                {selectedMethod === "UPI" && (
                  <div className="form-group">
                    <label className="form-label" htmlFor="payment-upi-id">UPI ID / VPA</label>
                    <input id="payment-upi-id" data-testid="payment-upi-id" className="form-input" autoComplete="off" value={upiId} onChange={(e) => setUpiId(e.target.value)} placeholder="demo@qahub" />
                  </div>
                )}
                {selectedMethod === "WALLET" && (
                  <div className="form-grid">
                    <div className="form-group">
                      <label className="form-label" htmlFor="payment-wallet-provider">Wallet provider</label>
                      <select id="payment-wallet-provider" data-testid="payment-wallet-provider" className="form-input" value={walletProvider} onChange={(e) => setWalletProvider(e.target.value)}>
                        <option>Demo Wallet</option><option>Paytm Demo</option><option>Amazon Pay Demo</option><option>PhonePe Demo</option><option>Google Pay Demo</option>
                      </select>
                    </div>
                    <div className="form-group">
                      <label className="form-label" htmlFor="payment-wallet-account">Wallet/account ID</label>
                      <input id="payment-wallet-account" data-testid="payment-wallet-account" className="form-input" autoComplete="off" value={walletAccount} onChange={(e) => setWalletAccount(e.target.value)} placeholder="demo-account-123" />
                    </div>
                  </div>
                )}
                {selectedMethod === "EASY_PAY" && (
                  <div className="form-group">
                    <label className="form-label" htmlFor="payment-easy-phone">Phone / account number</label>
                    <input id="payment-easy-phone" data-testid="payment-easy-phone" className="form-input" inputMode="tel" autoComplete="off" value={easyPayPhone} onChange={(e) => setEasyPayPhone(e.target.value)} placeholder="Demo phone number" />
                  </div>
                )}
                {selectedMethod === "CASH" && (
                  <label className="form-label" style={{ display: "flex", alignItems: "center", gap: "10px" }}>
                    <input type="checkbox" data-testid="payment-cash-confirm" checked={cashConfirmed} onChange={(e) => setCashConfirmed(e.target.checked)} />
                    I will pay the displayed amount in cash at the ticketing desk.
                  </label>
                )}
              </div>

              {/* 3DS Challenge Simulator Box */}
              {selectedMethod === "CREDIT_CARD_3DS" && (
                <div className="challenge-box fade-in" data-testid="3ds-challenge-box">
                  <div className="challenge-title">
                    <span>🛡️</span>
                    <span>3D Secure 2.0 Challenge Outcome Simulator</span>
                  </div>
                  <p className="challenge-desc">
                    Simulate the customer authentication outcome returned by the card issuing bank
                    (ACS):
                  </p>

                  <div className="challenge-options">
                    <button
                      type="button"
                      className={`challenge-btn ${
                        threeDsResult === "SUCCESS" ? "selected" : ""
                      }`}
                      onClick={() => setThreeDsResult("SUCCESS")}
                      data-testid="3ds-select-success"
                    >
                      ✅ SUCCESS
                    </button>
                    <button
                      type="button"
                      className={`challenge-btn ${
                        threeDsResult === "FAILED" ? "selected" : ""
                      }`}
                      onClick={() => setThreeDsResult("FAILED")}
                      data-testid="3ds-select-failed"
                    >
                      ❌ FAILED
                    </button>
                    <button
                      type="button"
                      className={`challenge-btn ${
                        threeDsResult === "TIMEOUT" ? "selected" : ""
                      }`}
                      onClick={() => setThreeDsResult("TIMEOUT")}
                      data-testid="3ds-select-timeout"
                    >
                      ⏳ TIMEOUT
                    </button>
                    <button
                      type="button"
                      className={`challenge-btn ${
                        threeDsResult === "CANCELLED" ? "selected" : ""
                      }`}
                      onClick={() => setThreeDsResult("CANCELLED")}
                      data-testid="3ds-select-cancelled"
                    >
                      🚫 CANCELLED
                    </button>
                  </div>
                </div>
              )}

              <div className="payment-actions">
                <button
                  type="button"
                  className="btn btn-primary btn-pay"
                  onClick={() => void handleProcessPayment()}
                  {...writeActionProps(readOnlyDemo && !demoMode, loading)}
                  data-testid="pay-btn"
                >
                  {loading ? <span className="spinner" /> : "Authorize & Process Payment ➔"}
                </button>
              </div>
            </div>
          )}

          {/* STEP 4: RECEIPT DISPLAY */}
          {paymentResult && (
            <div className="receipt-card fade-in" data-testid="receipt-card">
              {demoMode && <DemoBookingLabel testId="receipt-demo-label" />}
              <div className="receipt-header">
                <div
                  className={`receipt-status-badge ${paymentResult.status}`}
                  data-testid="receipt-status-badge"
                >
                  {paymentResult.status === "PAID" ? "✅ TRANSACTION SUCCESSFUL" : "⚠️ TRANSACTION " + paymentResult.status}
                </div>
                <h2 className="receipt-title">
                  Payment Summary
                </h2>
                <p className="receipt-subtitle">
                  Transaction reference: {paymentResult.transaction_reference}
                </p>
              </div>

              <div className="receipt-rows">
                <div className="receipt-row">
                  <span className="receipt-label">Booking Reference</span>
                  <span className="receipt-value" data-testid="receipt-booking-reference">
                    {currentBooking?.reference}
                  </span>
                </div>
                <div className="receipt-row">
                  <span className="receipt-label">Passenger Name</span>
                  <span className="receipt-value">{currentBooking?.passenger_name}</span>
                </div>
                <div className="receipt-row">
                  <span className="receipt-label">Payment Method</span>
                  <span className="receipt-value">{paymentResult.method}</span>
                </div>
                <div className="receipt-row">
                  <span className="receipt-label">3DS Authentication</span>
                  <span className="receipt-value">{paymentResult.three_ds_status}</span>
                </div>
                <div className="receipt-row">
                  <span className="receipt-label">Authorization Status</span>
                  <span className="receipt-value">{paymentResult.authorization_status}</span>
                </div>
                {paymentResult.provider_reference && (
                  <div className="receipt-row">
                    <span className="receipt-label">Provider Reference</span>
                    <span className="receipt-value">{paymentResult.provider_reference}</span>
                  </div>
                )}
                {paymentResult.failure_code && (
                  <div className="receipt-row">
                    <span className="receipt-label text-danger">
                      Failure Code
                    </span>
                    <span className="receipt-value text-danger">
                      {paymentResult.failure_code} ({paymentResult.failure_reason})
                    </span>
                  </div>
                )}
                <div className="receipt-row">
                  <span className="receipt-label">Booking Current Status</span>
                  <span
                    className="receipt-value"
                    style={{
                      color:
                        currentBooking?.status === "PAID"
                          ? "var(--success)"
                          : "var(--warning)",
                    }}
                    data-testid="receipt-booking-status"
                  >
                    {currentBooking?.status}
                  </span>
                </div>
                <div className="receipt-row receipt-row--total">
                  <span className="receipt-label receipt-total-label">
                    Total Amount
                  </span>
                  <span className="receipt-value receipt-total-value">
                    {formatMoney(paymentResult.amount, paymentResult.currency || AIRLINE_CURRENCY)}
                  </span>
                </div>
              </div>

              <div style={{ display: "flex", justifyContent: "center", gap: "12px" }}>
                <button
                  type="button"
                  className="btn btn-primary"
                  onClick={resetFlow}
                  data-testid="book-another-btn"
                >
                  ✈️ Book Another Flight
                </button>
                <button
                  type="button"
                  className="btn btn-secondary"
                  onClick={() => {
                    if (currentBooking) onViewInTracker(currentBooking.reference);
                  }}
                >
                  🔍 View in Tracker
                </button>
              </div>
            </div>
          )}
        </div>
    </>
  );
}

export default AirlineView;
