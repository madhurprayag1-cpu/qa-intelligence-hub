import { DEMO_BOOKING_LABEL, DEMO_BOOKING_NOTE } from "./demoBooking";

/** Small label on any result that the browser made up, so it never reads as a server result. */
export function DemoBookingLabel({ testId = "demo-booking-label" }: { testId?: string }) {
  return (
    <p data-testid={testId} title={DEMO_BOOKING_NOTE} style={{ fontSize: "12px", margin: "6px 0" }}>
      <strong>{DEMO_BOOKING_LABEL}</strong> · {DEMO_BOOKING_NOTE}
    </p>
  );
}
