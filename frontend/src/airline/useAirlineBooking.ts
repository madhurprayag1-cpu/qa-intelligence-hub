import type React from "react";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  createBooking,
  errorMessage,
  fetchAirports,
  getBookingById,
  isAbortError,
  processPayment,
  searchFlights,
} from "../api";
import { useLatestRequest } from "../hooks/useLatestRequest";
import type { Airport, Booking, Flight, PaymentMethod, PaymentResponse, ThreeDSStatus } from "../types";
import { formatLocalDateOffset } from "./dates";
import { createDemoBooking, payDemoBooking } from "./demoBooking";

/** Sample values for the demo payment form: nothing is charged and nothing typed here leaves the page. */
const DEMO_SAMPLE_PAYMENT = {
  cardholder: "Demo Passenger",
  card: "4111 1111 1111 1111",
  expiry: "12/30",
  cvc: "123",
  upi: "demo@qahub",
  wallet: "demo-account-123",
  phone: "5550100200",
};

const DEFAULT_ORIGIN = "ATH";
const DEFAULT_DESTINATION = "SKG";

/** fetch() rejects with a TypeError ("Failed to fetch") when the server cannot be reached. */
function loadErrorMessage(err: unknown, fallback: string): string {
  if (err instanceof TypeError) return "Could not reach the server. Check your connection and retry.";
  return errorMessage(err, fallback);
}

/**
 * State of the airline booking flow (search, passenger details, payment, receipt)
 * with its own loading, error and success messages. The shell holds one
 * instance so the flow survives switching tabs or domains, as before the split.
 */
export function useAirlineBooking(demoMode = false) {
  // Flight search & booking state
  const [airports, setAirports] = useState<Airport[]>([]);
  const [origin, setOrigin] = useState(DEFAULT_ORIGIN);
  const [destination, setDestination] = useState(DEFAULT_DESTINATION);
  const [travelDate, setTravelDate] = useState(formatLocalDateOffset(1));
  const [flights, setFlights] = useState<Flight[]>([]);
  const [selectedFlight, setSelectedFlight] = useState<Flight | null>(null);

  // Passenger form
  const [passengerName, setPassengerName] = useState("Senior SDET");
  const [passengerEmail, setPassengerEmail] = useState("sdet@qahub.io");
  const [seats, setSeats] = useState(1);
  const [baggageTier, setBaggageTier] = useState<number>(0);
  const [seatPreference, setSeatPreference] = useState<string>("STANDARD");
  const [mealPreference, setMealPreference] = useState<string>("STANDARD");

  // Booking & payment flow
  const [currentBooking, setCurrentBooking] = useState<Booking | null>(null);
  const [selectedMethod, setSelectedMethod] = useState<PaymentMethod>("CREDIT_CARD_3DS");
  const [threeDsResult, setThreeDsResult] = useState<ThreeDSStatus>("SUCCESS");
  const [cardholderName, setCardholderName] = useState("");
  const [cardNumber, setCardNumber] = useState("");
  const [cardExpiry, setCardExpiry] = useState("");
  const [cardCvc, setCardCvc] = useState("");
  const [upiId, setUpiId] = useState("");
  const [walletProvider, setWalletProvider] = useState("Demo Wallet");
  const [walletAccount, setWalletAccount] = useState("");
  const [easyPayPhone, setEasyPayPhone] = useState("");
  const [cashConfirmed, setCashConfirmed] = useState(false);
  const [paymentResult, setPaymentResult] = useState<PaymentResponse | null>(null);

  // Demo mode fills sample values once, so a visitor can go straight through; they are never sent anywhere.
  const [samplesFilled, setSamplesFilled] = useState(false);
  if (demoMode && !samplesFilled) {
    setSamplesFilled(true);
    setCardholderName((v) => v || DEMO_SAMPLE_PAYMENT.cardholder);
    setCardNumber((v) => v || DEMO_SAMPLE_PAYMENT.card);
    setCardExpiry((v) => v || DEMO_SAMPLE_PAYMENT.expiry);
    setCardCvc((v) => v || DEMO_SAMPLE_PAYMENT.cvc);
    setUpiId((v) => v || DEMO_SAMPLE_PAYMENT.upi);
    setWalletAccount((v) => v || DEMO_SAMPLE_PAYMENT.wallet);
    setEasyPayPhone((v) => v || DEMO_SAMPLE_PAYMENT.phone);
  }

  // This section's own UI state
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);
  // Set when the first load of the page failed; retryLoad() asks again.
  const [airportsError, setAirportsError] = useState<string | null>(null);
  const [flightsError, setFlightsError] = useState<string | null>(null);
  // A newer request of the same kind wins, so a late answer never replaces it.
  const latestAirports = useLatestRequest();
  const latestFlights = useLatestRequest();
  // True while the page shows the answer to the newest flight search, also an empty one.
  const flightsLoaded = useRef(false);

  const loadAirports = useCallback(() => {
    latestAirports(() => fetchAirports())
      .then((data) => {
        setAirportsError(null);
        setAirports(data);
        const [firstAirport, secondAirport] = data;
        if (firstAirport && secondAirport) {
          // Keep the valid default/current selection. Unconditionally resetting
          // these values when the async airport request resolves can overwrite
          // a route selected by the user while the request was in flight.
          const airportCodes = new Set(data.map((airport) => airport.code));
          setOrigin((current) => (airportCodes.has(current) ? current : firstAirport.code));
          setDestination((current) =>
            airportCodes.has(current)
              ? current
              : data.find((airport) => airport.code !== DEFAULT_ORIGIN)?.code ?? secondAirport.code
          );
        }
      })
      .catch((err: unknown) => {
        if (!isAbortError(err)) setAirportsError(loadErrorMessage(err, "Failed to load airports"));
      });
  }, [latestAirports]);

  const loadFlights = useCallback(
    (from: string, to: string, date: string) =>
      latestFlights(() => searchFlights(from, to, date)).then(
        (results) => {
          flightsLoaded.current = true;
          setFlights(results);
          setFlightsError(null);
          return results;
        },
        (err: unknown) => {
          // Flights of an earlier route must not stay under the error of this one.
          if (!isAbortError(err)) {
            flightsLoaded.current = false;
            setFlights([]);
          }
          throw err;
        }
      ),
    [latestFlights]
  );

  /** A search the page starts itself; its failure is shown with a Retry. */
  const loadFirstFlights = useCallback(
    (from: string, to: string, date: string) => {
      loadFlights(from, to, date).catch((err: unknown) => {
        if (!isAbortError(err)) setFlightsError(loadErrorMessage(err, "Failed to load flights"));
      });
    },
    [loadFlights]
  );

  // Initial load: airports for the route selectors and the first flight cards.
  useEffect(() => {
    loadAirports();
    // Initial flight cards use the same date-scoped search path as the
    // user-facing workflow. This avoids loading a multi-year schedule just
    // to render the initial booking view and makes E2E startup deterministic.
    loadFirstFlights(DEFAULT_ORIGIN, DEFAULT_DESTINATION, formatLocalDateOffset(1));
  }, [loadAirports, loadFirstFlights]);

  // Flights that are shown, or being searched for, belong to the selected route
  // and stay; only a page without any gets them.
  const retryLoad = () => {
    loadAirports();
    if (!flightsLoaded.current && !loading) loadFirstFlights(origin, destination, travelDate);
  };
  const loadError = airportsError
    ? { title: "Backend unavailable", message: airportsError }
    : flightsError
    ? { title: "Flights unavailable", message: flightsError }
    : null;

  /** A search the user asked for: shows progress, and an error unless a newer search replaced it. */
  const runSearch = async (from: string, to: string, fallbackError: string) => {
    setError(null);
    setFlightsError(null);
    setLoading(true);
    try {
      const results = await loadFlights(from, to, travelDate);
      setLoading(false);
      return results;
    } catch (err: unknown) {
      if (isAbortError(err)) return null;
      setError(loadErrorMessage(err, fallbackError));
      setLoading(false);
      return null;
    }
  };

  const handleSearch = async (e?: React.FormEvent) => {
    if (e) e.preventDefault();
    const results = await runSearch(origin, destination, "Failed to search flights");
    if (results?.length === 0) {
      setError(`No active flights found between ${origin} and ${destination} on ${travelDate}`);
    }
  };

  const handleQuickRoute = (orig: string, dest: string) => {
    setOrigin(orig);
    setDestination(dest);
    void runSearch(orig, dest, "Search failed");
  };

  const selectFlight = (flight: Flight) => {
    setSelectedFlight(flight);
    setError(null);
  };

  const handleCreateBooking = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedFlight) return;
    setError(null);
    setLoading(true);
    try {
      if (demoMode) {
        const demo = createDemoBooking({
          flight: selectedFlight,
          passengerName,
          passengerEmail,
          seats: Number(seats),
          baggageTier: Number(baggageTier),
          seatPreference,
          mealPreference,
        });
        setCurrentBooking(demo);
        setSuccessMsg(`Demo booking ${demo.reference} confirmed! Proceed with the demo payment.`);
        return;
      }
      const booking = await createBooking({
        flight_id: selectedFlight.flight_id,
        passenger_name: passengerName,
        passenger_email: passengerEmail,
        seats: Number(seats),
        payment_method: selectedMethod,
        ancillaries: {
          baggage_tier: Number(baggageTier),
          seat_preference: seatPreference,
          meal_preference: mealPreference,
        },
      });
      setCurrentBooking(booking);
      setSuccessMsg(`Booking ${booking.reference} confirmed! Proceed with payment.`);
    } catch (err: unknown) {
      const message = err instanceof Error ? err.message : "Booking creation failed";
      setError(message);
    } finally {
      setLoading(false);
    }
  };

  const handleProcessPayment = async () => {
    if (!currentBooking) return;
    const cardMethod = ["CREDIT_CARD", "CREDIT_CARD_3DS", "DEBIT_CARD"].includes(selectedMethod);
    if (cardMethod && (!cardholderName.trim() || cardNumber.replace(/\s/g, "").length < 13 || !/^\d{2}\/\d{2}$/.test(cardExpiry) || !/^\d{3,4}$/.test(cardCvc))) {
      setError("Enter a cardholder name, a 13–19 digit card number, valid MM/YY expiry and 3–4 digit CVC.");
      return;
    }
    if (selectedMethod === "UPI" && !/^[^@\s]+@[^@\s]+$/.test(upiId)) {
      setError("Enter a valid demo UPI ID, for example demo@qahub.");
      return;
    }
    if (selectedMethod === "WALLET" && !walletAccount.trim()) {
      setError("Enter your demo wallet account identifier.");
      return;
    }
    if (selectedMethod === "EASY_PAY" && easyPayPhone.replace(/\D/g, "").length < 8) {
      setError("Enter a valid demo phone/account number for Easy Pay.");
      return;
    }
    if (selectedMethod === "CASH" && !cashConfirmed) {
      setError("Confirm that cash will be paid at the ticketing desk.");
      return;
    }
    setError(null);
    setLoading(true);
    try {
      if (demoMode) {
        const demo = payDemoBooking(
          currentBooking.id,
          selectedMethod,
          selectedMethod === "CREDIT_CARD_3DS" ? threeDsResult : "NOT_REQUIRED",
        );
        setPaymentResult(demo.payment);
        setCurrentBooking(demo.booking);
        // Typed payment values are dropped as soon as the demo payment is done.
        setCardholderName("");
        setCardNumber("");
        setCardExpiry("");
        setCardCvc("");
        setUpiId("");
        setWalletAccount("");
        setEasyPayPhone("");
        return;
      }
      const res = await processPayment({
        booking_id: currentBooking.id,
        method: selectedMethod,
        three_ds_result: selectedMethod === "CREDIT_CARD_3DS" ? threeDsResult : "NOT_REQUIRED",
      });
      setPaymentResult(res);
      // Refresh booking status
      const updatedBooking = await getBookingById(currentBooking.id);
      setCurrentBooking(updatedBooking);
    } catch (err: unknown) {
      const message = err instanceof Error ? err.message : "Payment processing failed";
      setError(message);
    } finally {
      setLoading(false);
    }
  };

  const resetFlow = () => {
    setSelectedFlight(null);
    setCurrentBooking(null);
    setPaymentResult(null);
    setError(null);
    setSuccessMsg(null);
  };

  return {
    demoMode,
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
    error,
    loadError,
    retryLoad,
    successMsg,
    handleSearch,
    handleQuickRoute,
    handleCreateBooking,
    handleProcessPayment,
    resetFlow,
  };
}

export type AirlineBookingState = ReturnType<typeof useAirlineBooking>;
