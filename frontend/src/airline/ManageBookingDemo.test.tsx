import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it } from "vitest";
import { jsonResponse, stubFetch } from "../test/fetchMock";
import { createDemoBooking, clearDemoBookings, payDemoBooking } from "./demoBooking";
import ManageBookingView from "./ManageBookingView";
import { useManageBooking } from "./useManageBooking";

const FLIGHT = { flight_id: 1, flight_number: "QA 1", airline: "QA Air", origin: "ATH", destination: "SKG", departure_time: "2030-01-01T09:00:00Z", arrival_time: "2030-01-01T10:00:00Z", duration_minutes: 60, available_seats: 9, base_price: 100 };

function Tracker({ demo }: { demo: boolean }) {
  return <ManageBookingView manage={useManageBooking(demo)} readOnlyDemo />;
}

beforeEach(() => clearDemoBookings());

it("tracks and cancels a demo booking in this browser tab, with a demo label and no server write", async () => {
  const fetchMock = stubFetch(() => jsonResponse({ status: "ok", service: "x", version: "1", public_demo_read_only: true }));
  const b = createDemoBooking({ flight: FLIGHT, passengerName: "Demo", passengerEmail: "d@example.com", seats: 1, baggageTier: 0, seatPreference: "STANDARD", mealPreference: "STANDARD" });
  payDemoBooking(b.id, "CASH", "NOT_REQUIRED");
  const user = userEvent.setup();
  render(<Tracker demo />);

  await user.type(screen.getByTestId("lookup-input"), b.reference);
  await user.click(screen.getByTestId("lookup-btn"));
  expect(await screen.findByTestId("lookup-demo-label")).toHaveTextContent("Demo booking");
  expect(screen.getByTestId("lookup-total-amount")).toHaveTextContent("100");

  await user.click(screen.getByTestId("cancel-booking-btn"));
  expect(await screen.findByText(/Refund status: REFUNDED/)).toBeInTheDocument();
  expect(fetchMock.mock.calls.filter(([, init]) => init?.method && init.method !== "GET")).toEqual([]);
});

it("says so when the reference is not a demo booking of this tab, and Clear removes them", async () => {
  stubFetch(() => jsonResponse({ status: "ok", service: "x", version: "1", public_demo_read_only: true }));
  const b = createDemoBooking({ flight: FLIGHT, passengerName: "Demo", passengerEmail: "d@example.com", seats: 1, baggageTier: 0, seatPreference: "STANDARD", mealPreference: "STANDARD" });
  const user = userEvent.setup();
  render(<Tracker demo />);

  await user.type(screen.getByTestId("lookup-input"), "QAH-00000000");
  await user.click(screen.getByTestId("lookup-btn"));
  expect(await screen.findByText(/No demo booking with that reference/)).toBeInTheDocument();

  await user.click(screen.getByTestId("clear-demo-bookings-btn"));
  await user.clear(screen.getByTestId("lookup-input"));
  await user.type(screen.getByTestId("lookup-input"), b.reference);
  await user.click(screen.getByTestId("lookup-btn"));
  expect(await screen.findByText(/No demo booking with that reference/)).toBeInTheDocument();
});
