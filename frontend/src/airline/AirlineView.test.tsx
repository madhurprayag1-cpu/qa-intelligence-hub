import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it } from "vitest";
import { jsonResponse, requestUrl, stubFetch } from "../test/fetchMock";
import { AirlineView } from "./AirlineView";
import { useAirlineBooking } from "./useAirlineBooking";

const AIRPORTS = [
  { id: 1, code: "ATH", city: "Athens", name: "Eleftherios Venizelos" },
  { id: 2, code: "SKG", city: "Thessaloniki", name: "Makedonia" },
  { id: 3, code: "FRA", city: "Frankfurt", name: "Frankfurt" },
  { id: 4, code: "LHR", city: "London", name: "Heathrow" },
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

/** The one flight each route has, as the search endpoint returns it. */
function flightsFor(url: string) {
  const query = new URL(url, "http://localhost").searchParams;
  const origin = query.get("origin") ?? "";
  const destination = query.get("destination") ?? "";
  return [
    {
      flight_id: `${origin}-${destination}`,
      flight_number: "QA 100",
      airline: "QA Air",
      origin,
      destination,
      departure_time: "2030-01-01T09:00:00Z",
      arrival_time: "2030-01-01T10:00:00Z",
      duration_minutes: 60,
      base_price: 100,
      available_seats: 80,
    },
  ];
}

/** The flight searches sent so far, as "ORIGIN-DESTINATION date". */
function searchesSent(fetchMock: ReturnType<typeof stubFetch>) {
  return fetchMock.mock.calls
    .map(([input]) => new URL(requestUrl(input), "http://localhost"))
    .filter((url) => url.pathname.endsWith("/search/flights"))
    .map(({ searchParams: q }) => `${q.get("origin")}-${q.get("destination")} ${q.get("travel_date")}`);
}

/** An answer the test gives when it wants to, so requests can finish in any order. */
function heldResponse() {
  let answer: (response: Response) => void = () => {};
  const promise = new Promise<Response>((resolve) => {
    answer = resolve;
  });
  return { promise, answer };
}

const shownFlights = () => screen.queryAllByTestId(/^flight-card-/).map((card) => card.dataset.testid);

it("Retry after a failed airport load keeps the route picked meanwhile and its flights", async () => {
  let airportsUp = false;
  const fetchMock = stubFetch((url) => {
    if (!url.endsWith("/airports")) return jsonResponse(flightsFor(url));
    return airportsUp ? jsonResponse(AIRPORTS) : jsonResponse({ detail: "airports down" }, 503);
  });
  const user = userEvent.setup();

  render(<BookingFlow />);
  await screen.findByRole("button", { name: "Retry" });
  await user.click(screen.getByRole("button", { name: "FRA → LHR" }));
  await screen.findByTestId("flight-card-FRA-LHR");
  const searchesBefore = searchesSent(fetchMock).length;

  airportsUp = true;
  await user.click(screen.getByRole("button", { name: "Retry" }));

  await waitFor(() => expect(screen.getByTestId("origin-select")).toHaveValue("FRA"));
  expect(screen.getByTestId("destination-select")).toHaveValue("LHR");
  expect(searchesSent(fetchMock)).toHaveLength(searchesBefore);
  expect(shownFlights()).toEqual(["flight-card-FRA-LHR"]);
});

it("Retry also loads the flights when none were loaded yet, for the date now selected", async () => {
  let up = false;
  const fetchMock = stubFetch((url) => {
    if (!up) return jsonResponse({ detail: "down" }, 503);
    return jsonResponse(url.endsWith("/airports") ? AIRPORTS : flightsFor(url));
  });
  const user = userEvent.setup();

  render(<BookingFlow />);
  await screen.findByRole("button", { name: "Retry" });
  fireEvent.change(screen.getByTestId("travel-date-input"), { target: { value: "2027-03-04" } });

  up = true;
  await user.click(screen.getByRole("button", { name: "Retry" }));

  expect(await screen.findByTestId("flight-card-ATH-SKG")).toBeInTheDocument();
  expect(searchesSent(fetchMock).at(-1)).toBe("ATH-SKG 2027-03-04");
});

it("Retry leaves a search that is still running alone, and its failure is still shown", async () => {
  const quickRoute = heldResponse();
  let airportsUp = false;
  const fetchMock = stubFetch((url) => {
    if (url.endsWith("/airports")) return airportsUp ? jsonResponse(AIRPORTS) : jsonResponse({ detail: "down" }, 503);
    return url.includes("origin=FRA") ? quickRoute.promise : jsonResponse({ detail: "down" }, 503);
  });
  const user = userEvent.setup();

  render(<BookingFlow />);
  await screen.findByRole("button", { name: "Retry" });
  await user.click(screen.getByRole("button", { name: "FRA → LHR" }));
  airportsUp = true;
  await user.click(screen.getByRole("button", { name: "Retry" }));
  await waitFor(() => expect(screen.getByTestId("origin-select")).toHaveValue("FRA"));

  expect(searchesSent(fetchMock)).toHaveLength(2);
  expect(screen.getByTestId("search-flights-btn")).toBeDisabled();

  quickRoute.answer(jsonResponse({ detail: "search is down" }, 503));

  expect(await screen.findByTestId("error-banner")).toHaveTextContent("search is down");
  expect(screen.getByTestId("search-flights-btn")).toBeEnabled();
});

it("a late answer to the first search does not replace the flights of a route picked meanwhile", async () => {
  const firstSearch = heldResponse();
  stubFetch((url) => {
    if (url.endsWith("/airports")) return jsonResponse(AIRPORTS);
    return url.includes("origin=ATH") ? firstSearch.promise : jsonResponse(flightsFor(url));
  });
  const user = userEvent.setup();

  render(<BookingFlow />);
  await user.click(screen.getByRole("button", { name: "FRA → LHR" }));
  await screen.findByTestId("flight-card-FRA-LHR");

  await act(async () => {
    firstSearch.answer(jsonResponse(flightsFor("/search/flights?origin=ATH&destination=SKG")));
    await firstSearch.promise;
    // Let the view read the body of the late answer before looking at the page.
    await new Promise((resolve) => setTimeout(resolve, 0));
  });

  expect(shownFlights()).toEqual(["flight-card-FRA-LHR"]);
});

it("a late failure of an older quick route does not hide the newer one's result", async () => {
  const olderSearch = heldResponse();
  stubFetch((url) => {
    if (url.endsWith("/airports")) return jsonResponse(AIRPORTS);
    return url.includes("origin=FRA") ? olderSearch.promise : jsonResponse(flightsFor(url));
  });
  const user = userEvent.setup();

  render(<BookingFlow />);
  await user.click(screen.getByRole("button", { name: "FRA → LHR" }));
  await user.click(screen.getByRole("button", { name: "AUH → LHR" }));
  await screen.findByTestId("flight-card-AUH-LHR");

  await act(async () => {
    olderSearch.answer(jsonResponse({ detail: "too late" }, 503));
    await olderSearch.promise;
    await new Promise((resolve) => setTimeout(resolve, 0));
  });

  expect(shownFlights()).toEqual(["flight-card-AUH-LHR"]);
  expect(screen.queryByTestId("error-banner")).not.toBeInTheDocument();
});

it("a failed first search says so and offers a Retry that loads the flights", async () => {
  let up = false;
  const fetchMock = stubFetch((url) => {
    if (url.endsWith("/airports")) return jsonResponse(AIRPORTS);
    return up ? jsonResponse(flightsFor(url)) : jsonResponse({ detail: "search is down" }, 503);
  });
  const user = userEvent.setup();

  render(<BookingFlow />);

  const banner = await screen.findByTestId("error-banner");
  expect(banner).toHaveTextContent("Flights unavailable");
  expect(banner).toHaveTextContent("search is down");

  up = true;
  await user.click(screen.getByRole("button", { name: "Retry" }));

  expect(await screen.findByTestId("flight-card-ATH-SKG")).toBeInTheDocument();
  expect(screen.queryByTestId("error-banner")).not.toBeInTheDocument();
  expect(searchesSent(fetchMock)).toHaveLength(2);
});

it("a failed search removes the flights of the route shown before", async () => {
  stubFetch((url) => {
    if (url.endsWith("/airports")) return jsonResponse(AIRPORTS);
    return url.includes("origin=FRA") ? jsonResponse({ detail: "search is down" }, 503) : jsonResponse(flightsFor(url));
  });
  const user = userEvent.setup();

  render(<BookingFlow />);
  await screen.findByTestId("flight-card-ATH-SKG");
  await user.click(screen.getByRole("button", { name: "FRA → LHR" }));

  expect(await screen.findByTestId("error-banner")).toHaveTextContent("search is down");
  expect(shownFlights()).toEqual([]);

  await user.click(screen.getByRole("button", { name: "AUH → LHR" }));
  expect(await screen.findByTestId("flight-card-AUH-LHR")).toBeInTheDocument();
  expect(screen.queryByTestId("error-banner")).not.toBeInTheDocument();
});

it("a search of the user replaces the message of the failed first search", async () => {
  stubFetch((url) => {
    if (url.endsWith("/airports")) return jsonResponse(AIRPORTS);
    return url.includes("origin=ATH") ? jsonResponse({ detail: "first is down" }, 503) : jsonResponse(flightsFor(url));
  });
  const user = userEvent.setup();

  render(<BookingFlow />);
  await screen.findByRole("button", { name: "Retry" });
  await user.click(screen.getByRole("button", { name: "FRA → LHR" }));

  expect(await screen.findByTestId("flight-card-FRA-LHR")).toBeInTheDocument();
  expect(screen.queryByTestId("error-banner")).not.toBeInTheDocument();
});

it("in demo mode a visitor books, pays and tracks a booking without any save request reaching the server", async () => {
  window.sessionStorage.clear();
  const fetchMock = stubFetch((url) => jsonResponse(url.endsWith("/airports") ? AIRPORTS : flightsFor(url)));
  const user = userEvent.setup();
  function DemoFlow() {
    return <AirlineView booking={useAirlineBooking(true)} readOnlyDemo onViewInTracker={() => {}} />;
  }

  render(<DemoFlow />);
  await user.click(await screen.findByTestId("select-flight-ATH-SKG"));
  const confirm = await screen.findByTestId("create-booking-btn");
  expect(confirm).toBeEnabled();
  await user.click(confirm);

  expect(await screen.findByTestId("payment-demo-label")).toHaveTextContent("Demo booking");
  const pay = screen.getByTestId("pay-btn");
  expect(pay).toBeEnabled();
  await user.click(pay);

  const receipt = await screen.findByTestId("receipt-card");
  expect(receipt).toHaveTextContent("TRANSACTION SUCCESSFUL");
  expect(screen.getByTestId("receipt-demo-label")).toBeInTheDocument();
  const writes = fetchMock.mock.calls.filter(([, init]) => init?.method && init.method !== "GET");
  expect(writes).toEqual([]);
  const sent = JSON.stringify(fetchMock.mock.calls.map(([input]) => requestUrl(input)));
  expect(sent).not.toMatch(/bookings|payments/);
});

it("without demo mode the read-only public site still keeps Confirm Booking off", async () => {
  stubFetch((url) => jsonResponse(url.endsWith("/airports") ? AIRPORTS : flightsFor(url)));
  const user = userEvent.setup();
  function ReadOnlyFlow() {
    return <AirlineView booking={useAirlineBooking()} readOnlyDemo onViewInTracker={() => {}} />;
  }
  render(<ReadOnlyFlow />);
  await user.click(await screen.findByTestId("select-flight-ATH-SKG"));
  expect(await screen.findByTestId("create-booking-btn")).toBeDisabled();
});
