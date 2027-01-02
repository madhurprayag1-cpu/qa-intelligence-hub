import { beforeEach, expect, it } from "vitest";
import type { Flight } from "../types";
import { cancelDemoBooking, clearDemoBookings, createDemoBooking, findDemoBooking, hasDemoBookings, payDemoBooking } from "./demoBooking";

const FLIGHT: Flight = {
  flight_id: 7,
  flight_number: "QA 100",
  airline: "QA Air",
  origin: "ATH",
  destination: "SKG",
  departure_time: "2030-01-01T09:00:00Z",
  arrival_time: "2030-01-01T10:00:00Z",
  duration_minutes: 60,
  base_price: 120.5,
  available_seats: 3,
};
const input = { flight: FLIGHT, passengerName: "Demo", passengerEmail: "d@example.com", seats: 2, baggageTier: 1, seatPreference: "EXTRA_LEGROOM", mealPreference: "GOURMET" };

beforeEach(() => clearDemoBookings());

it("prices a booking like the backend: base fare plus per-passenger extras times seats", () => {
  const b = createDemoBooking(input);
  expect(b.base_fare).toBe(241);
  expect(b.ancillary_amount).toBe(200); // (35 + 45 + 20) * 2
  expect(b.total_amount).toBe(441);
  expect(b.status).toBe("CONFIRMED");
  expect(b.reference).toMatch(/^QAH-[A-F0-9]{8}$/);
  expect(b.ancillaries?.baggage?.name).toBe("1 Standard Checked Bag (23kg)");
});

it("rejects more seats than the flight has, and unknown options", () => {
  expect(() => createDemoBooking({ ...input, seats: 4 })).toThrow("Insufficient seat availability");
  expect(() => createDemoBooking({ ...input, seats: 0 })).toThrow();
  expect(() => createDemoBooking({ ...input, baggageTier: 9 })).toThrow("Invalid baggage tier");
  expect(() => createDemoBooking({ ...input, seatPreference: "X" })).toThrow("Invalid seat preference");
  expect(() => createDemoBooking({ ...input, mealPreference: "X" })).toThrow("Invalid meal preference");
  expect(hasDemoBookings()).toBe(false);
});

it.each([
  ["SUCCESS", "PAID", "AUTHORIZED", null, "PAID"],
  ["FAILED", "FAILED", "DECLINED", "3DS_AUTH_FAILED", "CONFIRMED"],
  ["TIMEOUT", "TIMEOUT", "PENDING", "3DS_TIMEOUT", "CONFIRMED"],
  ["CANCELLED", "CANCELLED", "CANCELLED", "3DS_CANCELLED", "CONFIRMED"],
] as const)("3DS %s ends as the backend ends it", (result, status, auth, code, bookingStatus) => {
  const b = createDemoBooking(input);
  const { payment, booking } = payDemoBooking(b.id, "CREDIT_CARD_3DS", result);
  expect([payment.status, payment.authorization_status, payment.failure_code, booking.status]).toEqual([status, auth, code, bookingStatus]);
  expect(payment.three_ds_required).toBe(true);
  expect(Number(payment.amount)).toBe(441);
  expect(payment.currency).toBe("EUR");
});

it("pays directly for non-3DS methods, refuses a second payment on a paid booking, and allows a retry after a failure", () => {
  const b = createDemoBooking(input);
  payDemoBooking(b.id, "CREDIT_CARD_3DS", "FAILED");
  const retry = payDemoBooking(b.id, "UPI", "NOT_REQUIRED");
  expect(retry.payment.status).toBe("PAID");
  expect(retry.payment.retry_count).toBe(1);
  expect(retry.payment.three_ds_status).toBe("NOT_REQUIRED");
  expect(() => payDemoBooking(b.id, "CASH", "NOT_REQUIRED")).toThrow("only CONFIRMED bookings can be paid");
});

it("finds a booking by reference or id, and a cancelled paid booking is refunded", () => {
  const b = createDemoBooking(input);
  payDemoBooking(b.id, "CASH", "NOT_REQUIRED");
  expect(findDemoBooking(b.reference.toLowerCase())?.booking.id).toBe(b.id);
  expect(findDemoBooking(String(b.id))?.payment?.status).toBe("PAID");
  expect(findDemoBooking("QAH-00000000")).toBeNull();
  const res = cancelDemoBooking(b.id);
  expect(res).toMatchObject({ refund_status: "REFUNDED", refund_amount: 441, seats_released: 2 });
  expect(findDemoBooking(b.reference)?.booking.status).toBe("CANCELLED");
  expect(findDemoBooking(b.reference)?.payment?.status).toBe("REFUNDED");
  expect(() => cancelDemoBooking(b.id)).toThrow("already cancelled");
});

it("refunds the amount that was charged on the payment", () => {
  const b = createDemoBooking(input);
  payDemoBooking(b.id, "CASH", "NOT_REQUIRED");
  const stored = JSON.parse(window.sessionStorage.getItem("qahub.demo-bookings.v1") ?? "[]") as { payments: { amount: number }[] }[];
  stored[0]!.payments[0]!.amount = 450.5;
  window.sessionStorage.setItem("qahub.demo-bookings.v1", JSON.stringify(stored));
  expect(cancelDemoBooking(b.id).refund_amount).toBe(450.5);
});

it("an unpaid cancel has no refund, and clearing removes everything", () => {
  const b = createDemoBooking(input);
  expect(cancelDemoBooking(b.id).refund_status).toBe("NOT_APPLICABLE");
  clearDemoBookings();
  expect(findDemoBooking(b.reference)).toBeNull();
});

it("stores no card data", () => {
  const b = createDemoBooking(input);
  payDemoBooking(b.id, "CREDIT_CARD", "NOT_REQUIRED");
  const stored = window.sessionStorage.getItem("qahub.demo-bookings.v1") ?? "";
  expect(stored).not.toMatch(/cvc|4111|cardholder|card_number|expiry/i);
});
