import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { jsonResponse, stubFetch } from "../test/fetchMock";
import { FinTechView } from "./FinTechView";

function writeCalls(fetchMock: ReturnType<typeof stubFetch>) {
  return fetchMock.mock.calls.filter(([, init]) => init?.method && init.method !== "GET");
}

describe("FinTechView accounts overview", () => {
  it("shows an error state, not invented accounts, when accounts fail to load", async () => {
    const fetchMock = stubFetch(() => jsonResponse({ detail: "boom" }, 500));

    render(<FinTechView />);

    expect(await screen.findByTestId("accounts-unavailable")).toHaveTextContent("Accounts unavailable");
    expect(screen.queryByTestId("account-card-ACC-FT-001")).not.toBeInTheDocument();
    expect(screen.queryByTestId("account-card-ACC-FT-002")).not.toBeInTheDocument();
    expect(screen.queryByTestId("accounts-empty")).not.toBeInTheDocument();
    // Loading the page must not create accounts behind the user's back.
    expect(writeCalls(fetchMock)).toHaveLength(0);
  });

  it("shows an empty state when the API returns no accounts", async () => {
    const fetchMock = stubFetch(() => jsonResponse([]));

    render(<FinTechView />);

    expect(await screen.findByTestId("accounts-empty")).toHaveTextContent("No accounts yet");
    expect(screen.queryByTestId("accounts-unavailable")).not.toBeInTheDocument();
    expect(screen.queryByTestId("account-card-ACC-FT-001")).not.toBeInTheDocument();
    expect(writeCalls(fetchMock)).toHaveLength(0);
  });

  it("lists the accounts the API returns", async () => {
    stubFetch((url) =>
      url.endsWith("/fintech/accounts")
        ? jsonResponse([
            {
              account_id: "ACC-API-1",
              account_holder: "API Holder",
              email: "api@example.org",
              iban: "US00000000000000000001",
              bic_swift: "CHASUS33XXX",
              currency: "USD",
              balance: 42,
              account_type: "CHECKING",
              kyc_tier: "TIER_1_BASIC",
              is_active: true,
            },
          ])
        : jsonResponse([]),
    );

    render(<FinTechView />);

    expect(await screen.findByTestId("account-card-ACC-API-1")).toHaveTextContent("API Holder");
    expect(screen.queryByTestId("accounts-empty")).not.toBeInTheDocument();
  });
});
