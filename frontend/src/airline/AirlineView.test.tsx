import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it } from "vitest";
import { jsonResponse, stubFetch } from "../test/fetchMock";
import { AirlineView } from "./AirlineView";
import { useAirlineBooking } from "./useAirlineBooking";

const AIRPORTS = [
  { id: 1, code: "ATH", city: "Athens", name: "Eleftherios Venizelos" },
  { id: 2, code: "SKG", city: "Thessaloniki", name: "Makedonia" },
];

/** The booking flow with its own state hook, as the app shell renders it. */
function BookingFlow() {
  return <AirlineView booking={useAirlineBooking()} onViewInTracker={() => {}} />;
}

it("says the backend is unavailable when it cannot be reached, and Retry loads the airports", async () => {
  let up = false;
  stubFetch((url) => {
    if (!up) throw new TypeError("Failed to fetch");
    return jsonResponse(url.endsWith("/airports") ? AIRPORTS : []);
  });
  const user = userEvent.setup();

  render(<BookingFlow />);

  const banner = await screen.findByTestId("error-banner");
  expect(banner).toHaveTextContent("Backend unavailable");
  expect(banner).toHaveTextContent("Could not reach the server");
  expect(banner).not.toHaveTextContent("Failed to fetch");

  up = true;
  await user.click(screen.getByRole("button", { name: "Retry" }));

  await waitFor(() => expect(screen.queryByTestId("error-banner")).not.toBeInTheDocument());
  expect(screen.getByTestId("origin-select")).toHaveValue("ATH");
});

it("shows a readable message, not the browser's own error, when a search cannot reach the server", async () => {
  let searches = 0;
  stubFetch((url) => {
    if (url.endsWith("/airports")) return jsonResponse(AIRPORTS);
    searches += 1;
    if (searches > 1) throw new TypeError("Failed to fetch");
    return jsonResponse([]);
  });
  const user = userEvent.setup();

  render(<BookingFlow />);
  await waitFor(() => expect(screen.getByTestId("origin-select")).toHaveValue("ATH"));
  await user.click(screen.getByRole("button", { name: "FRA → LHR" }));

  expect(await screen.findByTestId("error-banner")).toHaveTextContent("Could not reach the server");
});
