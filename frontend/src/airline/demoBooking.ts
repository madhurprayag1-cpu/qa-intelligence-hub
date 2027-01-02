import type { Booking, Flight, PaymentMethod, PaymentResponse, ThreeDSStatus } from "../types";
import rules from "./demoRules.json";

/**
 * Browser-only demo bookings for the read-only public site.
 *
 * Nothing here calls the server. A demo booking lives in this browser tab's
 * sessionStorage (gone when the tab closes; `clearDemoBookings` removes it
 * earlier), so visitors can finish the booking flow without anything being
 * written to the database. Prices and payment outcomes follow the backend
 * rules in demoRules.json, which a parity test checks against the API.
 */

const STORAGE_KEY = "qahub.demo-bookings.v1";
/** Demo ids start high so they never look like a stored booking's id. */
const FIRST_DEMO_ID = 900_000;

export const DEMO_BOOKING_LABEL = "Demo booking";
export const DEMO_BOOKING_NOTE =
  "Demo booking: kept only in this browser tab. The live server did not process it and nothing was saved or charged.";

interface DemoRecord {
  booking: Booking;
  payments: PaymentResponse[];
}

let memoryFallback: DemoRecord[] = [];

function read(): DemoRecord[] {
  try {
    const raw = window.sessionStorage.getItem(STORAGE_KEY);
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    return Array.isArray(parsed) ? (parsed as DemoRecord[]) : [];
  } catch {
    return memoryFallback;
  }
}

function write(records: DemoRecord[]): void {
  memoryFallback = records;
  try {
    window.sessionStorage.setItem(STORAGE_KEY, JSON.stringify(records));
  } catch {
    // Storage blocked: the in-memory copy still serves this page load.
  }
}

/** Removes every demo booking of this browser tab. */
export function clearDemoBookings(): void {
  memoryFallback = [];
  try {
    window.sessionStorage.removeItem(STORAGE_KEY);
  } catch {
    // Nothing stored.
  }
}

export function hasDemoBookings(): boolean {
  return read().length > 0;
}

function randomHex(bytes: number): string {
  const values = new Uint8Array(bytes);
  globalThis.crypto.getRandomValues(values);
  return Array.from(values, (v) => v.toString(16).padStart(2, "0")).join("").toUpperCase();
}

export interface DemoBookingInput {
  flight: Flight;
  passengerName: string;
  passengerEmail: string;
  seats: number;
  baggageTier: number;
  seatPreference: string;
  mealPreference: string;
}

const round2 = (n: number) => Math.round(n * 100) / 100;

/** Same arithmetic as the backend's calculate_ancillary_breakdown. Throws on an unknown option. */
export function demoAncillaries(baggageTier: number, seatPreference: string, mealPreference: string, seats: number) {
  const bag = rules.ancillaries.baggage.find((o) => o.id === baggageTier);
  const seat = rules.ancillaries.seats.find((o) => o.id === seatPreference);
  const meal = rules.ancillaries.meals.find((o) => o.id === mealPreference);
  if (!bag) throw new Error(`Invalid baggage tier: ${baggageTier}`);
  if (!seat) throw new Error(`Invalid seat preference: ${seatPreference}`);
  if (!meal) throw new Error(`Invalid meal preference: ${mealPreference}`);
  const perPassenger = round2(bag.price + seat.price + meal.price);
  return {
    total: round2(perPassenger * seats),
    breakdown: {
      baggage: { tier: bag.id, name: bag.name, unit_price: bag.price, total: round2(bag.price * seats) },
      seat: { tier: seat.id, name: seat.name, unit_price: seat.price, total: round2(seat.price * seats) },
      meal: { tier: meal.id, name: meal.name, unit_price: meal.price, total: round2(meal.price * seats) },
    },
  };
}

/** Creates a demo booking with the backend's price rules. Nothing is sent to the server. */
export function createDemoBooking(input: DemoBookingInput): Booking {
  if (!Number.isInteger(input.seats) || input.seats < 1) throw new Error("Seats must be at least 1");
  if (input.flight.available_seats < input.seats) throw new Error("Insufficient seat availability");
  const ancillaries = demoAncillaries(input.baggageTier, input.seatPreference, input.mealPreference, input.seats);
  const baseFare = round2(Number(input.flight.base_price) * input.seats);
  const records = read();
  const booking: Booking = {
    id: FIRST_DEMO_ID + records.length + 1,
    reference: `QAH-${randomHex(4)}`,
    flight_id: input.flight.flight_id,
    passenger_name: input.passengerName,
    passenger_email: input.passengerEmail,
    seats: input.seats,
    base_fare: baseFare,
    ancillary_amount: ancillaries.total,
    total_amount: round2(baseFare + ancillaries.total),
    status: "CONFIRMED",
    ancillaries: ancillaries.breakdown,
  };
  write([...records, { booking, payments: [] }]);
  return booking;
}

function update(id: number, change: (record: DemoRecord) => DemoRecord): DemoRecord {
  const records = read();
  const index = records.findIndex((r) => r.booking.id === id);
  const current = records[index];
  if (index < 0 || !current) throw new Error("Booking not found");
  const next = change(current);
  records[index] = next;
  write(records);
  return next;
}

/** Pays a demo booking with the backend's outcome rules. No card data is read, kept or sent. */
export function payDemoBooking(
  bookingId: number,
  method: PaymentMethod,
  threeDsResult: ThreeDSStatus,
): { payment: PaymentResponse; booking: Booking } {
  const record = read().find((r) => r.booking.id === bookingId);
  if (!record) throw new Error("Booking not found");
  if (record.booking.status !== "CONFIRMED") {
    throw new Error(
      `Booking cannot be paid in status ${record.booking.status}; only CONFIRMED bookings can be paid`,
    );
  }
  const is3ds = method === "CREDIT_CARD_3DS";
  const outcome = is3ds ? rules.threeDsOutcomes[threeDsResult as keyof typeof rules.threeDsOutcomes] : undefined;
  const status = is3ds ? (outcome?.status ?? "PENDING") : rules.directPayment.status;
  const payment: PaymentResponse = {
    id: FIRST_DEMO_ID + record.payments.length + 1,
    booking_id: bookingId,
    amount: record.booking.total_amount,
    currency: "EUR",
    method,
    status,
    three_ds_required: is3ds,
    three_ds_status: is3ds ? threeDsResult : "NOT_REQUIRED",
    authorization_status: is3ds ? (outcome?.authorization_status ?? "PENDING") : rules.directPayment.authorization_status,
    transaction_reference: `TXN-${randomHex(6)}`,
    provider_reference: `PROV-${randomHex(6)}`,
    failure_code: outcome?.failure_code ?? null,
    failure_reason: outcome?.failure_reason ?? null,
    retry_count: record.payments.length,
  };
  const bookingStatus = is3ds ? (outcome?.booking_status ?? "CONFIRMED") : rules.directPayment.booking_status;
  const next = update(bookingId, (r) => ({
    booking: { ...r.booking, status: bookingStatus },
    payments: [...r.payments, payment],
  }));
  return { payment, booking: next.booking };
}

/** Finds a demo booking by reference (QAH-XXXXXXXX) or numeric id, with its latest payment. */
export function findDemoBooking(query: string): { booking: Booking; payment: PaymentResponse | null } | null {
  const text = query.trim();
  const id = Number.parseInt(text, 10);
  const record = read().find(
    (r) => r.booking.reference.toUpperCase() === text.toUpperCase() || (/^\d+$/.test(text) && r.booking.id === id),
  );
  if (!record) return null;
  return { booking: record.booking, payment: record.payments[record.payments.length - 1] ?? null };
}

/** Cancels a demo booking. A PAID one is refunded, as the backend does. */
export function cancelDemoBooking(bookingId: number): {
  reference: string;
  seats_released: number;
  refund_status: string;
  refund_amount: number;
} {
  const record = read().find((r) => r.booking.id === bookingId);
  if (!record) throw new Error("Booking not found");
  if (record.booking.status === "CANCELLED") throw new Error("Booking is already cancelled");
  const lastPayment = record.payments[record.payments.length - 1];
  const paid = lastPayment?.status === "PAID";
  update(bookingId, (r) => ({
    booking: { ...r.booking, status: "CANCELLED" },
    payments: r.payments.map((p, i) => (i === r.payments.length - 1 && paid ? { ...p, status: "REFUNDED" } : p)),
  }));
  return {
    reference: record.booking.reference,
    seats_released: record.booking.seats,
    refund_status: paid ? "REFUNDED" : "NOT_APPLICABLE",
    // The amount actually charged, as the backend refunds it (PR 451), not the fare.
    refund_amount: paid && lastPayment ? Number(lastPayment.amount) : 0,
  };
}
