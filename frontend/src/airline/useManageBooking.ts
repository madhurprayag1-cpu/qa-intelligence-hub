import type React from "react";
import { useState } from "react";
import { cancelBooking, getBookingById, getBookingByReference, getPayment } from "../api";
import type { Booking, PaymentResponse } from "../types";
import { cancelDemoBooking, clearDemoBookings, findDemoBooking } from "./demoBooking";

/**
 * State of the booking tracker (lookup, payment audit, cancellation) with its
 * own loading, error and success messages, separate from the booking flow.
 */
export function useManageBooking(demoMode = false) {
  const [lookupQuery, setLookupQuery] = useState("");
  const [lookupBooking, setLookupBooking] = useState<Booking | null>(null);
  const [lookupPayment, setLookupPayment] = useState<PaymentResponse | null>(null);

  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);

  const handleLookup = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!lookupQuery.trim()) return;
    setError(null);
    setLoading(true);
    setLookupBooking(null);
    setLookupPayment(null);
    try {
      if (demoMode) {
        const found = findDemoBooking(lookupQuery);
        if (!found) {
          throw new Error(
            "No demo booking with that reference in this browser tab. Only bookings you made here can be looked up.",
          );
        }
        setLookupBooking(found.booking);
        setLookupPayment(found.payment);
        return;
      }
      let b: Booking;
      if (lookupQuery.startsWith("QAH-")) {
        b = await getBookingByReference(lookupQuery.trim());
      } else {
        const id = parseInt(lookupQuery.trim(), 10);
        if (isNaN(id)) throw new Error("Enter a valid booking reference (QAH-XXXX) or numeric ID");
        b = await getBookingById(id);
      }
      setLookupBooking(b);
      // Try to fetch payment
      try {
        const p = await getPayment(b.id);
        setLookupPayment(p);
      } catch {
        setLookupPayment(null);
      }
    } catch (err: unknown) {
      const message = err instanceof Error ? err.message : "Failed to find booking";
      setError(message);
    } finally {
      setLoading(false);
    }
  };

  const handleCancelBooking = async () => {
    if (!lookupBooking) return;
    setLoading(true);
    setError(null);
    try {
      const res = demoMode ? cancelDemoBooking(lookupBooking.id) : await cancelBooking(lookupBooking.id);
      setSuccessMsg(
        `Booking ${res.reference} cancelled. Seats released: ${res.seats_released}. Refund status: ${res.refund_status}`
      );
      setLookupBooking((prev) => (prev ? { ...prev, status: "CANCELLED" } : null));
      if (lookupPayment && res.refund_status === "REFUNDED") {
        setLookupPayment((prev) => (prev ? { ...prev, status: "REFUNDED" } : null));
      }
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Cancellation failed");
    } finally {
      setLoading(false);
    }
  };

  /** Forgets every demo booking of this tab and the lookup result on screen. */
  const handleClearDemoBookings = () => {
    clearDemoBookings();
    setLookupBooking(null);
    setLookupPayment(null);
    setError(null);
    setSuccessMsg("Demo bookings cleared from this browser tab.");
  };

  return {
    demoMode,
    handleClearDemoBookings,
    lookupQuery,
    setLookupQuery,
    lookupBooking,
    lookupPayment,
    loading,
    error,
    successMsg,
    handleLookup,
    handleCancelBooking,
  };
}

export type ManageBookingState = ReturnType<typeof useManageBooking>;
